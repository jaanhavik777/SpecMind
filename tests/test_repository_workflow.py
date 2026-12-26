import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import database
from evaluate import checks
from indexer import build_index, load_index
from tracing import CallGraph


class RepositoryWorkflowTests(unittest.TestCase):
    def test_incremental_rebuild_removes_deleted_sources_and_pins_new_commit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database_path = root / "state.db"
            (root / "caller.py").write_text("from worker import execute\n\ndef start():\n    return execute()\n")
            (root / "worker.py").write_text("def execute():\n    return 'before'\n")
            (root / "obsolete.py").write_text("def obsolete():\n    return False\n")

            def embed(texts, **options):
                return np.array([[len(text), 1] for text in texts], dtype="float32")

            with patch.object(database, "DB_PATH", database_path), patch("indexer.encode", side_effect=embed) as encode:
                build_index(folder, source_label="team/example", commit_sha="a" * 40)
                self.assertEqual(encode.call_count, 1)
                build_index(folder, source_label="team/example", commit_sha="a" * 40)
                self.assertEqual(encode.call_count, 1)
                (root / "obsolete.py").unlink()
                (root / "worker.py").write_text("def execute():\n    return 'after'\n")
                build_index(folder, source_label="team/example", commit_sha="b" * 40)
                self.assertEqual(len(encode.call_args.args[0]), 1)
                self.assertEqual(database.active_snapshot()["commit_sha"], "b" * 40)
                self.assertEqual(database.active_snapshot()["reused"], 2)
                _, index, rows = load_index()
                self.assertEqual(index.ntotal, 3)
                self.assertFalse(any(row["name"] == "obsolete" for row in rows))
                execute = next(row for row in rows if row["name"] == "execute")
                self.assertTrue(execute["source_url"].endswith("/blob/" + "b" * 40 + "/worker.py"))
                graph = CallGraph(rows)
                start = next(i for i, row in enumerate(rows) if row["name"] == "start")
                self.assertEqual([(rows[i]["name"], line, kind) for i, line, kind in graph.edges(start)],
                                 [("execute", 4, "call")])

    def test_trace_resolves_javascript_named_import_alias(self):
        rows = [
            {"file": "src/app.ts", "name": "app.ts", "type": "text", "start_line": 1, "end_line": 1,
             "code": "import { load as fetchData } from './client';"},
            {"file": "src/app.ts", "name": "open", "type": "function", "start_line": 3, "end_line": 5,
             "code": "async function open() {\n  return await fetchData();\n}"},
            {"file": "src/client.ts", "name": "load", "type": "function", "start_line": 1, "end_line": 1,
             "code": "function load() {}"},
        ]
        self.assertEqual(CallGraph(rows).edges(1), [(2, 4, "call")])
        rows[1].update(end_line=3, code="function open() { return <button onClick={fetchData}>Go</button>; }")
        rows[1]["file"] = rows[0]["file"] = "src/app.tsx"
        self.assertEqual(CallGraph(rows).edges(1), [(2, 3, "event handler")])

    def test_evaluation_checks_the_returned_line_and_required_meaning(self):
        ref = {"file": "app.py", "line": 8, "excerpt_start_line": 9, "excerpt": "    return build()"}
        case = ("What does it return?", ("app.py",), ("returns",), ("return build",))
        result = {"answer": "The function returns the built object.", "references": [ref],
                  "evidence": [{"source": 1, "line": 9, "text": "return build()"}]}
        self.assertEqual(checks(case, [ref], result), {"retrieval": True, "explanation": True, "evidence": True})
        result["evidence"][0]["line"] = 8
        self.assertFalse(checks(case, [ref], result)["evidence"])
