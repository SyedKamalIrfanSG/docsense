"""
app.py  -  DocSense: Flask server (document Question Answering, login / registration, admin panel).

Run:   python app.py
Open:  http://127.0.0.1:5000
"""

import csv
import functools
import io
import json
import math
import os
import re
import secrets
import uuid
from datetime import timedelta

from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template,
                   request, send_file, session, url_for)
from markupsafe import escape

import db
import cloud_ai
from pdf_viewer import render_page
from qa_engine import Document, DocumentExtractionError, SearchIndex
from quiz_engine import ALL_TYPES, TYPE_LABELS, build_quiz, suggestions as make_suggestions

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

DOCUMENT_CACHE = {}     # doc_id -> Document (parsed lazily, survives only while the server runs)
INDEX_CACHE = {}        # (user_id, (doc ids...)) -> SearchIndex
MAX_INDEXES = 30
MAX_DOCS_PER_USER = 20
API_PREFIXES = ("/upload", "/ask", "/chat", "/documents", "/page_image", "/history/recent", "/feedback", "/suggestions", "/quiz/start", "/quiz/api")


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


def source_unit_label(filename: str) -> str:
    extension = os.path.splitext(filename)[1].lower()
    return {".pdf": "Page", ".pptx": "Slide"}.get(extension, "Section")


def doc_json(row) -> dict:
    unit_label = source_unit_label(row["filename"])
    return {"id": row["id"], "filename": row["filename"], "pages": row["pages"],
            "words": row["words"], "uploaded_at": row["uploaded_at"], "unit_label": unit_label}


def load_document(row) -> Document:
    doc = DOCUMENT_CACHE.get(row["id"])
    if doc is None:
        doc = Document(row["id"], stored_path(row), row["filename"])
        DOCUMENT_CACHE[row["id"]] = doc
    return doc


def get_index(user_id, rows) -> SearchIndex:
    key = (user_id, tuple(sorted(r["id"] for r in rows)))
    index = INDEX_CACHE.get(key)
    if index is None:
        index = SearchIndex([load_document(r) for r in rows])
        if len(INDEX_CACHE) >= MAX_INDEXES:
            INDEX_CACHE.pop(next(iter(INDEX_CACHE)))
        INDEX_CACHE[key] = index
    return index


def forget_document(doc_id):
    DOCUMENT_CACHE.pop(doc_id, None)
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
    file = request.files.get("document") or request.files.get("pdf")
    if file is None or file.filename == "":
        return jsonify(error="Please choose a document file."), 400
    file.filename = os.path.basename(file.filename.replace("\\", "/"))       # keep only the file name
    extension = os.path.splitext(file.filename)[1].lower()
    if extension not in {".pdf", ".docx", ".pptx", ".txt"}:
        return jsonify(error=f"{file.filename}: supported formats are PDF, Word (.docx), PowerPoint (.pptx), and text (.txt)."), 400
    if len(db.list_documents(g.user["id"])) >= MAX_DOCS_PER_USER:
        return jsonify(error=f"You can store at most {MAX_DOCS_PER_USER} documents. Delete one first."), 400

    stored = uuid.uuid4().hex + extension
    path = os.path.join(UPLOAD_DIR, stored)
    file.save(path)
    try:
        doc = Document(0, path, file.filename)
    except DocumentExtractionError as exc:
        os.remove(path)
        return jsonify(error=f"{file.filename}: {exc}"), 422
    except Exception as exc:
        os.remove(path)
        return jsonify(error=f"{file.filename}: unexpected error ({exc})"), 500

    doc_id = db.add_document(g.user["id"], file.filename, stored, doc.total_pages, doc.word_count)
    doc.doc_id = doc_id
    DOCUMENT_CACHE[doc_id] = doc
    audit("UPLOAD_DOCUMENT", f"{file.filename} ({doc.total_pages} source units)")
    return jsonify(document=doc_json(db.get_document(doc_id, g.user["id"])))


@app.route("/documents/<int:doc_id>/download")
@login_required
def download_document(doc_id):
    row = db.get_document(doc_id, g.user["id"])
    if row is None:
        abort(404)
    return send_file(stored_path(row), as_attachment=True, download_name=row["filename"])


@app.route("/documents/<int:doc_id>/delete", methods=["POST"])
@login_required
def delete_document(doc_id):
    row = db.get_document(doc_id, g.user["id"])
    if row is None:
        return jsonify(error="Document not found."), 404
    db.delete_document(doc_id, g.user["id"])
    remove_file(row)
    forget_document(doc_id)
    audit("DELETE_DOCUMENT", row["filename"])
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

    rows = db.get_documents(g.user["id"], ids)            # only the user's own documents
    if not rows:
        return jsonify(error="Select at least one document to search."), 400
    try:
        index = get_index(g.user["id"], rows)
        result = index.ask(question, top_k=top_k, correct=not data.get("exact"))
    except (DocumentExtractionError, OSError) as exc:
        return jsonify(error=f"Could not read a document: {exc}"), 500

    scope = ", ".join(r["filename"] for r in rows)
    if not result.found:
        audit("ASK_QUESTION", f"[{scope}] {question[:200]} (no answer)")
        db.add_history(g.user["id"], question, result.qtype, "No relevant answer was found.", "[]", scope, 0)
        return jsonify(found=False, qtype=result.qtype, corrected=result.corrected, fixes=result.fixes,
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
    history_id = db.add_history(g.user["id"], question, result.qtype, answer_plain(result),
                                json.dumps(evidence), scope, round(result.confidence * 100, 1))

    return jsonify(
        found=True, qtype=result.qtype, qtype_label=result.label, history_id=history_id,
        original=result.original, corrected=result.corrected, fixes=result.fixes, expanded=result.expanded,
        confidence=round(result.confidence * 100, 1),
        sentences=[element_json(e, terms) for e in result.sentences],
        intro=element_json(result.intro, terms) if result.intro else None,
        items=[element_json(e, terms) for e in result.items],
        columns=[{"title": c["title"], "items": [element_json(e, terms) for e in c["items"]]} for c in result.columns],
        direct=[element_json(e, terms) for e in result.direct],
        passages=[{"doc_id": p.doc_id, "doc_name": p.doc_name, "page": p.page, "score": round(p.score * 100, 1),
                   "html": highlight(p.text, p.terms), "raw": p.text} for p in result.passages])


@app.route("/chat", methods=["POST"])
@login_required
def chat():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Invalid chat request."), 400
    raw_question = data.get("question")
    if not isinstance(raw_question, str) or len(raw_question) > 1200:
        return jsonify(error="Please enter a question (up to 1,200 characters)."), 400
    question = raw_question.strip()
    raw_ids = data.get("doc_ids", [])
    history = data.get("history", [])
    if len(question) < 2:
        return jsonify(error="Please enter a question (up to 1,200 characters)."), 400
    if not isinstance(raw_ids, list) or len(raw_ids) > MAX_DOCS_PER_USER:
        return jsonify(error="Invalid document selection."), 400
    if not isinstance(history, list):
        return jsonify(error="Invalid chat history."), 400
    try:
        ids = list(dict.fromkeys(int(doc_id) for doc_id in raw_ids))
    except (TypeError, ValueError):
        return jsonify(error="Invalid document selection."), 400

    messages = []
    for item in history[-8:]:
        if not isinstance(item, dict):
            return jsonify(error="Invalid chat history."), 400
        role = item.get("role")
        if not isinstance(role, str) or role not in {"user", "assistant"} or not isinstance(item.get("content"), str):
            return jsonify(error="Invalid chat history."), 400
        content = item["content"][:1000].strip()
        if content:
            messages.append({"role": role, "content": content})

    rows = db.get_documents(g.user["id"], ids) if ids else []
    if len(rows) != len(ids):
        return jsonify(error="One or more selected documents are unavailable."), 404
    scope = ", ".join(row["filename"] for row in rows) or "general chat"

    sources = []
    citations = []
    if rows:
        try:
            index = get_index(g.user["id"], rows)
            result = index.ask(question, top_k=4, min_score=0.02, correct=False)
        except (DocumentExtractionError, OSError) as exc:
            return jsonify(error=f"Could not read a document: {exc}"), 500
        except ValueError:
            result = None

        if result:
            for i, passage in enumerate(result.passages, start=1):
                location = f"{source_unit_label(passage.doc_name)} {passage.page}"
                sources.append({"filename": passage.doc_name, "location": location, "text": passage.text[:2500]})
                citations.append({"id": i, "doc_id": passage.doc_id, "doc_name": passage.doc_name,
                                  "page": passage.page, "location": location})
    try:
        answer, suggestions = cloud_ai.answer(question, sources, messages)
    except cloud_ai.CloudAIError as exc:
        return jsonify(error=str(exc)), 503

    audit("CHAT_QUESTION", f"[{scope}] {question[:200]}")
    return jsonify(answer=answer, citations=citations, suggestions=suggestions)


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
    if not row["filename"].lower().endswith(".pdf"):
        return jsonify(error="Page highlighting is available for PDF files only. Download the original document instead."), 415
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
        ev = [e for e in ev if e["doc_id"] in existing]          # only documents that still exist
        h["view"] = ({"doc_id": ev[0]["doc_id"], "page": ev[0]["page"], "title": ev[0]["doc_name"],
                      "is_pdf": ev[0]["doc_name"].lower().endswith(".pdf"),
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
# Feedback (thumbs up / down), suggestions, history export
# ----------------------------------------------------------------------------
@app.route("/feedback", methods=["POST"])
@login_required
def feedback():
    data = request.get_json(silent=True) or {}
    try:
        hid, value = int(data.get("history_id")), int(data.get("value", 0))
    except (TypeError, ValueError):
        return jsonify(error="Invalid request."), 400
    if not db.set_feedback(g.user["id"], hid, value):
        return jsonify(error="Answer not found."), 404
    return jsonify(ok=True, value=value)


SUGGEST_CACHE = {}


@app.route("/suggestions")
@login_required
def suggestions_route():
    """Questions the uploaded documents can answer: 'Try asking' chips + auto-complete list."""
    try:
        ids = [int(i) for i in request.args.get("ids", "").split(",") if i.strip()]
    except ValueError:
        return jsonify(error="Invalid request."), 400
    rows = db.get_documents(g.user["id"], ids)
    if not rows:
        return jsonify(try_asking=[], autocomplete=[])
    key = tuple(sorted(r["id"] for r in rows))
    if key not in SUGGEST_CACHE:
        picks, allq = make_suggestions([load_document(r) for r in rows], n=6)
        if len(SUGGEST_CACHE) > 60:
            SUGGEST_CACHE.pop(next(iter(SUGGEST_CACHE)))
        SUGGEST_CACHE[key] = {"try_asking": list(picks), "autocomplete": allq}
    return jsonify(**SUGGEST_CACHE[key])


@app.route("/history/export.pdf")
@login_required
def history_export():
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer
    import html as _html

    search = request.args.get("q", "").strip()
    rows, _ = db.list_history(g.user["id"], search, 1, 300)
    esc = lambda t: _html.escape(str(t or "")).replace("\n", "<br/>")
    purple, ink, muted = colors.HexColor("#7050DB"), colors.HexColor("#242139"), colors.HexColor("#6B6785")
    title = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=20, textColor=ink, spaceAfter=2)
    sub = ParagraphStyle("s", fontName="Helvetica", fontSize=9, textColor=muted, spaceAfter=10)
    qst = ParagraphStyle("q", fontName="Helvetica-Bold", fontSize=11.5, textColor=ink, spaceBefore=10, spaceAfter=3, leading=15)
    ans = ParagraphStyle("a", fontName="Helvetica", fontSize=10, textColor=ink, leading=14, leftIndent=8, borderPadding=(4, 4, 4, 8))
    meta = ParagraphStyle("m", fontName="Helvetica-Oblique", fontSize=8, textColor=muted, spaceBefore=3, leftIndent=8)
    story = [Paragraph("DocSense", ParagraphStyle("b", fontName="Helvetica-Bold", fontSize=11, textColor=purple)),
             Paragraph("My saved answers", title),
             Paragraph(esc(f"{g.user['name']}  |  {len(rows)} answer(s)  |  exported {db.now()}"), sub),
             HRFlowable(width="100%", thickness=1, color=purple, spaceAfter=4)]
    if not rows:
        story.append(Paragraph("No saved answers yet.", sub))
    for h in rows:
        story += [Paragraph(esc(h["question"]), qst),
                  Paragraph(esc(h["answer"]), ans),
                  Paragraph(esc(f"{h['qtype'].title()}  |  {h['created_at']}  |  Searched: {h['scope'] or '-'}"), meta)]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=16 * mm,
                      title="DocSense - my saved answers", author=g.user["name"]).build(story)
    audit("EXPORT_HISTORY", f"{len(rows)} answers")
    return Response(buf.getvalue(), mimetype="application/pdf",
                    headers={"Content-Disposition": "attachment; filename=docsense-my-answers.pdf"})


# ----------------------------------------------------------------------------
# Quiz master
# ----------------------------------------------------------------------------
def public_question(q):
    """What the browser may see BEFORE answering (no correct answer, no explanation)."""
    return {"id": q["id"], "type": q["type"], "type_label": q["type_label"], "prompt": q["prompt"], "options": q["options"]}


def quiz_or_404(quiz_id):
    quiz = db.get_quiz(quiz_id, g.user["id"])
    if quiz is None:
        return None, (jsonify(error="Quiz not found."), 404)
    return quiz, None


@app.route("/quiz")
@login_required
def quiz_page():
    return render_template("quiz.html", summary=db.quiz_summary(g.user["id"]), type_labels=TYPE_LABELS, all_types=ALL_TYPES)


@app.route("/quiz/start", methods=["POST"])
@login_required
def quiz_start():
    data = request.get_json(silent=True) or {}
    try:
        count = min(max(int(data.get("count", 10)), 3), 25)
        ids = [int(i) for i in (data.get("doc_ids") or [])]
    except (TypeError, ValueError):
        return jsonify(error="Invalid request."), 400
    timed = bool(data.get("timed"))

    retry_of = data.get("retry_of")
    if retry_of:                                              # "practise my mistakes": re-use the wrong questions
        old, err = quiz_or_404(int(retry_of))
        if err:
            return err
        answers = json.loads(old["answers"] or "{}")
        qs = [q for q in json.loads(old["questions"]) if answers.get(str(q["id"])) != q["answer"]]
        if not qs:
            return jsonify(error="You answered everything correctly. Nothing to practise!"), 400
        for i, q in enumerate(qs):
            q["id"] = i
        scope, note = old["scope"], ""
    else:
        rows = db.get_documents(g.user["id"], ids)
        if not rows:
            return jsonify(error="Select at least one document for the quiz."), 400
        try:
            docs = [load_document(r) for r in rows]
        except (DocumentExtractionError, OSError) as exc:
            return jsonify(error=f"Could not read a document: {exc}"), 500
        qs, note = build_quiz(docs, count=count, types=data.get("types"))
        if not qs:
            return jsonify(error="No quiz questions could be created from these documents. Try a document with definitions and lists."), 422
        scope = ", ".join(r["filename"] for r in rows)

    quiz_id = db.create_quiz(g.user["id"], scope, json.dumps(qs), len(qs), timed)
    audit("QUIZ_START", f"{len(qs)} questions from [{scope}]" + (" (practice mistakes)" if retry_of else ""))
    return jsonify(quiz_id=quiz_id, total=len(qs), timed=timed, note=note, scope=scope,
                   questions=[public_question(q) for q in qs])


@app.route("/quiz/api/<int:quiz_id>/answer", methods=["POST"])
@login_required
def quiz_answer(quiz_id):
    quiz, err = quiz_or_404(quiz_id)
    if err:
        return err
    if quiz["status"] != "active":
        return jsonify(error="This quiz is already finished."), 400
    data = request.get_json(silent=True) or {}
    questions = json.loads(quiz["questions"])
    try:
        qid, choice = int(data.get("qid")), int(data.get("choice", -1))
        q = questions[qid]
    except (TypeError, ValueError, IndexError):
        return jsonify(error="Invalid question."), 400
    answers = json.loads(quiz["answers"] or "{}")
    if str(qid) not in answers:                               # the first answer counts; it cannot be changed
        answers[str(qid)] = choice if 0 <= choice < len(q["options"]) else -1
        db.save_quiz_answers(quiz_id, json.dumps(answers))
    chosen = answers[str(qid)]
    score = sum(1 for k, v in answers.items() if questions[int(k)]["answer"] == v)
    return jsonify(correct=(chosen == q["answer"]), chosen=chosen, answer_index=q["answer"], explain=q["explain"],
                   source=q["source"], score=score)


@app.route("/quiz/api/<int:quiz_id>/finish", methods=["POST"])
@login_required
def quiz_finish(quiz_id):
    quiz, err = quiz_or_404(quiz_id)
    if err:
        return err
    questions, answers = json.loads(quiz["questions"]), json.loads(quiz["answers"] or "{}")
    score = sum(1 for q in questions if answers.get(str(q["id"])) == q["answer"])
    if quiz["status"] == "active":
        db.finish_quiz(quiz_id, score)
        audit("QUIZ_FINISHED", f"{score}/{len(questions)} ({round(100 * score / len(questions))}%) on [{quiz['scope']}]")
    review = [{"id": q["id"], "type_label": q["type_label"], "prompt": q["prompt"], "options": q["options"],
               "answer_index": q["answer"], "chosen": answers.get(str(q["id"]), -1), "explain": q["explain"], "source": q["source"]}
              for q in questions]
    return jsonify(score=score, total=len(questions), percent=round(100 * score / len(questions)), review=review,
                   quiz_id=quiz_id, summary=db.quiz_summary(g.user["id"]))


@app.route("/quiz/history")
@login_required
def quiz_history():
    page = max(request.args.get("page", 1, type=int), 1)
    rows, total = db.list_quizzes(g.user["id"], page, 8)
    for r in rows:
        qs, ans = json.loads(r["questions"]), json.loads(r["answers"] or "{}")
        r["percent"] = round(100 * r["score"] / r["total"]) if r["total"] else 0
        r["items"] = [{"prompt": q["prompt"], "correct": ans.get(str(q["id"])) == q["answer"],
                       "right": q["options"][q["answer"]],
                       "yours": q["options"][ans[str(q["id"])]] if ans.get(str(q["id"]), -1) >= 0 else "(no answer)"} for q in qs]
    return render_template("quiz_history.html", items=rows, total=total, page=page, pages=max(math.ceil(total / 8), 1),
                           summary=db.quiz_summary(g.user["id"]))


@app.route("/quiz/<int:quiz_id>/delete", methods=["POST"])
@login_required
def quiz_delete(quiz_id):
    if db.delete_quiz(g.user["id"], quiz_id):
        flash("Quiz removed from your history.", "success")
    return redirect(request.referrer or url_for("quiz_history"))


# ----------------------------------------------------------------------------
# My account: profile, change password, delete account
# ----------------------------------------------------------------------------
@app.route("/account")
@login_required
def account():
    return render_template("account.html", docs=len(db.list_documents(g.user["id"])),
                           summary=db.quiz_summary(g.user["id"]))


@app.route("/account/name", methods=["POST"])
@login_required
def account_name():
    name = request.form.get("name", "").strip()
    if len(name) < 2 or len(name) > 80:
        flash("Please enter your full name (2 to 80 characters).", "error")
    else:
        db.set_name(g.user["id"], name)
        audit("PROFILE_UPDATED", f"Name changed to {name}")
        flash("Your name has been updated.", "success")
    return redirect(url_for("account"))


@app.route("/account/password", methods=["POST"])
@login_required
def account_password():
    current, new, confirm = (request.form.get(k, "") for k in ("current", "new", "confirm"))
    if not db.verify_password(g.user, current):
        audit("PASSWORD_CHANGE_FAILED", "Wrong current password")
        flash("Your current password is not correct.", "error")
    elif len(new) < 8 or not re.search(r"[A-Za-z]", new) or not re.search(r"\d", new):
        flash("New password must be at least 8 characters and contain a letter and a number.", "error")
    elif new != confirm:
        flash("The new passwords do not match.", "error")
    elif new == current:
        flash("Please choose a password that is different from the current one.", "error")
    else:
        db.set_password(g.user["id"], new)
        audit("PASSWORD_CHANGED", "User changed their own password")
        flash("Password changed successfully.", "success")
    return redirect(url_for("account"))


@app.route("/account/delete", methods=["POST"])
@login_required
def account_delete():
    if g.user["role"] == "admin":
        flash("Administrator accounts cannot be deleted here.", "error")
        return redirect(url_for("account"))
    if not db.verify_password(g.user, request.form.get("password", "")) or request.form.get("confirm", "").strip().upper() != "DELETE":
        flash("Type DELETE and your correct password to delete your account.", "error")
        return redirect(url_for("account"))
    uid, email = g.user["id"], g.user["email"]
    for d in db.list_documents(uid):
        remove_file(d)
        forget_document(d["id"])
    audit("ACCOUNT_DELETED_SELF", f"{email} deleted their own account")
    db.delete_user_content(uid)
    db.delete_user(uid)
    session.clear()
    flash("Your account and all your data were deleted.", "success")
    return redirect(url_for("login"))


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
    activity = db.activity_by_day(7)
    peak = max([1] + [max(a["logins"], a["questions"], a["quizzes"]) for a in activity])
    return render_template("admin_users.html", users=db.list_users(search), stats=db.stats(),
                           search=search, pending=db.pending_resets(), activity=activity, peak=peak)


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


@app.route("/admin/feedback")
@admin_required
def admin_feedback():
    return render_template("admin_feedback.html", fb=db.feedback_stats())


def _csv_safe(v):
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v          # stops spreadsheet formula injection


@app.route("/admin/logs/export.csv")
@admin_required
def admin_logs_export():
    rows = db.all_logs(request.args.get("action", ""), request.args.get("q", "").strip())
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date & time", "User", "Action", "Details", "IP address"])
    for r in rows:
        w.writerow([r["created_at"], _csv_safe(r["user_email"]), r["action"], _csv_safe(r["details"]), r["ip_address"]])
    audit("EXPORT_AUDIT_LOG", f"{len(rows)} rows")
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=docsense-audit-log.csv"})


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
