import sqlite3
import os
from contextlib import closing

DB_PATH = os.environ.get("SPECMIND_DB", "specmind.db")

def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # lets us access columns by name
    return conn


def init_db():
    conn = get_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS chunks (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL,
            type        TEXT NOT NULL,
            file        TEXT NOT NULL,
            start_line  INTEGER NOT NULL,
            end_line    INTEGER NOT NULL,
            code        TEXT NOT NULL,
            docstring   TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS vector_index (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            revision TEXT NOT NULL,
            data BLOB NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS index_source (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            revision TEXT NOT NULL,
            source TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS index_build (
            revision TEXT PRIMARY KEY, commit_sha TEXT, embedding_version TEXT NOT NULL,
            reused INTEGER NOT NULL, embedded INTEGER NOT NULL
        )
    """)
    conn.commit()
    conn.close()


def save_snapshot(chunks: list[dict], revision: str, index: bytes, source: str, build: tuple | None = None):
    with closing(get_connection()) as conn, conn:
        conn.execute("DELETE FROM chunks")
        conn.executemany("""
            INSERT INTO chunks (name, type, file, start_line, end_line, code, docstring)
            VALUES (:name, :type, :file, :start_line, :end_line, :code, :docstring)
        """, chunks)
        conn.execute("INSERT OR REPLACE INTO vector_index VALUES (1, ?, ?)", (revision, index))
        conn.execute("INSERT OR REPLACE INTO index_source VALUES (1, ?, ?)", (revision, source))
        conn.execute("DELETE FROM index_build")
        if build:
            conn.execute("INSERT INTO index_build VALUES (?, ?, ?, ?, ?)", (revision, *build))


def active_snapshot() -> dict | None:
    with closing(get_connection()) as conn:
        row = conn.execute("""
            SELECT COALESCE(v.revision, 'legacy') AS revision, s.source, c.file AS sample_file,
                   b.commit_sha, b.reused, b.embedded
            FROM (SELECT 1) AS seed
            LEFT JOIN (SELECT file FROM chunks ORDER BY id LIMIT 1) AS c ON 1 = 1
            LEFT JOIN vector_index AS v ON v.id = 1
            LEFT JOIN index_source AS s ON s.id = 1 AND s.revision = v.revision
            LEFT JOIN index_build AS b ON b.revision = v.revision
            WHERE c.file IS NOT NULL OR v.id IS NOT NULL
        """).fetchone()
        return dict(row) if row else None


def read_snapshot(known_revision: str | None, *, with_build=False):
    with closing(get_connection()) as conn:
        conn.execute("BEGIN")
        row = conn.execute("SELECT revision FROM vector_index WHERE id = 1").fetchone()
        revision = row["revision"] if row else "legacy"
        if revision == known_revision:
            return None
        index = conn.execute("SELECT data FROM vector_index WHERE id = 1").fetchone()
        rows = conn.execute("SELECT * FROM chunks ORDER BY id").fetchall()
        snapshot = revision, index["data"] if index else None, [dict(row) for row in rows]
        if with_build:
            build = conn.execute("""
                SELECT s.source, b.embedding_version, b.commit_sha FROM index_source s
                JOIN index_build b ON b.revision = s.revision WHERE s.revision = ?
            """, (revision,)).fetchone()
            return (*snapshot, dict(build) if build else {})
        return snapshot


def get_chunks_by_file(filepath: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM chunks WHERE file = ? ORDER BY start_line",
        (filepath,)
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_chunks_by_type(chunk_type: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM chunks WHERE type = ? ORDER BY file, start_line",
        (chunk_type,)
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def search_chunks_by_name(name: str, limit: int | None = None) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM chunks
           WHERE instr(lower(name), lower(:name)) > 0
              OR instr(lower(code), lower(:name)) > 0
           ORDER BY lower(name) != lower(:name), instr(lower(name), lower(:name)) = 0,
                    file, start_line, id LIMIT :limit""",
        {"name": name, "limit": -1 if limit is None else limit},
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_stats() -> dict:
    conn = get_connection()
    total, functions, classes, files, text_chunks = conn.execute("""
        SELECT COUNT(*), COUNT(CASE WHEN type = 'function' THEN 1 END),
               COUNT(CASE WHEN type = 'class' THEN 1 END), COUNT(DISTINCT file),
               COUNT(CASE WHEN type = 'text' THEN 1 END)
        FROM chunks
    """).fetchone()
    conn.close()
    return {
        "total_chunks": total,
        "functions": functions,
        "classes": classes,
        "unique_files": files,
        "text_chunks": text_chunks,
    }


def repository_map(page: int = 1, search: str = "") -> dict:
    from collections import Counter

    with closing(get_connection()) as conn:
        rows = conn.execute("""
            SELECT file, COUNT(*) AS chunks,
                   COUNT(CASE WHEN type IN ('function', 'class') THEN 1 END) AS symbols
            FROM chunks GROUP BY file ORDER BY file
        """).fetchall()
        source = conn.execute("SELECT source FROM index_source WHERE id = 1").fetchone()
    root = source["source"].replace("\\", "/") if source else ""
    root = root.removeprefix("https://github.com/").rstrip("/") + "/"
    directories = Counter()
    files = []
    for row in rows:
        file = row["file"].replace("\\", "/").removeprefix(root)
        directory = file.rpartition("/")[0] or "."
        directories[directory] += 1
        files.append({**dict(row), "label": file})
    files = [row for row in files if search.casefold() in row["label"].casefold()]
    files.sort(key=lambda row: (-row["symbols"], -row["chunks"], row["label"]))
    offset = (page - 1) * 30
    return {"file_count": len(rows), "directories": [{"path": path, "files": count}
                                                    for path, count in directories.most_common(30)],
            "files": files[offset:offset + 30], "matched_files": len(files), "page": page}


if __name__ == "__main__":
    init_db()
    print("Database initialized at", DB_PATH)
