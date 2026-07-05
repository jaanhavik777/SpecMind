import faiss
import numpy as np
from sentence_transformers import SentenceTransformer
from parser import parse_codebase
from database import init_db, clear_chunks, insert_chunks, get_all_chunks

EMBEDDING_MODEL = 'all-MiniLM-L6-v2'
INDEX_PATH = "specmind.index"

def build_index(codebase_path: str):
    print(f"\nParsing codebase at: {codebase_path}")
    chunks = parse_codebase(codebase_path)

    if not chunks:
        print("No chunks found. Make sure the path contains .py files.")
        return

    print(f"Found {len(chunks)} chunks. Generating embeddings...")

    # Save to SQLite
    init_db()
    clear_chunks()
    insert_chunks(chunks)
    print(f"Saved {len(chunks)} chunks to database.")

    model = SentenceTransformer(EMBEDDING_MODEL)

    texts = [
        f"{c['name']}\n{c['docstring']}\n{c['code']}"
        for c in chunks
    ]

    embeddings = model.encode(texts, show_progress_bar=True)
    embeddings = np.array(embeddings).astype('float32')

    dimension = embeddings.shape[1]
    index = faiss.IndexFlatL2(dimension)
    index.add(embeddings)

    faiss.write_index(index, INDEX_PATH)

    print(f"\nDone.")
    print(f"  Chunks indexed : {index.ntotal}")
    print(f"  Index saved    : {INDEX_PATH}")


def load_index():
    index = faiss.read_index(INDEX_PATH)
    metadata = get_all_chunks()  # now reads from SQLite instead of JSON
    return index, metadata


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else "."
    build_index(path)