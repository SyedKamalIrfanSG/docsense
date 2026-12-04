"""
app.py  -  DocSense: Flask server (PDF Question Answering, login / registration, admin panel).

Run:   python app.py
Open:  http://127.0.0.1:5000
"""

import functools
import json
import math
import os
import re
import secrets
import uuid
from datetime import timedelta

from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from markupsafe import escape

import db
from pdf_viewer import render_page
from qa_engine import PDFDocument, PDFExtractionError, SearchIndex

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  PERMANENT_SESSION_LIFETIME=timedelta(days=30))   # used only when 'Remember me' is ticked


def _load_secret_key() -> str:
    """Persistent random secret key (kept in data/secret.key) so logins survive restarts."""
    path = os.path.join(db.DATA_DIR, "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


app.secret_key = os.environ.get("SECRET_KEY") or _load_secret_key()
db.init_db()

PDF_CACHE = {}          # doc_id -> PDFDocument      (parsed lazily, survives only while the server runs)
INDEX_CACHE = {}        # (user_id, (doc ids...)) -> SearchIndex
MAX_INDEXES = 30
MAX_DOCS_PER_USER = 20
API_PREFIXES = ("/upload", "/ask", "/documents", "/page_image", "/history/recent")


def is_api() -> bool:
    return request.path.startswith(API_PREFIXES)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ----------------------------------------------------------------------------
# Helpers: current user, CSRF, audit logging, access decorators
# ----------------------------------------------------------------------------
def audit(action, details="", user=None, email=None):
    user = user or g.get("user")
    db.log_action(action,
                  user_id=user["id"] if user else None,
                  email=email or (user["email"] if user else None),
                  details=details, ip=request.remote_addr or "")


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@app.before_request
def before_request():
    # --- CSRF protection for every POST ---
    if request.method == "POST":
        sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
        if not secrets.compare_digest(session.get("csrf", ""), sent):
            if is_api():
                return jsonify(error="Session expired. Please refresh the page."), 400
            abort(400)

    # --- load the logged-in user; kick out blocked / deleted accounts ---
    g.user = None
    uid = session.get("user_id")
    if uid:
        user = db.get_user(uid)
        if user and user["status"] == "active":
            g.user = user
        else:
            session.clear()
            if user:
                flash("Your account has been blocked by the administrator.", "error")


@app.context_processor
def inject_globals():
    return {"csrf_token": csrf_token, "current_user": g.get("user")}


def login_required(view):
    @functools.wraps(view)
    def wrapper(*a, **kw):
        if g.user is None:
            if is_api():
                return jsonify(error="Please log in again."), 401
            return redirect(url_for("login"))
        return view(*a, **kw)
    return wrapper


def admin_required(view):
    @functools.wraps(view)
    @login_required
    def wrapper(*a, **kw):
        if g.user["role"] != "admin":
            abort(403)
        return view(*a, **kw)
    return wrapper


@app.errorhandler(403)
def forbidden(_):
    return render_template("error.html", code=403, message="You do not have permission to view this page."), 403


@app.errorhandler(400)
def bad_request(_):
    return render_template("error.html", code=400, message="Invalid or expired form. Please go back and try again."), 400


# ----------------------------------------------------------------------------
# Authentication
# ----------------------------------------------------------------------------
@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("index"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        accepted = bool(request.form.get("terms"))

        error = None
        if len(name) < 2:
            error = "Please enter your full name."
        elif not EMAIL_RE.match(email):
            error = "Please enter a valid email address."
        elif len(password) < 8 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
            error = "Password must be at least 8 characters and contain a letter and a number."
        elif password != confirm:
            error = "Passwords do not match."
        elif not accepted:
            error = "Please accept the Terms of service and Privacy policy."
        elif db.get_user_by_email(email):
            error = "This email is already registered."

        if error:
            flash(error, "error")
            return render_template("register.html", name=name, email=email)

        user_id = db.create_user(name, email, password)
        audit("REGISTER", f"New user: {name}", user={"id": user_id, "email": email})
        flash("Registration successful. Please log in.", "success")
        return redirect(url_for("login"))
    return render_template("register.html", name="", email="")


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("index"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = db.get_user_by_email(email) if email else None

        if db.recent_failures(email) >= 5:
            audit("LOGIN_LOCKED", "Too many failed attempts", email=email)
            flash("Too many failed attempts. Please try again in 10 minutes.", "error")
        elif user is None or not db.verify_password(user, password):
            audit("LOGIN_FAILED", "Wrong email or password", user=user, email=email)
            flash("Invalid email or password.", "error")
        elif user["status"] == "blocked":
            audit("LOGIN_BLOCKED", "Blocked account tried to log in", user=user)
            flash("Your account is blocked. Please contact the administrator.", "error")
        else:
            session.clear()
            session["user_id"] = user["id"]
            session.permanent = bool(request.form.get("remember"))      # 'Remember me' = stay logged in for 30 days
            db.record_login(user["id"])
            audit("LOGIN_SUCCESS", "", user=user)
            return redirect(url_for("admin_dashboard" if user["role"] == "admin" else "index"))
        return render_template("login.html", email=email)
    return render_template("login.html", email="")


@app.route("/forgot", methods=["GET", "POST"])
def forgot():
    if g.user:
        return redirect(url_for("index"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()[:200]
        user = db.get_user_by_email(email) if email else None
        audit("PASSWORD_RESET_REQUEST", "Asked the administrator for a password reset", user=user, email=email or None)
        flash("Request sent. Your administrator will give you a temporary password.", "success")
        return redirect(url_for("login"))
    return render_template("forgot.html")


@app.route("/terms")
def terms_page():
    return render_template("legal.html", page="terms")


@app.route("/privacy")
def privacy_page():
    return render_template("legal.html", page="privacy")


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    audit("LOGOUT")
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


# ----------------------------------------------------------------------------
# Document library + question answering (login-protected)
# ----------------------------------------------------------------------------
def highlight(text: str, terms: list) -> str:
    """HTML-escape text and wrap query terms in <mark>."""
    safe = str(escape(text))
    if not terms:
        return safe
    pattern = re.compile(
        r"\b(" + "|".join(re.escape(t) for t in sorted(set(terms), key=len, reverse=True)) + r")\w*",
        re.IGNORECASE)
    return pattern.sub(lambda m: f"<mark>{m.group(0)}</mark>", safe)


def stored_path(row) -> str:
    return os.path.join(UPLOAD_DIR, row["stored_name"])


def doc_json(row) -> dict:
    return {"id": row["id"], "filename": row["filename"], "pages": row["pages"],
            "words": row["words"], "uploaded_at": row["uploaded_at"]}


def load_pdf(row) -> PDFDocument:
    doc = PDF_CACHE.get(row["id"])
    if doc is None:
        doc = PDFDocument(row["id"], stored_path(row), row["filename"])
        PDF_CACHE[row["id"]] = doc
    return doc


def get_index(user_id, rows) -> SearchIndex:
    key = (user_id, tuple(sorted(r["id"] for r in rows)))
    index = INDEX_CACHE.get(key)
    if index is None:
        index = SearchIndex([load_pdf(r) for r in rows])
        if len(INDEX_CACHE) >= MAX_INDEXES:
            INDEX_CACHE.pop(next(iter(INDEX_CACHE)))
        INDEX_CACHE[key] = index
    return index


def forget_document(doc_id):
    PDF_CACHE.pop(doc_id, None)
    for k in [k for k in INDEX_CACHE if doc_id in k[1]]:
        INDEX_CACHE.pop(k, None)


def remove_file(row):
    try:
        os.remove(stored_path(row))
    except OSError:
        pass


@app.route("/")
@login_required
def index():
    return render_template("index.html")


@app.route("/documents")
@login_required
def documents():
    return jsonify(documents=[doc_json(r) for r in db.list_documents(g.user["id"])])


@app.route("/upload", methods=["POST"])
@login_required
def upload():
    file = request.files.get("pdf")
    if file is None or file.filename == "":
        return jsonify(error="Please choose a PDF file."), 400
    file.filename = os.path.basename(file.filename.replace("\\", "/"))       # keep only the file name
    if not file.filename.lower().endswith(".pdf"):
        return jsonify(error=f"{file.filename}: only .pdf files are supported."), 400
    if len(db.list_documents(g.user["id"])) >= MAX_DOCS_PER_USER:
        return jsonify(error=f"You can store at most {MAX_DOCS_PER_USER} PDFs. Delete one first."), 400

    stored = uuid.uuid4().hex + ".pdf"
    path = os.path.join(UPLOAD_DIR, stored)
    file.save(path)
    try:
        doc = PDFDocument(0, path, file.filename)          # validates the PDF and extracts text
    except PDFExtractionError as exc:
        os.remove(path)
        return jsonify(error=f"{file.filename}: {exc}"), 422
    except Exception as exc:
        os.remove(path)
        return jsonify(error=f"{file.filename}: unexpected error ({exc})"), 500

    doc_id = db.add_document(g.user["id"], file.filename, stored, doc.total_pages, doc.word_count)
    doc.doc_id = doc_id
    PDF_CACHE[doc_id] = doc
    audit("UPLOAD_PDF", f"{file.filename} ({doc.total_pages} pages)")
    return jsonify(document=doc_json(db.get_document(doc_id, g.user["id"])))


@app.route("/documents/<int:doc_id>/delete", methods=["POST"])
@login_required
def delete_document(doc_id):
    row = db.get_document(doc_id, g.user["id"])
    if row is None:
        return jsonify(error="Document not found."), 404
    db.delete_document(doc_id, g.user["id"])
    remove_file(row)
    forget_document(doc_id)
    audit("DELETE_PDF", row["filename"])
    return jsonify(ok=True)


def element_json(e, terms):
    return {"html": highlight(e.text, terms), "text": e.text, "hl": e.hl,
            "doc_id": e.doc_id, "doc_name": e.doc_name, "page": e.page}


def all_elements(r):
    """Every answer element in reading order (used for history / highlights)."""
    els = list(r.sentences)
    if r.intro:
        els.append(r.intro)
    els += r.items
    for col in r.columns:
        els += col["items"]
    return els + r.direct


def answer_plain(r) -> str:
    """Plain-text version of the answer, stored in the history."""
    if r.columns:
        lines = [f"{c['title']}: " + " ".join(e.text for e in c["items"]) for c in r.columns]
        lines += ["Both: " + e.text for e in r.direct]
        return "\n".join(lines)
    if r.items:
        head = [r.intro.text] if r.intro else []
        return "\n".join(head + [f"\u2022 {e.text}" for e in r.items])
    return " ".join(e.text for e in r.sentences)


@app.route("/ask", methods=["POST"])
@login_required
def ask():
    data = request.get_json(silent=True) or {}
    question = (data.get("question") or "").strip()
    try:
        top_k = min(max(int(data.get("top_k", 3)), 1), 8)
        ids = [int(i) for i in (data.get("doc_ids") or [])]
    except (TypeError, ValueError):
        return jsonify(error="Invalid request."), 400
    if len(question) < 2:
        return jsonify(error="Please type a question."), 400

    rows = db.get_documents(g.user["id"], ids)            # only the user's own PDFs
    if not rows:
        return jsonify(error="Select at least one document to search."), 400
    try:
        index = get_index(g.user["id"], rows)
        result = index.ask(question, top_k=top_k)
    except (PDFExtractionError, OSError) as exc:
        return jsonify(error=f"Could not read a document: {exc}"), 500

    scope = ", ".join(r["filename"] for r in rows)
    if not result.found:
        audit("ASK_QUESTION", f"[{scope}] {question[:200]} (no answer)")
        db.add_history(g.user["id"], question, result.qtype, "No relevant answer was found.", "[]", scope, 0)
        return jsonify(found=False, qtype=result.qtype,
                       message="I couldn't find anything relevant in the selected documents. Try different keywords.")

    terms = result.terms
    els = all_elements(result)
    evidence, seen = [], set()
    for e in els:
        k = (e.doc_id, e.page, e.hl)
        if k not in seen and len(evidence) < 8:
            seen.add(k)
            evidence.append({"doc_id": e.doc_id, "doc_name": e.doc_name, "page": e.page, "hl": e.hl})
    audit("ASK_QUESTION", f"[{scope}] {question[:200]} ({result.qtype})")
    db.add_history(g.user["id"], question, result.qtype, answer_plain(result),
                   json.dumps(evidence), scope, round(result.confidence * 100, 1))

    return jsonify(
        found=True, qtype=result.qtype, qtype_label=result.label,
        confidence=round(result.confidence * 100, 1),
        sentences=[element_json(e, terms) for e in result.sentences],
        intro=element_json(result.intro, terms) if result.intro else None,
        items=[element_json(e, terms) for e in result.items],
        columns=[{"title": c["title"], "items": [element_json(e, terms) for e in c["items"]]} for c in result.columns],
        direct=[element_json(e, terms) for e in result.direct],
        passages=[{"doc_id": p.doc_id, "doc_name": p.doc_name, "page": p.page, "score": round(p.score * 100, 1),
                   "html": highlight(p.text, p.terms), "raw": p.text} for p in result.passages])


# ----------------------------------------------------------------------------
# PDF viewer: one page as an image, answer highlighted
# ----------------------------------------------------------------------------
@app.route("/page_image", methods=["POST"])
@login_required
def page_image():
    data = request.get_json(silent=True) or {}
    try:
        doc_id, page = int(data.get("doc_id", 0)), int(data.get("page", 1))
        scale = float(data.get("scale", 1.5))
    except (TypeError, ValueError):
        return jsonify(error="Invalid request."), 400
    row = db.get_document(doc_id, g.user["id"])
    if row is None:
        return jsonify(error="Document not found (it may have been deleted)."), 404
    highlights = [str(h)[:1200] for h in (data.get("highlights") or [])[:12] if h]
    try:
        png, total, page_used, hits = render_page(stored_path(row), page, highlights, scale)
    except Exception as exc:
        return jsonify(error=f"Could not render the page: {exc}"), 500
    resp = Response(png, mimetype="image/png")
    resp.headers.update({"X-Page-Count": str(total), "X-Page": str(page_used),
                         "X-Highlights": str(hits), "Cache-Control": "no-store"})
    return resp


# ----------------------------------------------------------------------------
# Answer history
# ----------------------------------------------------------------------------
@app.route("/history")
@login_required
def history_page():
    search = request.args.get("q", "").strip()
    page = max(request.args.get("page", 1, type=int), 1)
    per_page = 8
    rows, total = db.list_history(g.user["id"], search, page, per_page)
    existing = {d["id"] for d in db.list_documents(g.user["id"])}
    for h in rows:
        try:
            ev = json.loads(h["evidence"] or "[]")
        except ValueError:
            ev = []
        ev = [e for e in ev if e["doc_id"] in existing]          # only PDFs that still exist
        h["view"] = ({"doc_id": ev[0]["doc_id"], "page": ev[0]["page"], "title": ev[0]["doc_name"],
                      "highlights": [e["hl"] for e in ev if e["doc_id"] == ev[0]["doc_id"]]} if ev else None)
    return render_template("history.html", items=rows, total=total, page=page,
                           pages=max(math.ceil(total / per_page), 1), search=search)


@app.route("/history/recent")
@login_required
def history_recent():
    return jsonify(questions=db.recent_questions(g.user["id"], 8))


@app.route("/history/<int:history_id>/delete", methods=["POST"])
@login_required
def history_delete(history_id):
    if db.delete_history(g.user["id"], history_id):
        audit("DELETE_HISTORY", f"entry #{history_id}")
        flash("Answer removed from your history.", "success")
    return redirect(request.referrer or url_for("history_page"))


@app.route("/history/clear", methods=["POST"])
@login_required
def history_clear():
    n = db.clear_history(g.user["id"])
    audit("CLEAR_HISTORY", f"{n} entries")
    flash(f"History cleared ({n} entries).", "success")
    return redirect(url_for("history_page"))


# ----------------------------------------------------------------------------
# Admin panel
# ----------------------------------------------------------------------------
def make_temp_password() -> str:
    """10 random characters containing an upper-case letter, a lower-case letter and a digit."""
    lower, upper, digits = "abcdefghjkmnpqrstuvwxyz", "ABCDEFGHJKMNPQRSTUVWXYZ", "23456789"
    chars = [secrets.choice(upper), secrets.choice(lower), secrets.choice(digits)]
    chars += [secrets.choice(lower + upper + digits) for _ in range(7)]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


@app.route("/admin")
@admin_required
def admin_dashboard():
    search = request.args.get("q", "").strip()
    return render_template("admin_users.html", users=db.list_users(search), stats=db.stats(),
                           search=search, pending=db.pending_resets())


@app.route("/admin/users/<int:user_id>/<action>", methods=["POST"])
@admin_required
def admin_user_action(user_id, action):
    target = db.get_user(user_id)
    if target is None:
        flash("User not found.", "error")
    elif target["role"] == "admin":
        flash("Administrator accounts cannot be blocked or deleted.", "error")
    elif action == "block":
        db.set_status(user_id, "blocked")
        audit("ADMIN_BLOCK_USER", f"Blocked {target['email']}")
        flash(f"{target['email']} has been blocked.", "success")
    elif action == "unblock":
        db.set_status(user_id, "active")
        audit("ADMIN_UNBLOCK_USER", f"Unblocked {target['email']}")
        flash(f"{target['email']} has been unblocked.", "success")
    elif action == "reset":
        temp = make_temp_password()
        db.set_password(user_id, temp)
        audit("ADMIN_RESET_PASSWORD", f"Reset password for {target['email']}")
        flash(f"Temporary password for {target['email']}:  {temp}   (shown only once - share it privately)", "success")
    elif action == "delete":
        for d in db.list_documents(user_id):
            remove_file(d)
            forget_document(d["id"])
        db.delete_user_content(user_id)
        db.delete_user(user_id)
        audit("ADMIN_DELETE_USER", f"Deleted {target['email']}")
        flash(f"{target['email']} has been deleted.", "success")
    else:
        abort(400)
    return redirect(request.referrer or url_for("admin_dashboard"))


@app.route("/admin/logs")
@admin_required
def admin_logs():
    action = request.args.get("action", "")
    search = request.args.get("q", "").strip()
    page = max(request.args.get("page", 1, type=int), 1)
    per_page = 20
    logs, total = db.list_logs(action, search, page, per_page)
    return render_template("admin_logs.html", logs=logs, total=total, page=page,
                           pages=max(math.ceil(total / per_page), 1),
                           action=action, search=search, actions=db.log_actions())


if __name__ == "__main__":
    app.run(debug=True, port=5000)
