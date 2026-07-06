import os
import requests

# Configurable so this works both when running locally (Ollama on localhost)
# and inside Docker Compose, where Ollama runs in its own container and must
# be reached by service name (e.g. http://ollama:11434/api/generate).
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/generate")
MODEL = os.environ.get("OLLAMA_MODEL", "tinyllama")

def build_prompt(query: str, chunks: list[dict]) -> str:
    context = ""
    for chunk in chunks:
        context += f"\n# {chunk['name']} — {chunk['file']} (line {chunk['start_line']})\n"
        context += chunk['code'][:300] + "\n"

    return f"""You are a code assistant. Use the code below to answer the question.

{context}

Question: {query}
Answer:"""


def ask_llm(prompt: str) -> str:
    response = requests.post(
        OLLAMA_URL,
        json={
            "model": MODEL,
            "prompt": prompt,
            "stream": False
        },
        timeout=300
    )
    if response.status_code != 200:
        print("Ollama error:", response.text)
    response.raise_for_status()
    return response.json()["response"]


def query_codebase(query: str, chunks: list[dict]) -> dict:
    prompt = build_prompt(query, chunks)
    answer = ask_llm(prompt)

    references = [
        {
            "function": c["name"],
            "file": c["file"],
            "line": c["start_line"]
        }
        for c in chunks
    ]

    return {
        "answer": answer,
        "references": references
    }


if __name__ == "__main__":
    from retriever import Retriever

    r = Retriever()
    query = "how does parsing work?"
    chunks = r.retrieve(query, top_k=2)

    # Free up RAM before calling LLM
    import gc
    del r
    gc.collect()

    print(f"Query: {query}")
    print("Asking LLM... (may take 10–30 seconds)\n")

    result = query_codebase(query, chunks)

    print("Answer:")
    print(result["answer"])
    print("\nReferences:")
    for ref in result["references"]:
        print(f"  → {ref['function']} | {ref['file']} line {ref['line']}")