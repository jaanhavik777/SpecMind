from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from retriever import Retriever
from llm import query_codebase
from database import get_chunks_by_file, get_chunks_by_type, search_chunks_by_name, get_stats
from indexer import build_index, load_index
import requests
import threading

app = FastAPI(title="SpecMind", description="Query your codebase with natural language")

retriever = None
indexing_status = {"running": False, "last_path": None, "last_result": None, "error": None}

@app.on_event("startup")
def startup():
    global retriever
    retriever = Retriever()

class QueryRequest(BaseModel):
    question: str
    top_k: int = 3

class IndexRequest(BaseModel):
    path: str

def run_indexing(path: str):
    global indexing_status
    indexing_status["running"] = True
    indexing_status["error"] = None
    try:
        build_index(path)
        retriever.index, retriever.metadata = load_index()
        indexing_status["last_path"] = path
        indexing_status["last_result"] = retriever.index.ntotal
    except Exception as e:
        indexing_status["error"] = str(e)
    finally:
        indexing_status["running"] = False

@app.post("/query")
def query(request: QueryRequest):
    if not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty")

    try:
        chunks = retriever.retrieve(request.question, top_k=request.top_k)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Retrieval failed: {str(e)}")

    if not chunks:
        raise HTTPException(status_code=404, detail="No relevant code found")

    retriever.unload_model()

    try:
        result = query_codebase(request.question, chunks)
    except requests.exceptions.ConnectionError:
        raise HTTPException(status_code=503, detail="Ollama is not running. Start it with 'ollama serve'")
    except requests.exceptions.Timeout:
        raise HTTPException(status_code=504, detail="LLM timed out. Try a shorter question or restart Ollama")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"LLM error: {str(e)}")
    finally:
        retriever.reload_model()

    return result

@app.post("/index")
def index(request: IndexRequest):
    import os
    if not os.path.exists(request.path):
        raise HTTPException(status_code=400, detail=f"Path not found: {request.path}")

    if indexing_status["running"]:
        raise HTTPException(status_code=409, detail="Indexing already in progress")

    thread = threading.Thread(target=run_indexing, args=(request.path,))
    thread.start()

    return {"status": "indexing started", "path": request.path}

@app.get("/index/status")
def index_status():
    return {
        "running": indexing_status["running"],
        "last_path": indexing_status["last_path"],
        "chunks_indexed": indexing_status["last_result"],
        "error": indexing_status["error"]
    }

@app.get("/health")
def health():
    return {
        "status": "ok",
        "chunks_indexed": retriever.index.ntotal
    }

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
    if type not in ("function", "class"):
        raise HTTPException(status_code=400, detail="Type must be 'function' or 'class'")
    chunks = get_chunks_by_type(type)
    return {"type": type, "total": len(chunks), "chunks": chunks}

@app.get("/chunks/search")
def search_chunks(name: str):
    chunks = search_chunks_by_name(name)
    return {"query": name, "total": len(chunks), "chunks": chunks}