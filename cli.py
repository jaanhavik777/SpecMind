"""
SpecMind CLI

Lightweight command-line client for the SpecMind FastAPI backend, so
developers can query/index a shared, centrally-deployed SpecMind server
without hitting the REST API directly (see Project doc, "Deployment Modes
> Centralized Mode: Developers query via API/CLI").

Usage:
    python cli.py index /path/to/codebase
    python cli.py status
    python cli.py query "How does authentication work?"
    python cli.py stats
    python cli.py search login

By default this talks to http://localhost:8000. Point it at a shared
server with --url, or set the SPECMIND_URL environment variable.
"""

import argparse
import json
import os
import sys

import requests

DEFAULT_URL = os.environ.get("SPECMIND_URL", "http://localhost:8000")


def _get(url, path, **kwargs):
    try:
        resp = requests.get(f"{url}{path}", **kwargs)
    except requests.exceptions.ConnectionError:
        print(f"Could not reach SpecMind server at {url}. Is it running?", file=sys.stderr)
        sys.exit(1)
    return resp


def _post(url, path, **kwargs):
    try:
        resp = requests.post(f"{url}{path}", **kwargs)
    except requests.exceptions.ConnectionError:
        print(f"Could not reach SpecMind server at {url}. Is it running?", file=sys.stderr)
        sys.exit(1)
    return resp


def cmd_index(args):
    resp = _post(args.url, "/index", json={"path": args.path})
    if resp.status_code >= 400:
        print(f"Error {resp.status_code}: {resp.json().get('detail', resp.text)}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(resp.json(), indent=2))
    print("\nRun 'python cli.py status' to check progress.")


def cmd_status(args):
    resp = _get(args.url, "/index/status")
    resp.raise_for_status()
    print(json.dumps(resp.json(), indent=2))


def cmd_query(args):
    resp = _post(args.url, "/query", json={"question": args.question, "top_k": args.top_k})
    if resp.status_code != 200:
        detail = resp.json().get("detail", resp.text) if resp.headers.get("content-type", "").startswith("application/json") else resp.text
        print(f"Error {resp.status_code}: {detail}", file=sys.stderr)
        sys.exit(1)

    data = resp.json()
    print("\nAnswer:")
    print(data["answer"])
    print("\nReferences:")
    for ref in data["references"]:
        print(f"  -> {ref['function']} | {ref['file']}:{ref['line']}")


def cmd_stats(args):
    resp = _get(args.url, "/stats")
    resp.raise_for_status()
    data = resp.json()
    print(f"Total chunks : {data['total_chunks']}")
    print(f"Functions    : {data['functions']}")
    print(f"Classes      : {data['classes']}")
    print(f"Unique files : {data['unique_files']}")


def cmd_search(args):
    resp = _get(args.url, "/chunks/search", params={"name": args.name})
    resp.raise_for_status()
    data = resp.json()
    print(f"Found {data['total']} match(es) for '{args.name}':\n")
    for c in data["chunks"]:
        print(f"  [{c['type']}] {c['name']}  |  {c['file']}:{c['start_line']}")


def cmd_health(args):
    resp = _get(args.url, "/health")
    resp.raise_for_status()
    print(json.dumps(resp.json(), indent=2))


def main():
    parser = argparse.ArgumentParser(
        prog="specmind",
        description="Query and manage a SpecMind server from the command line.",
    )
    parser.add_argument(
        "--url", default=DEFAULT_URL,
        help=f"SpecMind API base URL (default: {DEFAULT_URL}, or set $SPECMIND_URL)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_index = sub.add_parser("index", help="Build/rebuild the index for a codebase path")
    p_index.add_argument("path", help="Path to the codebase to index (server-side path)")
    p_index.set_defaults(func=cmd_index)

    p_status = sub.add_parser("status", help="Check indexing status")
    p_status.set_defaults(func=cmd_status)

    p_query = sub.add_parser("query", help="Ask a natural language question about the codebase")
    p_query.add_argument("question", help="Your question, e.g. 'How does authentication work?'")
    p_query.add_argument("--top-k", type=int, default=3, dest="top_k", help="Number of chunks to retrieve (default: 3)")
    p_query.set_defaults(func=cmd_query)

    p_stats = sub.add_parser("stats", help="Show codebase statistics")
    p_stats.set_defaults(func=cmd_stats)

    p_search = sub.add_parser("search", help="Search chunks by function/class name")
    p_search.add_argument("name", help="Name (or substring) to search for")
    p_search.set_defaults(func=cmd_search)

    p_health = sub.add_parser("health", help="Check server health")
    p_health.set_defaults(func=cmd_health)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()