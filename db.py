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
                scope      TEXT,                 -- names of the documents that were searched
                confidence REAL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS quizzes (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                scope       TEXT,                          -- names of the documents
                total       INTEGER NOT NULL,
                score       INTEGER NOT NULL DEFAULT 0,
                status      TEXT NOT NULL DEFAULT 'active',   -- 'active' | 'done'
                timed       INTEGER NOT NULL DEFAULT 0,
                questions   TEXT NOT NULL,                 -- JSON, includes the correct answers (never sent to the browser)
                answers     TEXT NOT NULL DEFAULT '{}',    -- JSON {question_id: chosen_index}
                created_at  TEXT NOT NULL,
                finished_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_quiz_user ON quizzes(user_id, id);
            CREATE INDEX IF NOT EXISTS idx_hist_user ON history(user_id, id);
            CREATE INDEX IF NOT EXISTS idx_docs_user ON documents(user_id);
            CREATE INDEX IF NOT EXISTS idx_logs_created ON audit_logs(created_at);
            CREATE INDEX IF NOT EXISTS idx_logs_action  ON audit_logs(action);
        """)
        cols = [r[1] for r in c.execute("PRAGMA table_info(history)").fetchall()]
        if "feedback" not in cols:                                  # 1 = helpful, -1 = not helpful, NULL = not rated
            c.execute("ALTER TABLE history ADD COLUMN feedback INTEGER")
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


# ----------------------------- document library -----------------------------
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
        cur = c.execute(
            "INSERT INTO history (user_id, question, qtype, answer, evidence, scope, confidence, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (user_id, question[:500], qtype, answer[:4000], evidence_json, scope[:300], confidence, now()))
        return cur.lastrowid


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
    """Remove all documents, history and quizzes of a user (the caller deletes the files)."""
    with connect() as c:
        c.execute("DELETE FROM history WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM quizzes WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM documents WHERE user_id=?", (user_id,))


# ----------------------------- feedback (thumbs up / down) -----------------------------
def set_feedback(user_id, history_id, value):
    value = value if value in (1, -1) else None
    with connect() as c:
        return c.execute("UPDATE history SET feedback=? WHERE id=? AND user_id=?", (value, history_id, user_id)).rowcount


def feedback_stats():
    with connect() as c:
        one = lambda sql, *a: c.execute(sql, a).fetchone()[0]
        total = one("SELECT COUNT(*) FROM history WHERE answer <> 'No relevant answer was found.'")
        up, down = one("SELECT COUNT(*) FROM history WHERE feedback=1"), one("SELECT COUNT(*) FROM history WHERE feedback=-1")
        by_type = [dict(r) for r in c.execute(
            "SELECT qtype, COUNT(*) AS answers, SUM(feedback=1) AS up, SUM(feedback=-1) AS down FROM history "
            "WHERE answer <> 'No relevant answer was found.' GROUP BY qtype ORDER BY answers DESC").fetchall()]
        buckets = []
        for label, lo, hi in (("Low (under 15%)", 0, 15), ("Medium (15-30%)", 15, 30), ("High (over 30%)", 30, 1000)):
            r = c.execute("SELECT COUNT(*), SUM(feedback=1), SUM(feedback=-1) FROM history "
                          "WHERE answer <> 'No relevant answer was found.' AND confidence >= ? AND confidence < ?", (lo, hi)).fetchone()
            buckets.append({"label": label, "answers": r[0], "up": r[1] or 0, "down": r[2] or 0})
        not_found = one("SELECT COUNT(*) FROM history WHERE answer = 'No relevant answer was found.'")
        recent_down = [dict(r) for r in c.execute(
            "SELECT h.id, h.question, h.qtype, h.answer, h.confidence, h.created_at, u.email FROM history h "
            "LEFT JOIN users u ON u.id = h.user_id WHERE h.feedback=-1 ORDER BY h.id DESC LIMIT 25").fetchall()]
    rated = up + down
    return {"answers": total, "rated": rated, "up": up, "down": down, "not_found": not_found,
            "helpful_pct": round(100 * up / rated, 1) if rated else None,
            "by_type": by_type, "buckets": buckets, "recent_down": recent_down}


# ----------------------------- quizzes -----------------------------
def create_quiz(user_id, scope, questions_json, total, timed):
    with connect() as c:
        cur = c.execute("INSERT INTO quizzes (user_id, scope, total, timed, questions, created_at) VALUES (?,?,?,?,?,?)",
                        (user_id, scope[:300], total, 1 if timed else 0, questions_json, now()))
        return cur.lastrowid


def get_quiz(quiz_id, user_id):
    with connect() as c:
        row = c.execute("SELECT * FROM quizzes WHERE id=? AND user_id=?", (quiz_id, user_id)).fetchone()
    return dict(row) if row else None


def save_quiz_answers(quiz_id, answers_json):
    with connect() as c:
        c.execute("UPDATE quizzes SET answers=? WHERE id=?", (answers_json, quiz_id))


def finish_quiz(quiz_id, score):
    with connect() as c:
        c.execute("UPDATE quizzes SET status='done', score=?, finished_at=? WHERE id=?", (score, now(), quiz_id))


def list_quizzes(user_id, page=1, per_page=10):
    with connect() as c:
        total = c.execute("SELECT COUNT(*) FROM quizzes WHERE user_id=? AND status='done'", (user_id,)).fetchone()[0]
        rows = c.execute("SELECT * FROM quizzes WHERE user_id=? AND status='done' ORDER BY id DESC LIMIT ? OFFSET ?",
                         (user_id, per_page, (page - 1) * per_page)).fetchall()
    return [dict(r) for r in rows], total


def delete_quiz(user_id, quiz_id):
    with connect() as c:
        return c.execute("DELETE FROM quizzes WHERE id=? AND user_id=?", (quiz_id, user_id)).rowcount


def quiz_summary(user_id):
    with connect() as c:
        r = c.execute("SELECT COUNT(*), AVG(100.0*score/total), MAX(100.0*score/total) FROM quizzes "
                      "WHERE user_id=? AND status='done' AND total>0", (user_id,)).fetchone()
    return {"taken": r[0], "avg": round(r[1]) if r[1] is not None else None, "best": round(r[2]) if r[2] is not None else None}


# ----------------------------- account -----------------------------
def set_name(user_id, name):
    with connect() as c:
        c.execute("UPDATE users SET name=? WHERE id=?", (name, user_id))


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


def all_logs(action="", search="", limit=5000):
    where, args = [], []
    if action:
        where.append("action = ?"); args.append(action)
    if search:
        where.append("(user_email LIKE ? OR details LIKE ?)"); args += [f"%{search}%"] * 2
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    with connect() as c:
        return [dict(r) for r in c.execute(f"SELECT * FROM audit_logs{clause} ORDER BY id DESC LIMIT ?", args + [limit]).fetchall()]


def activity_by_day(days=7):
    """Counts of logins / questions / uploads / quizzes for each of the last `days` days."""
    out = []
    with connect() as c:
        for k in range(days - 1, -1, -1):
            day = (datetime.now() - timedelta(days=k)).strftime("%Y-%m-%d")
            def n(action):
                return c.execute("SELECT COUNT(*) FROM audit_logs WHERE action=? AND created_at LIKE ?", (action, day + "%")).fetchone()[0]
            uploads = c.execute(
                "SELECT COUNT(*) FROM audit_logs WHERE action IN ('UPLOAD_PDF', 'UPLOAD_DOCUMENT') AND created_at LIKE ?",
                (day + "%",)).fetchone()[0]
            out.append({"day": day[5:], "logins": n("LOGIN_SUCCESS"), "questions": n("ASK_QUESTION"),
                        "uploads": uploads, "quizzes": n("QUIZ_FINISHED")})
    return out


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
            "uploads": one("SELECT COUNT(*) FROM audit_logs WHERE action IN ('UPLOAD_PDF', 'UPLOAD_DOCUMENT')"),
            "questions": one("SELECT COUNT(*) FROM audit_logs WHERE action='ASK_QUESTION'"),
            "quizzes": one("SELECT COUNT(*) FROM quizzes WHERE status='done'"),
        }
