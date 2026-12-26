import os
from pathlib import Path
from threading import Lock
from uuid import uuid4

import faiss
import numpy as np
from parser import parse_codebase
from database import init_db, read_snapshot, save_snapshot
from repository import index_repository

EMBEDDING_MODEL = 'all-MiniLM-L6-v2'
EMBEDDING_VERSION = f"{EMBEDDING_MODEL}:1"
INDEX_PATH = Path(os.environ.get("SPECMIND_LEGACY_INDEX", "specmind.index"))
_model_lock = Lock()
_model = None


def encode(texts: list[str], *, progress: bool = False):
    global _model
    with _model_lock:
        if _model is None:
            from sentence_transformers import SentenceTransformer

            _model = SentenceTransformer(EMBEDDING_MODEL)
        return np.asarray(_model.encode(texts, show_progress_bar=progress), dtype="float32")


def embedding_text(chunk: dict) -> str:
    return f"{chunk['name']}\n{chunk['file']}\n{chunk['docstring']}\n{chunk['code']}"


def build_index(codebase_path: str, *, progress: bool = False, source_label: str | None = None,
                commit_sha: str | None = None) -> int:
    codebase_path = str(Path(codebase_path).resolve())
    if not Path(codebase_path).is_dir():
        raise ValueError("Choose an existing directory to index.")
    chunks = parse_codebase(codebase_path)
    if source_label:
        for chunk in chunks:
            relative = Path(chunk["file"]).relative_to(codebase_path).as_posix()
            chunk["file"] = f"{source_label}/{relative}"
    init_db()
    source = f"https://github.com/{source_label}" if source_label else str(Path(codebase_path).resolve())
    _, data, previous, build = read_snapshot(None, with_build=True)
    cached = {}
    old_index = None
    if data and build.get("source") == source and build.get("embedding_version") == EMBEDDING_VERSION:
        try:
            old_index = faiss.deserialize_index(np.frombuffer(data, dtype="uint8"))
            if old_index.ntotal == len(previous):
                cached = {embedding_text(chunk): position for position, chunk in enumerate(previous)}
        except RuntimeError:
            pass  # A full rebuild can replace a damaged vector index.
    if not chunks and old_index is None:
        raise ValueError("No supported source files or documents found in that repository.")
    texts = [embedding_text(chunk) for chunk in chunks]
    missing = list(dict.fromkeys(text for text in texts if text not in cached))
    fresh = dict(zip(missing, encode(missing, progress=progress))) if missing else {}
    if texts:
        embeddings = np.asarray([old_index.reconstruct(cached[text]) if text in cached else fresh[text]
                                 for text in texts], dtype="float32")
        index = faiss.IndexFlatL2(embeddings.shape[1])
        index.add(embeddings)
    else:
        index = faiss.IndexFlatL2(old_index.d)
    save_snapshot(chunks, uuid4().hex, faiss.serialize_index(index).tobytes(), source,
                  (commit_sha, EMBEDDING_VERSION, sum(text in cached for text in texts), len(missing)))
    return len(chunks)

def load_index(known_revision=None):
    snapshot = read_snapshot(known_revision, with_build=True)
    if snapshot is None:
        return None
    revision, data, metadata, build = snapshot
    if build.get("commit_sha") and build["source"].startswith("https://github.com/"):
        from urllib.parse import quote

        prefix = build["source"].removeprefix("https://github.com/") + "/"
        for chunk in metadata:
            if chunk["file"].startswith(prefix):
                relative = quote(chunk["file"][len(prefix):])
                chunk["source_url"] = f"{build['source']}/blob/{build['commit_sha']}/{relative}"
    elif build.get("source"):
        for chunk in metadata:
            if Path(chunk["file"]).is_absolute():
                chunk["editor_path"] = chunk["file"]
    index = None
    if data is not None:
        index = faiss.deserialize_index(np.frombuffer(data, dtype="uint8"))
    elif metadata and INDEX_PATH.is_file():
        index = faiss.read_index(str(INDEX_PATH))
    if index is not None and index.ntotal != len(metadata):
        raise ValueError("The vector index and source metadata differ. Rebuild the index.")
    return revision, index, metadata


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else "."
    try:
        print(f"Indexed {index_repository(path, build_index, progress=True)} chunks.")
    except ValueError as error:
        sys.exit(str(error))
