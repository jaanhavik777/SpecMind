import shutil
import tempfile
import unittest
from pathlib import Path

from comparison import compare_commits, comparison_windows, git


@unittest.skipUnless(shutil.which("git"), "Git is required for commit comparison")
class ComparisonTests(unittest.TestCase):
    def test_reads_exact_commits_without_changing_worktree(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            git(root, "init", "--template=")
            file = root / "app.py"

            def commit(value):
                file.write_text(f"def total():\n    return {value}\n", encoding="utf-8")
                git(root, "add", "--", "app.py")
                git(root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.com", "commit", "-m", "fixture")
                return git(root, "rev-parse", "HEAD").decode().strip()

            before = commit(10)
            after = commit(20)
            file.write_text("worktree-only text", encoding="utf-8")
            chunks, coverage = compare_commits(folder, before, after, "How does total change?")
            self.assertEqual(coverage["changed_files"], 1)
            self.assertEqual([(c["version"], c["commit_sha"]) for c in chunks],
                             [("before", before), ("after", after)])
            self.assertIn("return 10", chunks[0]["code"])
            self.assertIn("return 20", chunks[1]["code"])
            self.assertEqual(file.read_text(encoding="utf-8"), "worktree-only text")
            linked, _ = comparison_windows(root, "https://github.com/owner/repo", before, after, "total")
            self.assertEqual(linked[0]["source_url"], f"https://github.com/owner/repo/blob/{before}/app.py")
            with self.assertRaises(ValueError):
                compare_commits(folder, "HEAD", after, "total")
