"""Read bounded source windows from two commits without changing the active index."""

import difflib
import os
import re
import subprocess
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.parse import quote

from parser import IGNORED_DIRECTORIES, supported_source
from repository import git_environment, github_enabled, github_repository

SHA = re.compile(r"[0-9a-f]{40}")
MAX_BYTES = 80_000
MAX_FILES = 24
MAX_WINDOWS = 4


def git(folder, *args, timeout=15):
    return subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", f"safe.directory={Path(folder).resolve().as_posix()}",
                           "-C", str(folder), *args],
                          env=git_environment(), check=True,
                          capture_output=True, timeout=timeout).stdout


def read_blob(folder, commit, file):
    object_name = f"{commit}:{file}"
    try:
        if git(folder, "cat-file", "-t", object_name).strip() != b"blob":
            return None
    except subprocess.CalledProcessError:
        return []
    if int(git(folder, "cat-file", "-s", object_name)) > MAX_BYTES:
        return None
    raw = git(folder, "cat-file", "blob", object_name)
    if b"\0" in raw:
        return None
    try:
        rows = raw.decode("utf-8-sig").splitlines()
        return rows if len(rows) <= 2500 else None
    except UnicodeError:
        return None


def comparison_windows(folder, source, before, after, question):
    for commit in (before, after):
        if git(folder, "cat-file", "-t", commit).strip() != b"commit":
            raise ValueError("Both IDs must identify commits.")
    names = git(folder, "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff",
                before, after, "--").decode("utf-8", errors="replace")
    changed = [name for name in names.split("\0") if name]
    words = set(re.findall(r"[a-z0-9_]{3,}", question.casefold()))
    supported = []
    for file in changed:
        path = PurePosixPath(file.lower())
        if not supported_source(path) or any(part in IGNORED_DIRECTORIES for part in path.parts[:-1]):
            continue
        supported.append(file)
    supported.sort(key=lambda file: -len(words & set(re.findall(r"[a-z0-9_]{3,}", file.casefold()))))
    windows = []
    skipped = 0
    for file in supported[:MAX_FILES]:
        old, new = (read_blob(folder, commit, file) for commit in (before, after))
        if old is None or new is None:
            skipped += 1
            continue
        for kind, i, j, k, end in difflib.SequenceMatcher(None, old, new).get_opcodes():
            if kind == "equal":
                continue
            pair = []
            for version, commit, rows, start, stop in (
                ("before", before, old, i, j), ("after", after, new, k, end)
            ):
                if not rows:
                    continue
                first, last = max(0, start - 4), min(len(rows), max(start + 1, min(stop, start + 18)) + 4)
                chunk = {"file": file, "name": PurePosixPath(file).name, "type": "text",
                         "start_line": first + 1, "end_line": last, "code": "\n".join(rows[first:last]),
                         "focus_line": min(start + 1, len(rows)), "version": version, "commit_sha": commit,
                         "change_pair": len(windows)}
                chunk["change"] = f"changed lines {start + 1}–{stop}" if stop > start else "surrounding context only"
                if stop > start:
                    chunk["changed_start"] = start + 1
                    chunk["changed_end"] = min(stop, start + 18)
                if source.startswith("https://github.com/"):
                    chunk["source_url"] = f"{source}/blob/{commit}/{quote(file)}"
                pair.append(chunk)
            score = len(words & set(re.findall(r"[a-z0-9_]{3,}", (file + " " + " ".join(
                chunk["code"] for chunk in pair)).casefold())))
            windows.append((score, pair))
    windows.sort(key=lambda item: -item[0])
    chunks = [chunk for _, pair in windows[:MAX_WINDOWS] for chunk in pair]
    return chunks, {"changed_files": len(changed), "reviewed_windows": min(len(windows), MAX_WINDOWS),
                    "available_windows": len(windows), "unread_files": len(changed) - min(len(supported), MAX_FILES) + skipped,
                    "before": before, "after": after}


def compare_commits(source, before, after, question):
    if not SHA.fullmatch(before) or not SHA.fullmatch(after):
        raise ValueError("Enter two full, 40-character commit SHAs.")
    if before == after:
        raise ValueError("Choose two different commits.")
    remote = github_repository(source)
    if remote and not github_enabled():
        raise ValueError("GitHub downloads are disabled on this host.")
    try:
        if remote:
            url, label = remote
            with TemporaryDirectory(prefix="specmind-compare-") as folder:
                git(folder, "init", "--bare", "--template=")
                git(folder, "-c", "http.followRedirects=false", "fetch", "--no-tags", "--depth=1",
                    url, before, after, timeout=90)
                return comparison_windows(folder, f"https://github.com/{label}", before, after, question)
        folder = Path(source).resolve(strict=True)
        top = Path(os.fsdecode(git(folder, "rev-parse", "--show-toplevel").strip())).resolve()
        if top != folder:
            raise ValueError("Index the Git repository root to compare its commits.")
        return comparison_windows(folder, str(folder), before, after, question)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Could not read both commits. Check the commit IDs, repository access, and Git availability.") from exc
