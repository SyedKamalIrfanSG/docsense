# DocSense - Intelligent Document Question Answering System

Upload a PDF, Word document (.docx), PowerPoint presentation (.pptx), or text file (.txt) → ask questions → get the best answer **plus the source passages and locations**.
Now with **registration, login, and an admin panel** (manage users + audit logs) backed by SQLite.
Document search works offline with **TF-IDF + cosine similarity** (scikit-learn). Optional AI chat uses OpenRouter's
free-model router; an OpenRouter API key and internet access are required.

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

DocSense extracts text from PDFs, Word documents, PowerPoint slides, and text files. Word files are indexed by
heading-based sections (or as one section if they have no headings); PowerPoint files are indexed slide by slide;
plain text files can use form feeds (`\f`) to mark source pages. PDF page highlighting remains available for PDFs,
while other original files can be downloaded from their source links.

Command-line test without the browser: `python test_engine.py`

## Free AI chatbot

The main page includes a general-purpose AI chat. It answers from model knowledge (not live web results) and can
optionally use relevant excerpts from selected documents, with source links. It uses OpenRouter's free-model router,
which chooses from available free models; model availability and daily quotas can change. OpenRouter currently
documents 50 free-model requests per day for accounts without purchased credits.

1. Create an API key at [OpenRouter](https://openrouter.ai/keys).
2. In the PowerShell terminal used to run DocSense, set the key for that terminal session:
   ```
   $env:OPENROUTER_API_KEY = "your-key"
   ```
3. Restart DocSense and ask anything in **General AI chat**. Select documents if you want to add them as context.

The chatbot sends questions, recent chat turns, and relevant selected-document excerpts to OpenRouter and its
selected free model provider. Avoid sensitive information. Requests use the `openrouter/free` router only and do not
fall back to paid models. Free-model availability and quotas can change. Keep the API key private and never commit it
to source control. Without a key, document search still works.

## What's new in this version

| Feature | Where | What it does |
|---------|-------|--------------|
| **Quiz Master** | top bar > *Quiz Master* | Builds a quiz from YOUR documents: *Term*, *Meaning*, *Fill in the blank*, *List* and *True or false* questions. Optional 30-second timer, instant feedback with the source sentence and a source link, a score screen, a full review, **Practise my mistakes**, and a saved quiz history with average / best score. |
| **Spelling tolerance** | main page | Type `karnel` and DocSense searches `kernel` and shows *"Showing results for kernel"* with a link to search your exact spelling instead. |
| **Synonyms and abbreviations** | main page | `OS` also searches *operating system*, `CPU` also searches *processor*, and so on. Add your own groups in `synonyms.json` (restart the app). |
| **Try asking and auto-complete** | main page | Suggested questions made from your documents, and a drop-down while you type. |
| **General AI chatbot** | main page | Answers general questions, optionally uses selected document passages, and suggests related follow-up questions. |
| **Answer feedback** | under each answer | Rate answers with a thumbs up or down, and copy an answer with one click. |
| **Accuracy report** | admin > *Feedback* | Helpful-rate by question type and by search confidence, plus the recent thumbs-down answers to review. |
| **My account** | click your name | Change name, **change password**, or delete your own account and data. |
| **Export my answers** | My History > *Export PDF* | Download your saved answers as a PDF study sheet. |
| **Admin charts and CSV** | admin > Users / Audit Logs | 7-day activity chart, quizzes-taken counter, and *Export CSV* of the audit log. |

**How the Quiz Master works (no AI service):** it finds definitions ("X is a ..."), bullet lists and sentences like
"The conditions are A, B and C", picks key terms by word rarity, and uses other terms from the same documents as the wrong
options. True/false questions are either a real sentence or the same sentence with one term swapped. Correct answers
stay on the server until you answer. Questions are generated by rules, so a document with clear definitions and lists
gives the best quizzes, and you should always check the shown source page.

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
   the source document, delete one entry, or clear everything. Your recent questions also appear as clickable chips.
2. **Multiple documents** - upload several supported files at once. They stay in *Your documents* (saved between visits). Tick the ones to search; answers include source locations. PDFs can be viewed with highlights and other file types can be downloaded. You can delete each document.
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
  UPLOAD_DOCUMENT, ASK_QUESTION and admin action, with date/time, user, details and IP. Filter by action or search text.
* Security: hashed passwords (PBKDF2), session login, CSRF tokens on every POST, blocked users are logged out instantly,
  5 failed logins in 10 minutes locks that email for 10 minutes, and users can only query their own documents.
* Data is stored in `data/app.db` (SQLite, created automatically). Delete the file to reset everything.

## How it works

| Step | What happens | Where |
|------|--------------|-------|
| 1 | Format-specific extractors read PDF pages, Word sections, PowerPoint slides, or text-file source pages | `extract_document_units`, `clean_text` |
| 2 | Pages are split into overlapping 4-sentence chunks (remembering the page) | `build_chunks` |
| 3 | `TfidfVectorizer` (unigrams + bigrams, stop-words removed) builds a matrix | `SearchIndex.__init__` |
| 4 | Your question is vectorised; cosine similarity ranks every chunk | `ask` |
| 5 | Top chunks = source passages. Inside them, sentences are re-scored (with a bonus for definitions like "X is a …") to pick the short answer | `_best_answer` |

## Files

```
app.py              Flask server (login, register, admin, library, ask, viewer, history)
qa_engine.py        (see below)  multi-format document text -> chunks -> TF-IDF search, question types
pdf_viewer.py       renders a PDF page as an image and highlights the answer
db.py               SQLite database: users + audit logs
quiz_engine.py       quiz + suggestion generator
synonyms.json       editable abbreviations / synonyms
templates/            quiz, quiz_history, account, admin_feedback, index, history, login, register, forgot, legal, admin_users, admin_logs, base, auth_base, _topbar, _viewer, _illustration
static/style.css      Main page theme      static/auth.css   Login/admin theme      static/quiz.js   Quiz Master      static/auth.js   Show/Hide password + submit loader      static/app.js   Front-end logic      static/viewer.js   PDF viewer modal
make_sample_pdf.py  Generates a demo PDF
test_engine.py      CLI test
```

## Limitations / ideas

* Spelling tolerance only corrects words that do not occur in your documents; it cannot fix a typo that is itself a real word.
* Highlighting needs the PDF to have a text layer, and works best for single-column pages.
* Scanned (image-only) PDFs have no text layer and need OCR (e.g. `pytesseract`) first.
* TF-IDF matches **words**, not meaning, so a question should share vocabulary with the text.
  Extractive answers are sentences copied from your document; they are not generated prose.
* Easy upgrades: sentence-transformers embeddings, cross-format document search, export answers to a file.
