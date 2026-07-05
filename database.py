import sqlite3
import json

DB_PATH = "specmind.db"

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
    conn.commit()
    conn.close()


def clear_chunks():
    conn = get_connection()
    conn.execute("DELETE FROM chunks")
    conn.commit()
    conn.close()


def insert_chunks(chunks: list[dict]):
    conn = get_connection()
    conn.executemany("""
        INSERT INTO chunks (name, type, file, start_line, end_line, code, docstring)
        VALUES (:name, :type, :file, :start_line, :end_line, :code, :docstring)
    """, chunks)
    conn.commit()
    conn.close()


def get_all_chunks() -> list[dict]:
    conn = get_connection()
    rows = conn.execute("SELECT * FROM chunks ORDER BY id").fetchall()
    conn.close()
    return [dict(row) for row in rows]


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


def search_chunks_by_name(name: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM chunks WHERE name LIKE ? ORDER BY file",
        (f"%{name}%",)
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_stats() -> dict:
    conn = get_connection()
    total = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    functions = conn.execute("SELECT COUNT(*) FROM chunks WHERE type = 'function'").fetchone()[0]
    classes = conn.execute("SELECT COUNT(*) FROM chunks WHERE type = 'class'").fetchone()[0]
    files = conn.execute("SELECT COUNT(DISTINCT file) FROM chunks").fetchone()[0]
    conn.close()
    return {
        "total_chunks": total,
        "functions": functions,
        "classes": classes,
        "unique_files": files
    }


if __name__ == "__main__":
    init_db()
    print("Database initialized at", DB_PATH)