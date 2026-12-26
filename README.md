---
title: SpecMind
emoji: 🔎
colorFrom: blue
colorTo: indigo
sdk: gradio
app_file: app.py
pinned: false
---

# SpecMind

SpecMind is a self-hosted workspace for exploring mixed-language codebases. Ask a question in natural language, find relevant code, or look up a name or text. Answers include numbered source references with file paths, line ranges, and expandable excerpts.

## Run locally

Use Python 3.11 or newer. Install dependencies in a virtual environment.

```sh
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# macOS/Linux
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Set an administrator token before starting Uvicorn as described below and unlock [the workspace](http://127.0.0.1:8000/).

- Choose **Public GitHub repository** and paste a URL such as `https://github.com/owner/repo`. SpecMind uses Git to fetch the default branch into a temporary checkout.
- Choose **Local directory** and enter a project path on the machine running SpecMind. For a private GitHub repository, use your organization's normal Git credentials to clone it on that machine, then index the checkout. SpecMind never needs the GitHub credential.

Git checkouts include tracked files and unignored untracked files. Ignored untracked files are skipped. Ordinary folders also work. **Find text or a name** queries SQLite directly. **Find relevant code** uses the embedding model and works without Ollama.

## Access tokens

Generate separate secrets with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Set `SPECMIND_ADMIN_TOKEN` in the server environment and optionally set a different `SPECMIND_VIEWER_TOKEN`. The API stays locked until the administrator token is configured. Tokens must use URL-safe characters and be at least 32 characters long.

For a local PowerShell session, generate a fresh token and start the API in the same terminal.

```powershell
$env:SPECMIND_ADMIN_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:SPECMIND_ADMIN_TOKEN
python -m uvicorn main:app
```

- Administrators can search, read excerpts, and rebuild the index. On a shared host, set `SPECMIND_INDEX_ROOT` to limit which local directories the API can index.
- Viewers can search and read any source in the active index. Use a separate instance for repositories with different access requirements.
- Paste the appropriate token into the browser unlock form. The page keeps it in memory until reload. For CLI and evaluation commands set `SPECMIND_TOKEN`, or send `Authorization: Bearer <token>` from an API client. In the interactive docs, use **Authorize**.
- SpecMind accepts plain HTTP for direct loopback development. For deployment, set `SPECMIND_REQUIRE_HTTPS=1`. Keep tokens in server environment settings or a local ignored `.env` file for Compose. The filesystem CLI `indexer.py` uses the caller's existing host permissions.

To use **Ask a question**, install [Ollama](https://ollama.com/), start it, and run `ollama pull qwen2.5-coder:3b`. Set `OLLAMA_MODEL` to use a different installed model. The index and repository contents stay on the server, and retrieved excerpts are sent to the configured Ollama endpoint.

## Run with Docker Compose

Copy `.env.example` to `.env` and set your administrator token. Put your projects under `./codebase`, or set `SPECMIND_CODEBASE_DIR` to another directory on the Docker host. Compose mounts that directory read-only at `/app/codebase`. For a public GitHub-only setup, the directory can be empty.

```sh
docker compose up -d --build
docker compose exec ollama ollama pull qwen2.5-coder:3b
```

Open [the workspace](http://localhost:8000/) and index `/app/codebase` or a subdirectory. Compose persists the SQLite index, embedding cache, and Ollama models in named volumes. If upgrading an older Compose deployment, rebuild the index from the workspace. Your previous host artifacts remain available to native installs.

Compose reads the access tokens from its environment or the local `.env` file and binds to loopback by default. Docker networking can present even a local browser connection as a non-loopback peer. In that setup, use HTTPS or run Uvicorn directly for HTTP development.

For a shared deployment, expose only the HTTPS reverse proxy. Keep the Uvicorn listener private, set `SPECMIND_REQUIRE_HTTPS=1`, and configure `FORWARDED_ALLOW_IPS` with the exact proxy IP. Have the proxy overwrite client-supplied forwarding headers and set `X-Forwarded-Proto: https` after TLS termination. Serve the CLI and browser the final HTTPS URL. Rejecting an HTTP request at the app does not prevent an arbitrary client from putting a token on the wire, so keep the public origin HTTPS-only. Run one API worker per instance so indexing status and job coordination are shared.

### Company-local setup

Run SpecMind and Ollama on infrastructure your team controls. Mount only the directory containing approved checkouts, or set `SPECMIND_INDEX_ROOT` on a native install. Administrators can enter absolute paths inside that root or paths relative to it. Set `SPECMIND_ALLOW_GITHUB=0` to disable public GitHub indexing and remote commit comparisons. Private checkouts can still be indexed, and local commit comparisons use the Git history already on the host.

Install the Ollama model and cache the embedding model before restricting outbound access. Set `HF_HUB_OFFLINE=1` to use the cached embedding model and enforce any network restrictions at the host boundary. Keep SQLite snapshots and backups behind the same access controls as the source itself. Each instance has one active index with shared reader access. Run separate instances and data volumes for repositories whose readers differ.

## Vercel and private deployments

Vercel can host a public landing page or a demo that uses public code. For the private workspace, host the UI, FastAPI, Ollama, and SQLite on a machine you control with persistent storage. Vercel Functions have a read-only filesystem with temporary scratch storage, while SpecMind expects durable snapshots and a long-running indexing worker. A function on Vercel also cannot reach Ollama on your laptop by calling `localhost`. [Vercel runtime filesystem and lifecycle](https://vercel.com/docs/functions/runtimes)

A Vercel proxy that forwards API calls would put questions and excerpts in the proxy's request path. To keep that data on your infrastructure, have users open the workspace directly on your own HTTPS host. Keep private source and index files out of deployment uploads.

### Handling untrusted source

The current workspace accepts public GitHub URLs and administrator-selected directories. It does not accept uploaded archives or provide tenant isolation. The API limits request bodies to 64 KiB. Deployment mode requires a configured root for local indexing. Use a separate instance and index volume per trust boundary. Before opening arbitrary uploads to multiple users, add per-tenant authorization and storage, a sandboxed non-root ingestion worker, and quotas on upload bytes, disk, CPU, and job concurrency. The current file and chunk limits apply after Git fetch, so the host still needs disk and network limits.

SpecMind parses source as data and does not run repository code. It skips common secret files and linked paths, but source can still contain embedded credentials. Keep private repositories and their snapshots under restricted host permissions. Use a trusted Ollama endpoint because it receives source excerpts.

## CLI

```sh
python indexer.py path/to/project
python cli.py index path/to/project
python cli.py status
python cli.py query "How does indexing work?"
python cli.py query "parse_codebase" --sources-only
python cli.py search parse
python cli.py stats
python cli.py health
```

`indexer.py` builds the index locally. The other commands contact a running API, so local paths passed to `cli.py index` are relative to the server. Both indexing commands accept public GitHub repository URLs. Use `--url` before the command or set `SPECMIND_URL` to target another instance.

## API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/` | Browser workspace |
| GET | `/docs` | Interactive API reference |
| GET | `/access` | Current role and enabled indexing sources |
| POST | `/index` | Start a background index build with `{"path": "..."}` |
| GET | `/index/status` | Check whether a build is running or failed |
| POST | `/query` | Generate an answer and source references |
| POST | `/retrieve` | Return the source references without generation |
| GET | `/chunks/search?name=parse` | Find symbol names, filenames, or literal matches in text chunks |
| GET | `/chunks/file?path=...` | Browse chunks in a file |
| GET | `/chunks/type?type=function` | Browse `function`, `class`, or `text` chunks |
| GET | `/stats` | Count chunks and indexed files |
| GET | `/health` | Check whether the vector index can be read |

Both question endpoints accept `{"question": "How does parsing work?", "top_k": 3}`. The supported range is 1–12 sources. References preserve the original `function`, `file`, and `line` fields and include `end_line`, `type`, and `excerpt`.

The workspace displays the active repository separately from the requested rebuild. A failed build leaves the previous snapshot active. Older indexes display a sample file until the next successful rebuild records the repository source.

GitHub indexes display the indexed commit. Use **Open on GitHub** to open the exact line at that commit. Local indexes offer **Open in VS Code** where the same server path is available to your editor.

For an implementation question, the workspace can show a **Static call trace** with caller and callee locations. It follows directly named calls and resolvable imports in Python and JS/TS. Dynamic dispatch, package aliases, and calls the parser cannot resolve may be absent.

Use **Explain the logic step by step** for a walkthrough of inputs, decisions, calls, outputs, and error paths that have source evidence. This mode retrieves at least eight excerpts when available and follows up to three call edges from the starting symbol. In the CLI use `python cli.py query "How does indexing work?" --walkthrough`. API callers can send `"walkthrough": true` to `POST /query`. Walkthroughs use a larger local Ollama context and may take longer.

Use **Use previous questions** to continue a topic or **Start fresh** to clear it. The browser keeps up to three recent successful questions in memory and clears them when the active index changes. Open a citation and choose **Explain this line** to ground a walkthrough in that location. The server uses indexed source for the selected file and line. API callers using `prior_questions` or `focus: {"file": "...", "line": 42}` must include the `revision` returned by `GET /index/status` under `active_index`.

**Evidence coverage** shows how many retrieved excerpts were cited and tracks recognized question parts as answered, partial, or unanswered. A Python system overview with a verified launch guard starts at that call and shows statically resolved call sites. Use **Explore repository map** to start a whole-system or file-specific walkthrough. Runtime wiring and measured production outcomes may require evidence outside the indexed code.

**Compare commits** accepts two full commit SHAs from the active repository. It reads changed source around bounded diff regions, keeps citations on the changed lines, and asks Ollama for a before-and-after explanation. For a Python assignment that becomes conditional, SpecMind can describe the branch directly from the parsed diff when the model abstains. For public GitHub indexes, links open the exact commit and lines. Local history is available to administrators when the indexed path is the Git root. GitHub comparison fetches both commits into temporary storage. Comparing commits does not replace the active index.

## Evaluate search and answers

Index one of the example repositories, then run its suite against the running server.

```sh
python evaluate.py chordcloud
python evaluate.py studyspace
python evaluate.py specmind
python evaluate.py chordcloud --retrieval-only
```

The runner checks expected files, explanation terms, exact evidence text, and abstention on an unsupported question. It exits nonzero if a check fails. Keep the repository snapshot and Ollama model fixed when comparing changes.

Run the regression suite with `python -m unittest discover -s tests`. For a deployment smoke test, index a public repository with GitHub enabled, then index a local checkout from the configured root and run a source search. In a local-only deployment, confirm that the workspace offers only **Local directory**.

## How indexing and retrieval work

- Python uses the standard-library AST to extract functions, classes, and docstrings. JavaScript and TypeScript, including JSX and TSX, use [Tree-sitter](https://github.com/tree-sitter/py-tree-sitter) to index named functions, components declared as functions, methods, and classes. Code outside named declarations, such as startup configuration, is indexed separately. Rebuild an older index to pick up new parser coverage.
- Other supported files use bounded, overlapping text chunks with source line ranges. Formats include JavaScript, TypeScript, Go, Rust, Java, C/C++, C#, Ruby, PHP, shell, SQL, HTML, CSS, Markdown, JSON, YAML, TOML, and Dockerfiles. Non-Python source must be UTF-8. The parser skips common dependency and build directories, linked files, known lockfiles, binary files, and files larger than 512 KiB.
- Sentence Transformers embeds the chunks with `all-MiniLM-L6-v2`. SQLite commits the serialized FAISS index and its source metadata together. Readers refresh when a new revision appears, so they can keep using the previous snapshot until a rebuild commits.
- Rebuilds of the same repository reuse vectors for unchanged embedding inputs, encode new inputs, and leave deleted chunks out of the next snapshot. GitHub rebuilds still fetch and parse a fresh checkout. The first rebuild of a legacy snapshot warms the incremental cache.
- Retrieval combines FAISS similarity with rarity-weighted keyword matches over names, paths, and code. Exact names rank first, overlapping results are down-ranked, and the UI displays matched terms. Implementation questions prioritize application code while still allowing explicit documentation and test searches.
- Ollama receives query-focused excerpts with numbered lines and returns [structured output](https://docs.ollama.com/api/generate). Each statement identifies supporting lines, which SpecMind resolves to exact repository text and file line numbers. If no answer passes the checks, SpecMind shows the retrieved sources.

`SPECMIND_DB` overrides the SQLite path. Older local SQLite and FAISS files can be read together using `SPECMIND_LEGACY_INDEX` for the old FAISS path. The next successful build stores both in SQLite. `SPECMIND_INDEX_ROOT` limits local directories accepted by the API. `OLLAMA_URL` overrides the generation endpoint and defaults to `http://localhost:11434/api/generate`.

## License

MIT
