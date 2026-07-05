import faiss
import numpy as np
from sentence_transformers import SentenceTransformer
from indexer import load_index

EMBEDDING_MODEL = 'all-MiniLM-L6-v2'

class Retriever:
    def __init__(self):
        print("Loading index...")
        self.index, self.metadata = load_index()
        self._model = None
        print(f"Ready. {self.index.ntotal} chunks loaded.")

    def _get_model(self):
        """Load model only when needed."""
        if self._model is None:
            self._model = SentenceTransformer(EMBEDDING_MODEL)
        return self._model

    def unload_model(self):
        """Explicitly free embedding model from RAM."""
        self._model = None
        import gc
        gc.collect()

    def reload_model(self):
        """Reload embedding model into RAM."""
        self._model = SentenceTransformer(EMBEDDING_MODEL)

    def retrieve(self, query: str, top_k: int = 3) -> list[dict]:
        model = self._get_model()

        query_embedding = model.encode([query])
        query_embedding = np.array(query_embedding).astype('float32')

        distances, indices = self.index.search(query_embedding, k=top_k)

        results = []
        for i, idx in enumerate(indices[0]):
            if idx == -1:
                continue
            chunk = self.metadata[idx].copy()
            chunk["score"] = float(distances[0][i])
            results.append(chunk)

        return results


if __name__ == "__main__":
    r = Retriever()

    test_queries = [
        "how does parsing work?",
        "how are files walked and filtered?",
    ]

    for query in test_queries:
        print(f"\nQuery: '{query}'")
        results = r.retrieve(query, top_k=2)
        for res in results:
            print(f"  → [{res['type']}] {res['name']} | {res['file']}:{res['start_line']} | score: {res['score']:.4f}")