"""Gradio interface for running SpecMind on a free Hugging Face Space."""

import os
import threading

import gradio as gr

try:
    import spaces
except ImportError:
    class _SpacesFallback:
        @staticmethod
        def GPU(func=None, **_kwargs):
            return func if func is not None else (lambda f: f)

    spaces = _SpacesFallback()

from database import get_stats, init_db, search_chunks_by_name
from indexer import build_index
from repository import index_repository
from retriever import Retriever

os.environ.setdefault("SPECMIND_DB", "specmind.db")
init_db()

retriever = Retriever()
index_lock = threading.Lock()


def _format_stats() -> str:
    stats = get_stats()
    return (
        f"**Chunks:** {stats['total_chunks']}  |  "
        f"**Files:** {stats['unique_files']}  |  "
        f"**Functions:** {stats['functions']}  |  "
        f"**Classes:** {stats['classes']}  |  "
        f"**Text:** {stats['text_chunks']}"
    )


def _format_chunks(chunks: list[dict]) -> str:
    if not chunks:
        return "No matching code found. Index a public GitHub repository first or try another query."
    blocks = []
    for i, chunk in enumerate(chunks, 1):
        name = chunk.get("name") or chunk.get("function") or "chunk"
        file_path = chunk.get("file", "")
        start = chunk.get("start_line") or chunk.get("line") or 1
        end = chunk.get("end_line") or start
        kind = chunk.get("type", "code")
        code = (chunk.get("code") or chunk.get("excerpt") or "").strip()
        if len(code) > 2000:
            code = code[:2000] + "\n# ... (truncated)"
        blocks.append(f"### {i}. `{name}` ({kind})\n**File:** `{file_path}` (lines {start}–{end})\n\n```\n{code}\n```")
    return "\n\n---\n\n".join(blocks)


@spaces.GPU(duration=120)
def index_github_repo(url: str):
    url = (url or "").strip()
    if not url.startswith("https://github.com/"):
        return "Please enter a public GitHub URL like `https://github.com/owner/repo`.", _format_stats()
    if not index_lock.acquire(blocking=False):
        return "Another index build is already running. Please wait a moment.", _format_stats()
    try:
        count = index_repository(url, build_index)
        return f"Indexed **{count}** chunks from `{url}`.", _format_stats()
    except Exception as exc:
        return f"Indexing failed: {exc}", _format_stats()
    finally:
        index_lock.release()


@spaces.GPU(duration=60)
def semantic_search(question: str, top_k: int) -> str:
    question = (question or "").strip()
    if not question:
        return "Enter a question or description of the code you want to find."
    try:
        results = retriever.retrieve(question, top_k=int(top_k))
    except Exception as exc:
        return f"Search failed: {exc}"
    return _format_chunks(results)


def keyword_search(term: str, limit: int) -> str:
    term = (term or "").strip()
    if not term:
        return "Enter a symbol name, filename, or text to search for."
    results = search_chunks_by_name(term, limit=int(limit))
    return _format_chunks(results)


with gr.Blocks(title="SpecMind") as demo:
    gr.Markdown(
        "# SpecMind\n"
        "Index a public GitHub repository and search it with semantic retrieval or exact symbol/text lookup."
    )
    stats_md = gr.Markdown(_format_stats())

    with gr.Tab("Index Repository"):
        repo_url = gr.Textbox(
            label="Public GitHub repository URL",
            placeholder="https://github.com/jaanhavik777/SpecMind",
        )
        index_btn = gr.Button("Build Index", variant="primary")
        index_status = gr.Markdown()
        index_btn.click(index_github_repo, inputs=[repo_url], outputs=[index_status, stats_md])

    with gr.Tab("Find Relevant Code (Semantic)"):
        query_input = gr.Textbox(
            label="What are you looking for?",
            placeholder="How does indexing and chunking work?",
        )
        top_k = gr.Slider(minimum=1, maximum=12, value=5, step=1, label="Number of results")
        search_btn = gr.Button("Search", variant="primary")
        semantic_out = gr.Markdown()
        search_btn.click(semantic_search, inputs=[query_input, top_k], outputs=[semantic_out])
        query_input.submit(semantic_search, inputs=[query_input, top_k], outputs=[semantic_out])

    with gr.Tab("Find Text or Name (Exact)"):
        term_input = gr.Textbox(
            label="Symbol name or text",
            placeholder="parse_codebase",
        )
        limit = gr.Slider(minimum=1, maximum=25, value=10, step=1, label="Max results")
        kw_btn = gr.Button("Find Matches", variant="primary")
        kw_out = gr.Markdown()
        kw_btn.click(keyword_search, inputs=[term_input, limit], outputs=[kw_out])
        term_input.submit(keyword_search, inputs=[term_input, limit], outputs=[kw_out])

    with gr.Tab("Stats"):
        refresh_btn = gr.Button("Refresh Stats")
        refresh_btn.click(_format_stats, outputs=[stats_md])


if __name__ == "__main__":
    demo.launch(server_name="0.0.0.0", server_port=int(os.environ.get("PORT", "7860")))
