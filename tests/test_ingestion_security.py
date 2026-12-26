import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from parser import parse_codebase
from repository import git_environment, index_repository


class IngestionSecurityTests(unittest.TestCase):
    def test_secret_names_are_skipped_and_repository_limits_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "app.py").write_text("def main():\n    return True\n", encoding="utf-8")
            (root / "credentials.json").write_text('{"token":"example"}', encoding="utf-8")
            self.assertEqual([chunk["name"] for chunk in parse_codebase(folder)], ["main"])
            with patch("parser.MAX_INDEX_CHARS", 1):
                with self.assertRaises(ValueError):
                    parse_codebase(folder)

    def test_git_does_not_inherit_overrides(self):
        with patch.dict(os.environ, {"GIT_CONFIG_PARAMETERS": "untrusted", "GIT_DIR": "other"}):
            env = git_environment()
        self.assertNotIn("GIT_CONFIG_PARAMETERS", env)
        self.assertNotIn("GIT_DIR", env)
        self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https")

    @unittest.skipUnless(shutil.which("git"), "Git is required to test ignore rules")
    def test_checkout_respects_ignore_rules_for_a_selected_subdirectory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            subprocess.run(["git", "init", "--template=", str(root)], check=True, capture_output=True)
            app = root / "app"
            app.mkdir()
            (root / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
            (app / "tracked.py").write_text("def tracked():\n    return True\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "--", "app/tracked.py"],
                           check=True, capture_output=True)
            (app / "new.py").write_text("def new():\n    return True\n", encoding="utf-8")
            (app / "ignored.py").write_text("def ignored():\n    return True\n", encoding="utf-8")
            (root / "outside.py").write_text("def outside():\n    return True\n", encoding="utf-8")
            self.assertEqual({chunk["name"] for chunk in parse_codebase(str(app))}, {"tracked", "new"})

    def test_local_only_mode_stops_github_download_before_subprocess(self):
        with patch.dict(os.environ, {"SPECMIND_ALLOW_GITHUB": "0"}), patch("repository.subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "disabled"):
                index_repository("https://github.com/owner/repo", lambda *_: None)
            self.assertEqual(index_repository(".", lambda path, **_: path), ".")
            run.assert_not_called()
