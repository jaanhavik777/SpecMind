import ast
import os

def extract_chunks(filepath: str) -> list[dict]:
    chunks = []
    
    with open(filepath, "r", encoding="utf-8") as f:
        source = f.read()
    
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    lines = source.splitlines()

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = node.lineno - 1
            end = node.end_lineno
            code = "\n".join(lines[start:end])
            docstring = ast.get_docstring(node) or ""

            chunks.append({
                "name": node.name,
                "type": "function" if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else "class",
                "file": filepath,
                "start_line": node.lineno,
                "end_line": node.end_lineno,
                "code": code,
                "docstring": docstring
            })

    return chunks


def parse_codebase(root_dir: str) -> list[dict]:
    all_chunks = []
    IGNORE = {'.git', '__pycache__', 'venv', 'node_modules', '.env'}

    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = [d for d in dirnames if d not in IGNORE]

        for filename in filenames:
            if filename.endswith(".py"):
                filepath = os.path.join(dirpath, filename)
                chunks = extract_chunks(filepath)
                all_chunks.extend(chunks)

    return all_chunks


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else "."

    if os.path.isfile(path):
        chunks = extract_chunks(path)
    else:
        chunks = parse_codebase(path)

    print(f"\nFound {len(chunks)} chunks\n")
    for c in chunks:
        print(f"  [{c['type']}] {c['name']}")
        print(f"    File: {c['file']}")
        print(f"    Lines: {c['start_line']}–{c['end_line']}")
        print(f"    Docstring: {c['docstring'][:60] if c['docstring'] else 'none'}")
        print()