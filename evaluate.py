"""Measure retrieval and grounded answers against the server's active repository."""

import argparse
import sys

import requests
from cli import _get, _post

CASES = {
    "chordcloud": [
        ("What does get_playlist_generator return, and how is it cached?",
         ("app.py",), ("playlistgenerator", "cach"), ("return playlistgenerator", "cache_resource")),
        ("Where is the synthetic listening_matrix test fixture built?",
         ("test_music_recommender.py",), ("matrix",), ("dataframe",)),
    ],
    "studyspace": [
        ("How does the ResourceHub component work?", ("ResourceHub.jsx",), ("resource",), ()),
    ],
    "specmind": [
        ("How does parse_codebase walk a repository and decide which files to index?",
         ("parser.py",), ("director",), ()),
        ("How does save_snapshot publish changes atomically?",
         ("database.py",), ("transaction",), ()),
    ],
}
UNKNOWN = "What is the secret production password named SPECMIND_PURPLE_COMET_9821?"


def repository_name(source):
    return source.replace(chr(92), "/").rstrip("/").rsplit("/", 1)[-1].removesuffix(".git").casefold()


def checks(case, references, answer=None):
    _, files, words, anchors = case
    retrieved = all(
        any(ref["file"].replace(chr(92), "/").casefold().endswith(suffix.casefold()) for ref in references)
        for suffix in files
    )
    if answer is None:
        return {"retrieval": retrieved}
    explanation = answer.get("answer", "").casefold()
    cited = answer.get("references", [])
    evidence = []
    for item in answer.get("evidence", []):
        index = item["source"] - 1
        if not 0 <= index < len(cited):
            continue
        ref = cited[index]
        offset = item["line"] - ref.get("excerpt_start_line", ref["line"])
        lines = ref["excerpt"].splitlines()
        if (0 <= offset < len(lines) and lines[offset].strip() == item["text"]
                and any(ref["file"].casefold().endswith(name.casefold()) for name in files)):
            evidence.append(item["text"].casefold())
    return {
        "retrieval": retrieved,
        "explanation": bool(evidence) and all(word in explanation for word in words),
        "evidence": bool(evidence) and all(any(anchor in code for code in evidence) for anchor in anchors),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", choices=sorted(CASES))
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--retrieval-only", action="store_true", help="Skip tests that need Ollama")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    active = _get(base, "/index/status").json().get("active_index") or {}
    source = active.get("source") or ""
    if repository_name(source) not in {args.repository, args.repository + "-main", args.repository + "-master"}:
        sys.exit(f"Expected the {args.repository} index. Active source: {source or 'unknown'}.")
    print(f"Evaluating {source} ({active.get('commit_sha') or 'local snapshot'})")

    def request(path, question):
        return _post(base, path, json={"question": question, "top_k": 6}, timeout=360).json()

    failed = False
    for case in CASES[args.repository]:
        question = case[0]
        references = request("/retrieve", question)["references"]
        answer = None if args.retrieval_only else request("/query", question)
        result = checks(case, references, answer)
        failed |= not all(result.values())
        print(f"{question} | " + ", ".join(f"{key}={'pass' if ok else 'fail'}" for key, ok in result.items()))
    if not args.retrieval_only:
        result = request("/query", UNKNOWN)
        abstained = not result.get("statements") and not result.get("evidence")
        failed |= not abstained
        print(f"Unsupported question | abstention={'pass' if abstained else 'fail'}")
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except requests.RequestException as error:
        sys.exit(f"Evaluation could not reach a working SpecMind API: {error}")
