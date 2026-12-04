"""
db.py  -  SQLite database layer: users + audit logs.
The database file is created automatically at data/app.db on first run.
"""
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "app.db")
os.makedirs(DATA_DIR, exist_ok=True)

# Default administrator (created once, only if no admin exists). CHANGE THE PASSWORD after first login!
DEFAULT_ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@docsense.local")
DEFAULT_ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "Admin@123")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with connect() as c:
        c.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                name          TEXT NOT NULL,
                email         TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role          TEXT NOT NULL DEFAULT 'user',      -- 'user' | 'admin'
                status        TEXT NOT NULL DEFAULT 'active',    -- 'active' | 'blocked'
                created_at    TEXT NOT NULL,
                last_login    TEXT,
                login_count   INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS audit_logs (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER,
                user_email TEXT,
                action     TEXT NOT NULL,
                details    TEXT,
                ip_address TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS documents (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                filename    TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                pages       INTEGER NOT NULL DEFAULT 0,
                words       INTEGER NOT NULL DEFAULT 0,
                uploaded_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS history (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                question   TEXT NOT NULL,
                qtype      TEXT NOT NULL DEFAULT 'general',
                answer     TEXT NOT NULL,
                evidence   TEXT,                 -- JSON: [{doc_id, doc_name, page, hl}]
                scope      TEXT,                 -- names of the PDFs that were searched
                confidence REAL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_hist_user ON history(user_id, id);
            CREATE INDEX IF NOT EXISTS idx_docs_user ON documents(user_id);
            CREATE INDEX IF NOT EXISTS idx_logs_created ON audit_logs(created_at);
            CREATE INDEX IF NOT EXISTS idx_logs_action  ON audit_logs(action);
        """)
        has_admin = c.execute("SELECT 1 FROM users WHERE role='admin' LIMIT 1").fetchone()
    if not has_admin:
        create_user("Administrator", DEFAULT_ADMIN_EMAIL, DEFAULT_ADMIN_PASSWORD, role="admin")
        print(f"[setup] Default admin created -> {DEFAULT_ADMIN_EMAIL} / {DEFAULT_ADMIN_PASSWORD}")


# ----------------------------- users -----------------------------
def create_user(name, email, password, role="user"):
    with connect() as c:
        cur = c.execute(
            "INSERT INTO users (name, email, password_hash, role, created_at) VALUES (?,?,?,?,?)",
            (name, email.lower(), generate_password_hash(password), role, now()))
        return cur.lastrowid


def get_user(user_id):
    with connect() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return dict(row) if row else None


def get_user_by_email(email):
    with connect() as c:
        row = c.execute("SELECT * FROM users WHERE email=?", (email.lower(),)).fetchone()
    return dict(row) if row else None


def verify_password(user, password) -> bool:
    return check_password_hash(user["password_hash"], password)


def record_login(user_id):
    with connect() as c:
        c.execute("UPDATE users SET last_login=?, login_count=login_count+1 WHERE id=?", (now(), user_id))


def set_password(user_id, new_password):
    with connect() as c:
        c.execute("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(new_password), user_id))


def pending_resets():
    """Emails that asked for a password reset in the last 7 days and have not been reset yet."""
    since = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    with connect() as c:
        rows = c.execute(
            "SELECT DISTINCT r.user_email FROM audit_logs r "
            "WHERE r.action='PASSWORD_RESET_REQUEST' AND r.user_email IS NOT NULL AND r.created_at >= ? "
            "AND NOT EXISTS (SELECT 1 FROM audit_logs a WHERE a.action='ADMIN_RESET_PASSWORD' "
            "AND a.id > r.id AND a.details LIKE '%' || r.user_email || '%')", (since,)).fetchall()
    return {r[0] for r in rows}


def set_status(user_id, status):
    with connect() as c:
        c.execute("UPDATE users SET status=? WHERE id=?", (status, user_id))


def delete_user(user_id):
    with connect() as c:
        c.execute("DELETE FROM users WHERE id=?", (user_id,))


def list_users(search=""):
    sql, args = "SELECT * FROM users", []
    if search:
        sql += " WHERE name LIKE ? OR email LIKE ?"
        args += [f"%{search}%"] * 2
    sql += " ORDER BY created_at DESC"
    with connect() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


# ----------------------------- documents (PDF library) -----------------------------
def add_document(user_id, filename, stored_name, pages, words):
    with connect() as c:
        cur = c.execute(
            "INSERT INTO documents (user_id, filename, stored_name, pages, words, uploaded_at) VALUES (?,?,?,?,?,?)",
            (user_id, filename, stored_name, pages, words, now()))
        return cur.lastrowid


def list_documents(user_id):
    with connect() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM documents WHERE user_id=? ORDER BY id", (user_id,)).fetchall()]


def get_document(doc_id, user_id):
    with connect() as c:
        row = c.execute("SELECT * FROM documents WHERE id=? AND user_id=?", (doc_id, user_id)).fetchone()
    return dict(row) if row else None


def get_documents(user_id, ids):
    ids = [int(i) for i in ids]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    with connect() as c:
        return [dict(r) for r in c.execute(
            f"SELECT * FROM documents WHERE user_id=? AND id IN ({marks}) ORDER BY id", [user_id] + ids).fetchall()]


def delete_document(doc_id, user_id):
    with connect() as c:
        c.execute("DELETE FROM documents WHERE id=? AND user_id=?", (doc_id, user_id))


# ----------------------------- answer history -----------------------------
def add_history(user_id, question, qtype, answer, evidence_json, scope, confidence):
    with connect() as c:
        c.execute(
            "INSERT INTO history (user_id, question, qtype, answer, evidence, scope, confidence, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (user_id, question[:500], qtype, answer[:4000], evidence_json, scope[:300], confidence, now()))


def list_history(user_id, search="", page=1, per_page=10):
    where, args = ["user_id = ?"], [user_id]
    if search:
        where.append("(question LIKE ? OR answer LIKE ?)"); args += [f"%{search}%"] * 2
    clause = " WHERE " + " AND ".join(where)
    with connect() as c:
        total = c.execute(f"SELECT COUNT(*) FROM history{clause}", args).fetchone()[0]
        rows = c.execute(f"SELECT * FROM history{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
                         args + [per_page, (page - 1) * per_page]).fetchall()
    return [dict(r) for r in rows], total


def recent_questions(user_id, limit=8):
    with connect() as c:
        rows = c.execute("SELECT question FROM history WHERE user_id=? GROUP BY question "
                         "ORDER BY MAX(id) DESC LIMIT ?", (user_id, limit)).fetchall()
    return [r[0] for r in rows]


def delete_history(user_id, history_id):
    with connect() as c:
        return c.execute("DELETE FROM history WHERE id=? AND user_id=?", (history_id, user_id)).rowcount


def clear_history(user_id):
    with connect() as c:
        return c.execute("DELETE FROM history WHERE user_id=?", (user_id,)).rowcount


def delete_user_content(user_id):
    """Remove all documents + history rows of a user (the caller deletes the files)."""
    with connect() as c:
        c.execute("DELETE FROM history WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM documents WHERE user_id=?", (user_id,))


# ----------------------------- audit logs -----------------------------
def log_action(action, user_id=None, email=None, details="", ip=""):
    with connect() as c:
        c.execute(
            "INSERT INTO audit_logs (user_id, user_email, action, details, ip_address, created_at) "
            "VALUES (?,?,?,?,?,?)", (user_id, email, action, details[:500], ip, now()))


def list_logs(action="", search="", page=1, per_page=20):
    where, args = [], []
    if action:
        where.append("action = ?"); args.append(action)
    if search:
        where.append("(user_email LIKE ? OR details LIKE ?)"); args += [f"%{search}%"] * 2
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    with connect() as c:
        total = c.execute(f"SELECT COUNT(*) FROM audit_logs{clause}", args).fetchone()[0]
        rows = c.execute(
            f"SELECT * FROM audit_logs{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
            args + [per_page, (page - 1) * per_page]).fetchall()
    return [dict(r) for r in rows], total


def log_actions():
    with connect() as c:
        return [r[0] for r in c.execute("SELECT DISTINCT action FROM audit_logs ORDER BY action")]


def recent_failures(email, minutes=10) -> int:
    since = (datetime.now() - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
    with connect() as c:
        return c.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE action='LOGIN_FAILED' AND user_email=? AND created_at>=?",
            (email.lower(), since)).fetchone()[0]


def stats() -> dict:
    today = datetime.now().strftime("%Y-%m-%d")
    with connect() as c:
        one = lambda sql, *a: c.execute(sql, a).fetchone()[0]
        return {
            "total_users": one("SELECT COUNT(*) FROM users"),
            "active_users": one("SELECT COUNT(*) FROM users WHERE status='active'"),
            "blocked_users": one("SELECT COUNT(*) FROM users WHERE status='blocked'"),
            "logins_today": one("SELECT COUNT(*) FROM audit_logs WHERE action='LOGIN_SUCCESS' AND created_at LIKE ?", today + "%"),
            "uploads": one("SELECT COUNT(*) FROM audit_logs WHERE action='UPLOAD_PDF'"),
            "questions": one("SELECT COUNT(*) FROM audit_logs WHERE action='ASK_QUESTION'"),
        }
