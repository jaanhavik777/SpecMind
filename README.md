# SpecMind - updates in progress
### Self-Hosted, Privacy-First Code Intelligence using Retrieval-Augmented Generation (RAG)

SpecMind is a privacy-first code intelligence platform that enables developers to query and understand large codebases using natural language. Unlike cloud-based AI coding assistants, SpecMind performs parsing, indexing, retrieval, and inference entirely on local infrastructure, ensuring proprietary code never leaves the system.

It combines Abstract Syntax Tree (AST) parsing, semantic vector search, Retrieval-Augmented Generation (RAG), and a locally hosted Large Language Model to deliver explainable answers backed by real code references.

---

## Features

- Privacy-first architecture (fully local)
- Natural language code querying
- AST-based structural code analysis
- Semantic search using Sentence Transformers + FAISS
- SQLite metadata storage
- Local LLM inference through Ollama
- Explainable responses with file and line references
- REST API built with FastAPI
- Supports indexing entire Python repositories

---

## System Architecture

```
                Python Codebase
                       │
                AST Code Parser
                       │
             Function/Class Chunks
                       │
        SentenceTransformer Embeddings
                       │
                  FAISS Index
                       │
            Semantic Retrieval Engine
                       │
                Retrieved Chunks
                       │
              Local LLM (Ollama)
                       │
        Natural Language Explanation
               + Source References
```

---

## Tech Stack

| Category | Technology |
|----------|------------|
| Backend | FastAPI |
| Language | Python |
| Code Parsing | Python AST |
| Embeddings | Sentence Transformers (`all-MiniLM-L6-v2`) |
| Vector Database | FAISS |
| Metadata Storage | SQLite |
| LLM Runtime | Ollama |
| Local Model | TinyLlama (configurable) |

---

## Project Structure

```
SpecMind/
│
├── main.py              # FastAPI server
├── parser.py            # AST parser
├── indexer.py           # Code indexing pipeline
├── retriever.py         # Semantic search
├── llm.py               # Local LLM interface
├── database.py          # SQLite metadata layer
│
├── specmind.index       # FAISS index
├── specmind.db          # SQLite database
└── requirements.txt
```

---

## How It Works

### 1. Code Parsing

The parser recursively traverses a Python repository and extracts:

- Functions
- Async functions
- Classes
- Docstrings
- File locations
- Line numbers

using Python's built-in AST module.

---

### 2. Code Chunking

Each extracted function or class becomes a searchable chunk containing:

- name
- type
- source code
- docstring
- file path
- start/end line numbers

These chunks are stored inside SQLite for metadata lookup.

---

### 3. Embedding Generation

Every code chunk is converted into a semantic vector using:

```
all-MiniLM-L6-v2
```

These embeddings are indexed using FAISS for fast similarity search.

---

### 4. Retrieval

When a developer asks a question:

```
How does authentication work?
```

SpecMind

- embeds the question
- searches the FAISS index
- retrieves the most relevant code chunks

---

### 5. Local RAG Pipeline

Retrieved chunks are inserted into a prompt and sent to a local Ollama model.

The LLM answers only using the retrieved context, making responses grounded and explainable.

---

### 6. Explainable Output

Each response includes:

- Natural language explanation
- Function names
- File paths
- Line numbers

allowing developers to verify every answer.

---

## Installation

### Clone the repository

```bash
git clone https://github.com/yourusername/specmind.git

cd specmind
```

---

### Install dependencies

```bash
pip install -r requirements.txt
```

---

### Install Ollama

Download Ollama:

https://ollama.com/

Run:

```bash
ollama pull tinyllama
```

Start the server:

```bash
ollama serve
```

---

## Building the Index

Index an entire Python project:

```bash
python indexer.py path/to/project
```

This will:

- Parse the repository
- Extract code chunks
- Store metadata in SQLite
- Generate embeddings
- Build the FAISS index

---

## Running the API

```bash
uvicorn main:app --reload
```

Default endpoint:

```
http://127.0.0.1:8000
```

Interactive API documentation:

```
http://127.0.0.1:8000/docs
```

---

## Example Query

Request

```http
POST /query
```

```json
{
    "question": "How does parsing work?",
    "top_k": 3
}
```

Example Response

```json
{
  "answer": "...",
  "references": [
    {
      "function": "parse_codebase",
      "file": "parser.py",
      "line": 31
    }
  ]
}
```

---

## Available API Endpoints

| Endpoint | Description |
|----------|-------------|
| POST `/query` | Ask questions about the indexed codebase |
| POST `/index` | Build a new index |
| GET `/index/status` | View indexing progress |
| GET `/health` | Service health check |
| GET `/stats` | Codebase statistics |
| GET `/chunks/file` | View chunks from a specific file |
| GET `/chunks/type` | List functions or classes |
| GET `/chunks/search` | Search chunks by name |

---

## Example Questions

- How does authentication work?
- Where is this function used?
- Explain the indexing pipeline.
- Which file handles API requests?
- How are embeddings generated?
- What classes exist in this project?
- Explain the parser implementation.
- Where is semantic retrieval implemented?

---

## Future Improvements

- Multi-language support
- Incremental indexing
- Repository change detection
- Hybrid keyword + semantic search
- Web-based user interface
- Docker deployment
- Role-based access control
- Support for larger local LLMs
- Code dependency visualization

---

## Why SpecMind?

Most AI coding assistants require uploading source code to cloud services.

SpecMind keeps everything local while still providing intelligent, explainable code understanding through Retrieval-Augmented Generation (RAG).

This makes it particularly useful for organizations working with proprietary codebases, security-sensitive environments, and teams requiring complete control over their development infrastructure.

---

## License

MIT License