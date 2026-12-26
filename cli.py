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
from urllib.parse import urlsplit

import requests

DEFAULT_URL = os.environ.get("SPECMIND_URL", "http://localhost:8000")


def access_headers(url):
    token = os.environ.get("SPECMIND_TOKEN")
    target = urlsplit(url)
    if token and target.scheme != "https" and not (
        target.scheme == "http" and target.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise requests.RequestException("HTTPS is required before sending a SpecMind token.")
    return {"Authorization": f"Bearer {token}"} if token else {}


def api_request(method, url, path, *, timeout, **kwargs):
    headers = access_headers(url)
    with requests.Session() as session:
        if urlsplit(url).scheme == "http" and headers:
            session.trust_env = False
        response = session.request(method, f"{url}{path}", headers=headers, timeout=timeout,
                                   allow_redirects=not headers, **kwargs)
    if headers and response.is_redirect:
        raise requests.RequestException("Use the final SpecMind URL directly when sending an access token.")
    response.raise_for_status()
    return response


def _get(url, path, **kwargs):
    return api_request("GET", url, path, timeout=15, **kwargs)


def _post(url, path, *, timeout=15, **kwargs):
    return api_request("POST", url, path, timeout=timeout, **kwargs)


def cmd_index(args):
    resp = _post(args.url, "/index", json={"path": args.path})
    print(json.dumps(resp.json(), indent=2))
    print("\nRun 'python cli.py status' to check progress.")


def cmd_status(args):
    resp = _get(args.url, "/index/status")
    print(json.dumps(resp.json(), indent=2))


def cmd_query(args):
    endpoint = "/retrieve" if args.sources_only else "/query"
    resp = _post(args.url, endpoint, timeout=360,
                 json={"question": args.question, "top_k": args.top_k, "walkthrough": args.walkthrough})

    data = resp.json()
    if "answer" in data:
        print("\nAnswer:")
        print(data["answer"])
    if data.get("trace"):
        print("\nStatic call trace:")
        for edge in data["trace"]:
            print(f"  {edge['caller']} ({edge['file']}:{edge['line']}) -> "
                  f"{edge['callee']} ({edge['target_file']}:{edge['target_line']}) [{edge['kind']}]")
    print("\nReferences:")
    for number, ref in enumerate(data["references"], start=1):
        print(f"  [{number}] {ref['function']} | {ref['file']}:{ref['line']}")
        if ref.get("source_url"):
            print(f"      {ref['source_url']}#L{ref['line']}-L{ref['end_line']}")
        for evidence in data.get("evidence", []):
            if evidence["source"] == number:
                start, end = evidence["line"], evidence["end_line"]
                location = str(start) if start == end else f"{start}-{end}"
                print(f"      {location} | {evidence['text']}")
        if args.sources_only:
            print(ref["excerpt"])


def cmd_stats(args):
    resp = _get(args.url, "/stats")
    data = resp.json()
    print(f"Total chunks : {data['total_chunks']}")
    print(f"Functions    : {data['functions']}")
    print(f"Classes      : {data['classes']}")
    print(f"Unique files : {data['unique_files']}")
    if "text_chunks" in data:
        print(f"Text chunks  : {data['text_chunks']}")


def cmd_search(args):
    resp = _get(args.url, "/chunks/search", params={"name": args.name})
    data = resp.json()
    print(f"Found {data['total']} match(es) for '{args.name}':\n")
    for c in data["chunks"]:
        print(f"  [{c['type']}] {c['name']}  |  {c['file']}:{c['start_line']}")


def cmd_health(args):
    resp = _get(args.url, "/health")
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
    p_index.add_argument("path", help="Server-side codebase path or public GitHub repository URL")
    p_index.set_defaults(func=cmd_index)

    p_status = sub.add_parser("status", help="Check indexing status")
    p_status.set_defaults(func=cmd_status)

    p_query = sub.add_parser("query", help="Ask a natural language question about the codebase")
    p_query.add_argument("question", help="Your question, e.g. 'How does authentication work?'")
    p_query.add_argument("--top-k", type=int, default=3, dest="top_k", help="Number of chunks to retrieve (default: 3)")
    query_mode = p_query.add_mutually_exclusive_group()
    query_mode.add_argument("--sources-only", action="store_true", help="Show relevant code without calling Ollama")
    query_mode.add_argument("--walkthrough", action="store_true", help="Explain the relevant logic step by step")
    p_query.set_defaults(func=cmd_query)

    p_stats = sub.add_parser("stats", help="Show codebase statistics")
    p_stats.set_defaults(func=cmd_stats)

    p_search = sub.add_parser("search", help="Find names, filenames, and text matches")
    p_search.add_argument("name", help="Name or literal text to search for")
    p_search.set_defaults(func=cmd_search)

    p_health = sub.add_parser("health", help="Check server health")
    p_health.set_defaults(func=cmd_health)

    args = parser.parse_args()
    args.url = args.url.rstrip("/")
    try:
        args.func(args)
    except requests.exceptions.HTTPError as exc:
        response = exc.response
        try:
            detail = response.json().get("detail", response.reason)
        except (ValueError, AttributeError):
            detail = response.reason
        print(f"Error {response.status_code}: {detail}", file=sys.stderr)
        sys.exit(1)
    except requests.exceptions.RequestException as exc:
        print(f"Could not complete the request to {args.url}: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
