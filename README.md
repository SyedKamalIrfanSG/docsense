# DocSense - Intelligent PDF Question Answering System

Upload a PDF → ask questions → get the best answer **plus the source passages and page numbers**.
Now with **registration, login, and an admin panel** (manage users + audit logs) backed by SQLite.
No AI API, no internet, no cost: it uses **TF-IDF + cosine similarity** (scikit-learn).

## Run it (VS Code)

1. Open this folder in VS Code (`File > Open Folder`).
2. Open a terminal (`Ctrl + ~`) and create a virtual environment:

   **Windows**
   ```
   python -m venv venv
   venv\Scripts\activate
   ```
   **macOS / Linux**
   ```
   python3 -m venv venv
   source venv/bin/activate
   ```
3. Install requirements:
   ```
   pip install -r requirements.txt
   ```
4. Start the app:
   ```
   python app.py
   ```
5. Open **http://127.0.0.1:5000** in your browser.

No PDF handy? Run `python make_sample_pdf.py` to create two demo PDFs in `sample/`
and upload both. Try: *What is a kernel?*, *Difference between process and thread*, *Advantages of multithreading*,
*Types of CPU scheduling*, *What is a router?* (answered from the second PDF)

Command-line test without the browser: `python test_engine.py`

## Design

The interface follows the Figma design: a lavender brand panel with an illustration beside a clean white form on the
login, register and forgot-password pages, and the same lavender / white / purple (`#7050DB`) style on every other page.
Animations (fade-ins, loaders, the floating answer bubble) and hover effects are kept; there are no glow effects.
The font is Inter, loaded from Google Fonts; if you are offline the page falls back to Segoe UI / system fonts.

* **Remember me** keeps you logged in for 30 days; without it you are logged out when the browser closes.
* **Show / Hide** toggles the password text.
* **Forgot password?** sends a request to the administrator (shown as a "reset requested" tag on *Admin > Users*).
  The admin clicks **Reset password** and gets a temporary password to give to the user (shown only once).
* The **Terms of service** and **Privacy policy** pages are at `/terms` and `/privacy`.

## New features

1. **Answer history** - every question and answer is saved per user. Open **My History** in the top bar to search, re-open
   the answer inside the PDF, delete one entry, or clear everything. Your recent questions also appear as clickable chips.
2. **Multiple PDFs** - upload several PDFs at once. They stay in *Your documents* (saved between visits). Tick the ones you
   want to search; the answer shows which PDF and page it came from. You can View or Delete each PDF.
3. **PDF viewer with highlight** - click any `Page N` button or `View` and the real PDF page opens with the answer
   highlighted like a highlighter pen. Use ‹ › (or the arrow keys) to change page, + / − to zoom, Esc to close.
4. **Question type detection** - the answer is shaped by what you ask:

   | You type | Type | Result |
   |----------|------|--------|
   | What is a kernel? | Definition | the definition sentence + the sentence that explains it |
   | Difference between process and thread / A vs B / Compare A and B | Comparison | two side-by-side columns + a "direct comparison" sentence |
   | Advantages of multithreading / Types of ... / Conditions for deadlock | List | bullet points (from real bullets or from "A, B and C") |
   | How / Why ... | Explanation | the few most relevant sentences |

## Login, registration & admin

* Open the site → you are sent to **/login**. New users click **Register**.
* A default admin is created automatically the first time you run the app:
  **Email:** `admin@docsense.local`  **Password:** `Admin@123`  (change it with the env vars `ADMIN_EMAIL` / `ADMIN_PASSWORD`
  *before the first run*, or delete `data/app.db` and restart after setting them).
* **Admin → Users:** stats, search, registration date, **last login date & time**, login count,
  **Block / Unblock / Delete** (admin accounts are protected).
* **Admin → Audit Logs:** every REGISTER, LOGIN_SUCCESS, LOGIN_FAILED, LOGIN_BLOCKED, LOGIN_LOCKED, LOGOUT,
  UPLOAD_PDF, ASK_QUESTION and admin action, with date/time, user, details and IP. Filter by action or search text.
* Security: hashed passwords (PBKDF2), session login, CSRF tokens on every POST, blocked users are logged out instantly,
  5 failed logins in 10 minutes locks that email for 10 minutes, and users can only query their own PDFs.
* Data is stored in `data/app.db` (SQLite, created automatically). Delete the file to reset everything.

## How it works

| Step | What happens | Where |
|------|--------------|-------|
| 1 | `pypdf` extracts text page by page, cleaning hyphenation / line breaks | `extract_pages`, `clean_text` |
| 2 | Pages are split into overlapping 4-sentence chunks (remembering the page) | `build_chunks` |
| 3 | `TfidfVectorizer` (unigrams + bigrams, stop-words removed) builds a matrix | `PDFQuestionAnswerer.__init__` |
| 4 | Your question is vectorised; cosine similarity ranks every chunk | `ask` |
| 5 | Top chunks = source passages. Inside them, sentences are re-scored (with a bonus for definitions like "X is a …") to pick the short answer | `_best_answer` |

## Files

```
app.py              Flask server (login, register, admin, library, ask, viewer, history)
qa_engine.py        (see below)  PDF text -> chunks -> TF-IDF search over many PDFs, question types
pdf_viewer.py       renders a PDF page as an image and highlights the answer
db.py               SQLite database: users + audit logs
templates/            index, history, login, register, forgot, legal, admin_users, admin_logs, base, auth_base, _topbar, _viewer, _illustration
static/style.css      Main page theme      static/auth.css   Login/admin theme      static/auth.js   Show/Hide password + submit loader      static/app.js   Front-end logic      static/viewer.js   PDF viewer modal
make_sample_pdf.py  Generates a demo PDF
test_engine.py      CLI test
```

## Limitations / ideas

* Highlighting needs the PDF to have a text layer, and works best for single-column pages.
* Scanned (image-only) PDFs have no text layer and need OCR (e.g. `pytesseract`) first.
* TF-IDF matches **words**, not meaning, so a question should share vocabulary with the text.
  Extractive answers are sentences copied from the PDF; they are not generated prose.
* Easy upgrades: sentence-transformers embeddings, multi-PDF search, export answers to a file.
