import unittest
from threading import Lock
from unittest.mock import Mock, patch

from retriever import Retriever, terms


class RetrievalTests(unittest.TestCase):
    def test_system_overview_uses_actual_python_launch_guard(self):
        chunks = [
            {"name": "edit", "file": "app.py", "type": "function", "start_line": 1, "end_line": 2,
             "code": "def edit():\n    return True"},
            {"name": "main", "file": "app.py", "type": "function", "start_line": 4, "end_line": 5,
             "code": "def main():\n    return edit()"},
            {"name": "app.py", "file": "app.py", "type": "text", "start_line": 7, "end_line": 8,
             "code": "if __name__ == '__main__':\n    main()"},
        ]
        index = Mock(ntotal=3)
        index.search.return_value = ([[1, 2, 3]], [[0, 1, 2]])
        engine = object.__new__(Retriever)
        engine._lock = Lock()
        engine._snapshot = Mock(return_value=(index, chunks, [
            (terms(chunk["name"]), terms(chunk["code"])) for chunk in chunks
        ]))
        with patch("retriever.encode"):
            results = engine.retrieve("How does this system work?", 3, trace=True, walkthrough=True)
        self.assertEqual(results[0]["name"], "main")
        self.assertEqual((results[1]["entry_call"], results[1]["focus_line"]), ("main", 8))

    def test_walkthrough_follows_three_cross_file_hops_within_source_limit(self):
        chunks = []
        for index, name in enumerate(("start", "parse", "normalize", "persist")):
            filename = f"step{index}.py"
            target = ("parse", "normalize", "persist", None)[index]
            if target:
                chunks.append({"name": filename, "file": filename, "type": "text",
                               "start_line": 1, "end_line": 1, "code": f"from step{index + 1} import {target}"})
            chunks.append({"name": name, "file": filename, "type": "function",
                           "start_line": 3, "end_line": 4,
                           "code": f"def {name}():\n    return {target + '()' if target else 'True'}"})

        index = Mock(ntotal=len(chunks))
        index.search.return_value = ([list(range(len(chunks)))], [list(range(len(chunks)))])
        engine = object.__new__(Retriever)
        engine._lock = Lock()
        engine._snapshot = Mock(return_value=(index, chunks, [
            (terms(c["name"]), terms(c["code"])) for c in chunks
        ]))
        with patch("retriever.encode"):
            results = engine.retrieve("start", 5, trace=True, walkthrough=True)
        self.assertEqual([chunk["name"] for chunk in results[:4]], ["start", "parse", "normalize", "persist"])
        self.assertEqual(len(results), 5)
        self.assertEqual(results[0]["trace"][-1]["callee"], "persist")

    def test_application_sources_outrank_test_matches_and_overlapping_chunks(self):
        chunks = [
            {"name": "playlist_fixture", "file": "tests/test_playlist.py", "type": "function",
             "start_line": 1, "end_line": 6, "code": "def playlist_fixture(): ..."},
            {"name": "PlaylistGenerator", "file": "app.py", "type": "class",
             "start_line": 1, "end_line": 60, "code": "class PlaylistGenerator: ..."},
            {"name": "generate_playlist", "file": "app.py", "type": "function",
             "start_line": 15, "end_line": 35, "code": "def generate_playlist(): select_tracks()"},
            {"name": "select_tracks", "file": "library.py", "type": "function",
             "start_line": 1, "end_line": 8, "code": "def select_tracks(): return playlist_tracks"},
        ]
        index = Mock(ntotal=4)
        index.search.return_value = ([[0.3, 0.4, 0.5, 0.6]], [[0, 1, 2, 3]])
        searchable = [(terms(c["name"]), terms(c["file"] + " " + c["code"])) for c in chunks]
        engine = object.__new__(Retriever)
        engine._snapshot = Mock(return_value=(index, chunks, searchable))
        with patch("retriever.encode"):
            results = engine.retrieve("How does generate_playlist select tracks?", 2)
            fixture = engine.retrieve("playlist_fixture", 1)
            focused = engine.retrieve("generate_playlist", 2, focus=("library.py", 4))
            with self.assertRaises(LookupError):
                engine.retrieve("generate_playlist", 2, focus=("library.py", 100))
        self.assertEqual([c["name"] for c in results], ["generate_playlist", "select_tracks"])
        self.assertIn("playlist", results[0]["matched_name"])
        self.assertEqual(fixture[0]["name"], "playlist_fixture")
        self.assertEqual((focused[0]["name"], focused[0]["focus_line"]), ("select_tracks", 4))
