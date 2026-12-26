import ast
import os
import stat
import subprocess
import tokenize
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from repository import git_environment

IGNORED_DIRECTORIES = {
    ".git", ".hg", ".svn", ".venv", "__pycache__", "venv", "node_modules",
    ".env", ".tox", ".next", ".nuxt", ".gradle", ".aws", ".ssh", "build", "dist", "target", "coverage",
}
SOURCE_SUFFIXES = {
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts",
    ".html", ".htm", ".css", ".scss", ".sass", ".less", ".vue", ".svelte", ".astro",
    ".java", ".kt", ".kts", ".scala", ".groovy", ".gradle", ".go", ".rs", ".c", ".h",
    ".cc", ".cpp", ".cxx", ".hh", ".hpp", ".cs", ".fs", ".swift", ".m", ".mm", ".dart",
    ".rb", ".php", ".lua", ".r", ".jl", ".ex", ".exs", ".erl", ".hrl", ".hs", ".clj",
    ".sh", ".bash", ".zsh", ".fish", ".ps1", ".bat", ".cmd", ".sql", ".graphql", ".gql",
    ".proto", ".tf", ".hcl", ".json", ".jsonc", ".yaml", ".yml", ".toml", ".xml",
    ".ini", ".properties", ".md", ".mdx", ".rst", ".txt",
}
SOURCE_NAMES = {"dockerfile", "containerfile", "makefile", "cmakelists.txt", "gemfile", "rakefile"}
IGNORED_FILES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "composer.lock",
                 "credentials.json", "secrets.toml", "secrets.json", "secrets.yaml", "secrets.yml"}
MAX_FILE_BYTES = 512 * 1024
MAX_SCAN_ENTRIES = 50_000
MAX_CHUNKS = 10_000
MAX_INDEX_CHARS = 25_000_000
MAX_REGION_LINES = 36
MAX_REGION_CHARS = 1000
OVERLAP_LINES = 4
JS_SUFFIXES = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
JS_FUNCTIONS = {"function_declaration", "generator_function_declaration", "method_definition"}
JS_CLASSES = {"class_declaration", "abstract_class_declaration"}


@lru_cache(maxsize=3)
def javascript_language(dialect: str):
    from tree_sitter import Language
    if dialect == "javascript":
        from tree_sitter_javascript import language
    elif dialect == "tsx":
        from tree_sitter_typescript import language_tsx as language
    else:
        from tree_sitter_typescript import language_typescript as language
    return Language(language())


def javascript_chunks(filepath: str, source: str, suffix: str) -> list[dict]:
    from tree_sitter import Parser

    dialect = "tsx" if suffix == ".tsx" else "typescript" if suffix in {".ts", ".mts", ".cts"} else "javascript"
    raw = source.encode("utf-8")
    tree = Parser(javascript_language(dialect)).parse(raw)
    chunks = []
    pending = [tree.root_node]
    while pending:
        node = pending.pop()
        pending.extend(reversed(node.named_children))
        symbol_type = None
        if node.type in JS_FUNCTIONS:
            symbol_type = "function"
        elif node.type in JS_CLASSES:
            symbol_type = "class"
        elif node.type == "variable_declarator":
            value = node.child_by_field_name("value")
            if value and value.type in {"arrow_function", "function_expression", "generator_function"}:
                symbol_type = "function"
        if symbol_type is None:
            continue
        name = node.child_by_field_name("name")
        if name is None or name.is_missing or name.type in {"object_pattern", "array_pattern"}:
            continue
        code = raw[node.start_byte:node.end_byte].decode("utf-8")
        for region in text_chunks(filepath, code):
            chunks.append({
                **region,
                "name": raw[name.start_byte:name.end_byte].decode("utf-8"),
                "type": symbol_type,
                "start_line": region["start_line"] + node.start_point.row,
                "end_line": region["end_line"] + node.start_point.row,
            })
    return chunks + uncovered_chunks(filepath, source, chunks)


def is_link(filepath: str) -> bool:
    try:
        info = os.lstat(filepath)
    except OSError:
        return True
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )

def python_chunks(filepath: str, source: str) -> list[dict]:
    chunks = []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    lines = source.splitlines()

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = min((item.lineno for item in node.decorator_list), default=node.lineno)
            end = node.end_lineno
            code = "\n".join(lines[start - 1:end])
            docstring = ast.get_docstring(node) or ""

            chunks.append({
                "name": node.name,
                "type": "function" if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else "class",
                "file": filepath,
                "start_line": start,
                "end_line": node.end_lineno,
                "code": code,
                "docstring": docstring
            })

    return chunks + uncovered_chunks(filepath, source, chunks)


def text_chunks(filepath: str, source: str) -> list[dict]:
    lines = source.splitlines()
    chunks = []
    start = 0
    while start < len(lines):
        end = start + 1
        size = len(lines[start])
        while end < min(len(lines), start + MAX_REGION_LINES):
            next_size = size + 1 + len(lines[end])
            if next_size > MAX_REGION_CHARS:
                break
            size = next_size
            end += 1
        code = "\n".join(lines[start:end])
        # Keep long individual lines searchable without making the chunk unbounded.
        for offset in range(0, len(code), MAX_REGION_CHARS):
            region = code[offset:offset + MAX_REGION_CHARS]
            if region.strip():
                chunks.append({
                    "name": Path(filepath).name,
                    "type": "text",
                    "file": filepath,
                    "start_line": start + 1,
                    "end_line": end,
                    "code": region,
                    "docstring": "",
                })
        if end == len(lines):
            break
        start = end - OVERLAP_LINES if end - start > 2 * OVERLAP_LINES else end
    return chunks


def uncovered_chunks(filepath: str, source: str, symbols: list[dict]) -> list[dict]:
    """Index imports, setup, and other source outside named declarations."""
    lines = source.splitlines()
    regions = sorted((chunk["start_line"] - 1, chunk["end_line"]) for chunk in symbols)
    start = 0
    chunks = []
    for end, next_start in [*regions, (len(lines), len(lines))]:
        while start < end and not lines[start].strip():
            start += 1
        while end > start and not lines[end - 1].strip():
            end -= 1
        if end > start:
            for region in text_chunks(filepath, "\n".join(lines[start:end])):
                region["start_line"] += start
                region["end_line"] += start
                chunks.append(region)
        start = max(start, next_start)
    return chunks


def supported_source(file: Path) -> bool:
    name = file.name.casefold()
    suffix = file.suffix.casefold()
    return (name not in IGNORED_FILES and not name.startswith(".env") and ".min." not in name
            and (name in SOURCE_NAMES or suffix in SOURCE_SUFFIXES))


def extract_chunks(filepath: str) -> list[dict]:
    file = Path(filepath)
    suffix = file.suffix.casefold()
    if not supported_source(file):
        return []
    if is_link(filepath) or not file.is_file():
        return []
    try:
        with file.open("rb") as stream:
            raw = stream.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES or b"\0" in raw:
            return []
        if suffix in {".py", ".pyi"}:
            encoding, _ = tokenize.detect_encoding(BytesIO(raw).readline)
            source = raw.decode(encoding)
            return python_chunks(filepath, source) or text_chunks(filepath, source)
        source = raw.decode("utf-8-sig")
        if suffix in JS_SUFFIXES:
            return javascript_chunks(filepath, source, suffix) or text_chunks(filepath, source)
        return text_chunks(filepath, source)
    except (OSError, SyntaxError, UnicodeError, LookupError):
        return []


def git_file_scope(root: Path):
    """Return paths Git would consider, or no filter for ordinary folders."""
    checkout = next((folder for folder in (root, *root.parents) if (folder / ".git").exists()), None)
    if checkout is None:
        return None
    try:
        output = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-c", f"safe.directory={checkout.as_posix()}",
             "-C", str(root), "ls-files", "-z",
             "--cached", "--others", "--exclude-standard", "--", "."],
            env=git_environment(), capture_output=True, check=True, timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Could not apply Git ignore rules. Check Git and the checkout permissions.") from exc
    if output.count(b"\0") > MAX_SCAN_ENTRIES:
        raise ValueError("Repository exceeds the indexing limit of 50,000 Git paths.")
    files = {Path(os.fsdecode(item)) for item in output.split(b"\0") if item}
    directories = {parent for file in files for parent in file.parents}
    return files, directories


def parse_codebase(root_dir: str) -> list[dict]:
    all_chunks = []
    entries = 0
    characters = 0
    root = Path(root_dir).resolve()
    scope = git_file_scope(root)
    for dirpath, dirnames, filenames in os.walk(root_dir):
        entries += len(dirnames) + len(filenames)
        if entries > MAX_SCAN_ENTRIES:
            raise ValueError("Repository exceeds the indexing limit of 50,000 filesystem entries.")
        relative_dir = Path(dirpath).resolve().relative_to(root)
        dirnames[:] = sorted(
            name for name in dirnames
            if name.casefold() not in IGNORED_DIRECTORIES and not is_link(os.path.join(dirpath, name))
            and (scope is None or relative_dir / name in scope[1])
        )

        for filename in sorted(filenames):
            if scope is not None and relative_dir / filename not in scope[0]:
                continue
            chunks = extract_chunks(os.path.join(dirpath, filename))
            characters += sum(len(chunk["code"]) for chunk in chunks)
            if characters > MAX_INDEX_CHARS:
                raise ValueError("Repository exceeds the indexing limit of 25 million source characters.")
            all_chunks.extend(chunks)
            if len(all_chunks) > MAX_CHUNKS:
                raise ValueError("Repository exceeds the indexing limit of 10,000 chunks.")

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
