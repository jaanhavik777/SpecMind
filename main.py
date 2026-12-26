import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import requests
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from retriever import Retriever
from llm import MODEL, query_codebase, references_for
from database import active_snapshot, get_chunks_by_file, get_chunks_by_type, search_chunks_by_name, get_stats
from indexer import build_index
from repository import github_enabled, github_repository, index_repository
from access import LimitRequestBody, protect_api
from comparison import compare_commits

logger = logging.getLogger(__name__)
WEB = Path(__file__).with_name("web")
status_lock = threading.Lock()
comparison_slot = threading.BoundedSemaphore(1)
indexing_status = {"running": False, "last_path": None, "last_result": None, "error": None}


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.retriever = Retriever()
    yield


app = FastAPI(title="SpecMind", description="Query your codebase with natural language", lifespan=lifespan)
app.add_middleware(LimitRequestBody)
app.middleware("http")(protect_api)
app.mount("/assets", StaticFiles(directory=WEB), name="assets")


def openapi():
    if app.openapi_schema is None:
        schema = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
        schema.setdefault("components", {})["securitySchemes"] = {
            "SpecMindToken": {"type": "http", "scheme": "bearer"}
        }
        schema["security"] = [{"SpecMindToken": []}]
        app.openapi_schema = schema
    return app.openapi_schema


app.openapi = openapi


@app.get("/", include_in_schema=False)
def workspace():
    return FileResponse(WEB / "index.html")


@app.get("/access")
def access_status(request: Request):
    return {"role": request.state.role, "github_indexing": github_enabled(),
            "local_indexing": local_indexing_enabled()}


def local_indexing_enabled() -> bool:
    return os.environ.get("SPECMIND_REQUIRE_HTTPS", "0") == "0" or bool(os.environ.get("SPECMIND_INDEX_ROOT"))


class SourceFocus(BaseModel):
    file: str = Field(min_length=1, max_length=4096)
    line: int = Field(ge=1)


class QueryRequest(BaseModel):
    question: str = Field(max_length=2000)
    top_k: int = Field(default=3, ge=1, le=12)
    walkthrough: bool = False
    prior_questions: list[Annotated[str, Field(max_length=500)]] = Field(default_factory=list, max_length=3)
    revision: str | None = Field(default=None, max_length=64)
    focus: SourceFocus | None = None

class IndexRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class ComparisonRequest(BaseModel):
    before: str = Field(pattern=r"^[0-9a-f]{40}$")
    after: str = Field(pattern=r"^[0-9a-f]{40}$")
    question: str = Field(default="How did the behavior change?", min_length=1, max_length=2000)
    revision: str = Field(min_length=1, max_length=64)

def run_indexing(path: str):
    result = None
    error = None
    try:
        result = index_repository(path, build_index)
    except ValueError as exc:
        error = str(exc)
    except Exception as exc:
        logger.error("Index build failed for %s (%s)", ascii(path), ascii(type(exc).__name__))
        error = "Indexing failed. Check the server logs for details."
    finally:
        with status_lock:
            indexing_status.update(running=False, last_result=result, error=error)


def retrieve_sources(payload: QueryRequest, request: Request, *, walkthrough: bool = False,
                     contextual: bool = False):
    if not payload.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty")

    history = [item.strip()[:500] for item in payload.prior_questions if item.strip()] if contextual else []
    question = payload.question
    if history:
        question += "\nEarlier topic: " + " ".join(history[-2:])
    focus = (payload.focus.file, payload.focus.line) if contextual and payload.focus else None
    try:
        chunks = request.app.state.retriever.retrieve(
            question, top_k=max(payload.top_k, 8) if walkthrough else payload.top_k,
            trace=True, walkthrough=walkthrough, focus=focus,
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="That source line is no longer in the active index.")
    except Exception:
        logger.exception("Retrieval failed")
        raise HTTPException(status_code=503, detail="Retrieval is unavailable. Check the embedding model and index in the server logs.")

    if not chunks:
        raise HTTPException(status_code=404, detail="No searchable index yet. Index a codebase first.")
    return chunks


@app.post("/retrieve")
def retrieve(payload: QueryRequest, request: Request):
    chunks = retrieve_sources(payload, request)
    return {"references": references_for(chunks), "trace": chunks[0].get("trace", [])}


@app.post("/query")
def query(payload: QueryRequest, request: Request):
    if (payload.prior_questions or payload.focus) and not payload.revision:
        raise HTTPException(status_code=400, detail="An index revision is required for contextual questions.")
    if payload.revision and (active_snapshot() or {}).get("revision") != payload.revision:
        raise HTTPException(status_code=409, detail="The active index changed. Start a new question.")
    chunks = retrieve_sources(payload, request, walkthrough=payload.walkthrough, contextual=True)
    if payload.revision and (active_snapshot() or {}).get("revision") != payload.revision:
        raise HTTPException(status_code=409, detail="The active index changed. Start a new question.")
    return answer_from_sources(payload.question, chunks, walkthrough=payload.walkthrough,
                               prior_questions=payload.prior_questions,
                               focus=(payload.focus.file, payload.focus.line) if payload.focus else None)


def answer_from_sources(question, chunks, **options):
    try:
        return query_codebase(question, chunks, **options)
    except requests.exceptions.ConnectionError:
        raise HTTPException(status_code=503, detail="Ollama is not running. Start it with 'ollama serve'")
    except requests.exceptions.Timeout:
        raise HTTPException(status_code=504, detail="LLM timed out. Try a shorter question or restart Ollama")
    except requests.exceptions.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            raise HTTPException(status_code=503, detail=f"The configured Ollama model is missing. Run 'ollama pull {MODEL}' on the Ollama host.")
        logger.exception("Ollama request failed")
        raise HTTPException(status_code=502, detail="Ollama could not generate an answer.")
    except (requests.exceptions.RequestException, KeyError, ValueError):
        logger.exception("Invalid Ollama response")
        raise HTTPException(status_code=502, detail="Ollama returned an invalid response.")


@app.post("/compare")
def compare(payload: ComparisonRequest, request: Request):
    active = active_snapshot() or {}
    source = active.get("source")
    if not source or active.get("revision") != payload.revision:
        raise HTTPException(status_code=409, detail="Select the active indexed repository before comparing commits.")
    if source.startswith("https://github.com/") and not github_enabled():
        raise HTTPException(status_code=403, detail="GitHub downloads are disabled on this host.")
    if not source.startswith("https://github.com/") and request.state.role != "admin":
        raise HTTPException(status_code=403, detail="Only administrators can compare local repository history.")
    root = os.environ.get("SPECMIND_INDEX_ROOT")
    if root and not source.startswith("https://github.com/") and not Path(source).resolve().is_relative_to(Path(root).resolve()):
        raise HTTPException(status_code=403, detail="The repository is outside the configured codebase root.")
    if not comparison_slot.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="A commit comparison download is already in progress.")
    try:
        chunks, summary = compare_commits(source, payload.before, payload.after, payload.question)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        comparison_slot.release()
    if not chunks:
        return {"comparison": summary, "references": [], "evidence": [], "statements": [],
                "answer": "No supported text changes were found in the inspected files."}
    try:
        result = answer_from_sources(payload.question, chunks, walkthrough=True, comparison=True)
    except HTTPException as exc:
        result = {"answer": exc.detail, "references": references_for(chunks), "evidence": [], "statements": []}
    result["comparison"] = summary
    return result


@app.get("/overview")
def overview(page: int = Query(default=1, ge=1), search: str = Query(default="", max_length=200)):
    from database import repository_map

    return repository_map(page, search)

@app.post("/index")
def index(request: IndexRequest):
    source = request.path.strip()
    try:
        remote = github_repository(source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if remote is not None and not github_enabled():
        raise HTTPException(status_code=403, detail="GitHub downloads are disabled on this host. Use a local checkout.")
    if remote is None:
        root = os.environ.get("SPECMIND_INDEX_ROOT")
        if not local_indexing_enabled():
            raise HTTPException(status_code=403, detail="Set a codebase root to enable local indexing on a deployed host.")
        try:
            if not source:
                raise ValueError
            requested = Path(source).expanduser()
            if root and not requested.is_absolute():
                configured_root = Path(root).resolve()
                original = requested.resolve()
                if not original.is_relative_to(configured_root) or not original.is_dir():
                    requested = configured_root / requested
            path = requested.resolve(strict=True)
            if not path.is_dir():
                raise ValueError
        except (OSError, RuntimeError, ValueError):
            raise HTTPException(status_code=400, detail="Choose an existing directory on the server or enter a public GitHub URL.")
        if root and not path.is_relative_to(Path(root).resolve()):
            raise HTTPException(status_code=403, detail="Choose a directory within the configured codebase root.")
        source = str(path)

    with status_lock:
        if indexing_status["running"]:
            raise HTTPException(status_code=409, detail="Indexing already in progress")
        indexing_status.update(running=True, last_path=request.path, last_result=None, error=None)
        try:
            threading.Thread(target=run_indexing, args=(source,)).start()
        except RuntimeError:
            indexing_status.update(running=False, error="Could not start the indexing worker.")
            raise HTTPException(status_code=503, detail=indexing_status["error"])

    return {"status": "indexing started", "path": request.path}

@app.get("/index/status")
def index_status():
    with status_lock:
        return {
            "running": indexing_status["running"],
            "last_path": indexing_status["last_path"],
            "chunks_indexed": indexing_status["last_result"],
            "error": indexing_status["error"],
            "active_index": active_snapshot(),
        }

@app.get("/health")
def health(request: Request):
    try:
        count = request.app.state.retriever.count()
    except (RuntimeError, ValueError):
        logger.exception("Index could not be loaded")
        return {"status": "degraded", "chunks_indexed": 0}
    return {"status": "ok", "chunks_indexed": count}

@app.get("/stats")
def stats():
    return get_stats()

@app.get("/chunks/file")
def chunks_by_file(path: str):
    chunks = get_chunks_by_file(path)
    if not chunks:
        raise HTTPException(status_code=404, detail="No chunks found for that file")
    return {"file": path, "total": len(chunks), "chunks": chunks}

@app.get("/chunks/type")
def chunks_by_type(type: str):
    if type not in ("function", "class", "text"):
        raise HTTPException(status_code=400, detail="Type must be 'function', 'class', or 'text'")
    chunks = get_chunks_by_type(type)
    return {"type": type, "total": len(chunks), "chunks": chunks}

@app.get("/chunks/search")
def search_chunks(name: str = Query(min_length=1, max_length=200), limit: int | None = Query(default=None, ge=1, le=200)):
    chunks = search_chunks_by_name(name, limit)
    return {"query": name, "total": len(chunks), "chunks": chunks}
