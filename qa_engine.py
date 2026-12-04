"""
qa_engine.py
------------
Core logic of the PDF Question Answering system (no AI API needed).

Pipeline
    PDF(s) --> text per page --> clean --> sentences --> overlapping chunks
           --> ONE TF-IDF matrix over all chunks of all selected PDFs
    Question --> detect type (definition / comparison / list / explanation)
             --> TF-IDF vector --> cosine similarity with every chunk
             --> top chunks = source passages
             --> answer shaped according to the question type
"""

import re
from collections import namedtuple
from dataclasses import dataclass, field

import numpy as np
from pypdf import PdfReader
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer
from sklearn.metrics.pairwise import linear_kernel  # cosine similarity for L2-normalised vectors

BULLET = "\u2022"

# split after . ! ?  (when a new sentence starts)  and before every bullet "• "
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[\u2022])|\s+(?=\u2022\s)")
DEFINITION_CUES = re.compile(
    r"\b(is a|is an|is the|are the|are a|refers to|is defined as|defined as|"
    r"means|can be defined|is called|known as|consists of)\b", re.IGNORECASE)
BULLET_LINE = re.compile(
    r"^\s*(?:[\u2022\u25cf\u25aa\u25e6\u25a0\u2023\u2043\u00b7\u00a7\u00d8\u00fc\u27a2\u25ba\u2713\u2714*\-\u2013\u2014"
    r"\x00-\x1f\x7f-\x9f\uf000-\uf0ff]|\d{1,2}[.)])\s+(\S.*)$")   # also catches odd bullet glyphs

# words in a question that carry no topical meaning
QUESTION_WORDS = {"what", "which", "who", "whom", "whose", "when", "where", "why", "how", "explain",
                  "define", "describe", "tell", "give", "list", "does", "do", "mean", "meaning",
                  "difference", "differences", "differentiate", "distinguish", "compare",
                  "comparison", "versus", "vs", "enumerate", "mention", "state", "name", "work", "works"}

QTYPE_LABELS = {"definition": "Definition", "comparison": "Comparison", "list": "List",
                "explanation": "Explanation", "general": "Answer"}

LIST_NOUNS = (r"(?:advantages?|disadvantages?|benefits?|drawbacks?|merits?|demerits?|types|kinds|"
              r"categories|classification|features?|characteristics?|components|steps|stages|phases|"
              r"functions|goals|examples|conditions|applications|properties|principles|techniques|"
              r"methods|layers|services|issues|limitations)")


class PDFExtractionError(Exception):
    """Raised when a PDF cannot be read or has no extractable text."""


# ----------------------------------------------------------------------------
# Data containers
# ----------------------------------------------------------------------------
@dataclass
class Chunk:
    id: int
    doc_id: int
    doc_name: str
    page: int
    start: int                      # index of the first sentence inside the page's sentence list
    text: str
    sentences: list = field(default_factory=list)


@dataclass
class Passage:
    doc_id: int
    doc_name: str
    page: int
    score: float
    text: str
    terms: list


@dataclass
class Element:
    """One piece of an answer (a sentence, a list item ...) with its exact source."""
    text: str          # what is shown
    hl: str            # sentence text used to highlight it inside the PDF
    doc_id: int
    doc_name: str
    page: int


@dataclass
class QAResult:
    found: bool = False
    qtype: str = "general"
    confidence: float = 0.0
    passages: list = field(default_factory=list)
    sentences: list = field(default_factory=list)   # definition / explanation / general
    intro: object = None                            # list: heading sentence
    items: list = field(default_factory=list)       # list: bullet items
    columns: list = field(default_factory=list)     # comparison: [{"title":..., "items":[Element]}]
    direct: list = field(default_factory=list)      # comparison: sentences mentioning both
    terms: list = field(default_factory=list)

    @property
    def label(self):
        return QTYPE_LABELS.get(self.qtype, "Answer")


Cand = namedtuple("Cand", "score doc_id page idx sent")


# ----------------------------------------------------------------------------
# Text utilities
# ----------------------------------------------------------------------------
def _mark_bullets(text: str) -> str:
    """Normalise bullet / numbered lines to '• item', each starting its own paragraph."""
    out = []
    for line in text.split("\n"):
        m = BULLET_LINE.match(line)
        out.append(f"\n{BULLET} {m.group(1).strip()}" if m else line)
    return "\n".join(out)


def _mark_headings(text: str) -> str:
    """Short lines without end punctuation are headings: give them a full stop so they
    become their own sentence instead of gluing onto the next one."""
    lines = text.split("\n")
    out = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if (stripped and len(stripped) < 70 and len(stripped.split()) <= 10
                and not re.search(r"[.!?,;:]$", stripped) and not stripped.startswith(BULLET)
                and nxt[:1].isupper()):
            line = stripped + "."
        out.append(line)
    return "\n".join(out)


def clean_text(text: str) -> str:
    """Repair common PDF-extraction artefacts."""
    text = text.replace("\u00ad", "")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = _mark_bullets(text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)
    text = _mark_headings(text)
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def split_sentences(text: str) -> list:
    parts = SENTENCE_SPLIT.split(text.replace("\n", " "))
    return [p.strip() for p in parts if len(p.strip()) > 2]


def plain(sentence: str) -> str:
    """Sentence without its leading bullet."""
    return sentence.lstrip(BULLET + " ").strip()


def tokenize_query(question: str) -> list:
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-]+", question.lower())
    return [w for w in words if w not in ENGLISH_STOP_WORDS and w not in QUESTION_WORDS]


# ----------------------------------------------------------------------------
# Question type detection
# ----------------------------------------------------------------------------
def detect_question_type(question: str) -> str:
    ql = question.lower().strip()
    if (re.search(r"\b(differences?|differentiate|distinguish|compare|comparison|versus|vs)\b", ql)
            or re.search(r"\bdifferent\s+(from|than)\b", ql)):
        return "comparison"
    if re.search(r"\b" + LIST_NOUNS + r"\b", ql) or re.match(r"\s*(list|enumerate|name|mention|state)\b", ql):
        return "list"
    if re.match(r"\s*(what\s+(is|are|was|were)|what's|define|definition|meaning\s+of|"
                r"what\s+do\s+you\s+mean|who\s+(is|was)|explain\s+what)\b", ql):
        return "definition"
    if re.match(r"\s*(how|why|explain|describe|discuss|elaborate|when)\b", ql):
        return "explanation"
    return "general"


_LEAD = re.compile(r"^(?:what\s+is|what\s+are|what's|explain|define|describe|differentiate|"
                   r"distinguish|compare|difference\s+between)\s+", re.I)
_TAIL = re.compile(r"\s+(?:in|with|using|for|used\s+in|of)\s+.*$", re.I)
_ARTICLE = re.compile(r"^(?:a|an|the)\s+", re.I)

_COMPARE_PATTERNS = [
    r"(?:differences?|distinction)\s+(?:between|among|of)\s+(.+?)\s+(?:and|&|vs\.?|versus|with)\s+(.+)",
    r"(?:differentiate|distinguish)\s+(?:between\s+)?(.+?)\s+(?:and|from|&)\s+(.+)",
    r"compare\s+(.+?)\s+(?:and|with|to|vs\.?|versus|&)\s+(.+)",
    r"(.+?)\s+(?:vs\.?|versus)\s+(.+)",
    r"(.+?)\s+(?:and|or)\s+(.+?)\s+(?:differences?|comparison)",
    r"(?:how\s+(?:is|are|does|do)\s+)?(.+?)\s+(?:differ|different)\s+(?:from|than)\s+(.+)",
]


def _clean_entity(s: str) -> str:
    s = s.strip(" ?.!,;:\"'")
    s = _LEAD.sub("", s)
    s = _TAIL.sub("", s)
    s = _ARTICLE.sub("", s)
    return s.strip()


def extract_comparison_terms(question: str):
    """'difference between process and thread' -> ('process', 'thread');  None if not found."""
    q = re.sub(r"[?!.]+$", "", question.strip())
    for pat in _COMPARE_PATTERNS:
        m = re.search(pat, q, re.I)
        if m:
            a, b = _clean_entity(m.group(1)), _clean_entity(m.group(2))
            if a and b and a.lower() != b.lower():
                return a, b
    return None


def entity_stems(entity: str) -> list:
    words = [w for w in re.findall(r"[a-z0-9]+", entity.lower())]
    keep = [w for w in words if w not in ENGLISH_STOP_WORDS] or words
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in keep]


def mentions(lowered: str, stems: list) -> bool:
    return bool(stems) and all(re.search(r"\b" + re.escape(s), lowered) for s in stems)


_ENUM = re.compile(r"(?:\b(?:are|include|includes|including|consist of|consists of|comprise|comprises|namely)\b|:)\s+(.+?)\.?$", re.I)


def split_enumeration(tail: str) -> list:
    """'mutual exclusion, hold and wait, no preemption and circular wait' -> 4 items."""
    tail = tail.strip().rstrip(".;")
    parts = [p.strip() for p in re.split(r",\s*(?:(?:and|or)\s+)?|;\s*", tail) if p.strip()]
    if len(parts) >= 2:
        last = re.split(r"\s+(?:and|or)\s+", parts[-1], maxsplit=1)
        parts = parts[:-1] + [p for p in last if p]
    elif len(parts) == 1:
        parts = [p for p in re.split(r"\s+(?:and|or)\s+", parts[0], maxsplit=1) if p]
    if not (2 <= len(parts) <= 12) or any(len(p.split()) > 8 for p in parts):
        return []
    return [p if any(c.isupper() for c in p) else p[:1].upper() + p[1:] for p in parts]


# ----------------------------------------------------------------------------
# PDF reading
# ----------------------------------------------------------------------------
def extract_pages(path: str):
    """Return ([(page_number, cleaned_text), ...], total_page_count)."""
    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                raise PDFExtractionError("This PDF is password-protected.")
        pages = []
        for i, page in enumerate(reader.pages, start=1):
            cleaned = clean_text(page.extract_text() or "")
            if cleaned:
                pages.append((i, cleaned))
        total = len(reader.pages)
    except PDFExtractionError:
        raise
    except Exception as exc:
        raise PDFExtractionError(f"Could not read the PDF: {exc}")
    if not pages:
        raise PDFExtractionError("No text found. The PDF may be a scanned image (needs OCR).")
    return pages, total


class PDFDocument:
    """One uploaded PDF: its cleaned pages and the sentences of every page."""

    def __init__(self, doc_id: int, path: str, filename: str):
        self.doc_id, self.path, self.filename = doc_id, path, filename
        self.pages, self.total_pages = extract_pages(path)
        self.sentences = {n: split_sentences(t) for n, t in self.pages}
        self.word_count = sum(len(t.split()) for _, t in self.pages)


def build_chunks(doc: PDFDocument, first_id: int = 0, window: int = 4, stride: int = 2) -> list:
    """Slide a window of `window` sentences (step `stride`) over each page; overlap keeps
    answers that straddle a boundary findable."""
    chunks = []
    for page_no, _ in doc.pages:
        sentences = doc.sentences[page_no]
        for start in range(0, len(sentences), stride):
            group = sentences[start:start + window]
            body = " ".join(group)
            if len(body) < 25:
                continue
            chunks.append(Chunk(first_id + len(chunks), doc.doc_id, doc.filename, page_no, start, body, group))
            if start + window >= len(sentences):
                break
    return chunks


# ----------------------------------------------------------------------------
# The search engine (works over one OR many PDFs)
# ----------------------------------------------------------------------------
class SearchIndex:
    def __init__(self, documents: list):
        if not documents:
            raise PDFExtractionError("No documents selected.")
        self.docs = {d.doc_id: d for d in documents}
        self.chunks = []
        for d in documents:
            self.chunks += build_chunks(d, first_id=len(self.chunks))
        if not self.chunks:
            raise PDFExtractionError("The PDF text was too short to index.")
        self.vectorizer = TfidfVectorizer(
            stop_words="english", ngram_range=(1, 2), sublinear_tf=True, lowercase=True,
            token_pattern=r"(?u)\b[A-Za-z0-9][A-Za-z0-9\-]+\b")
        self.matrix = self.vectorizer.fit_transform(c.text for c in self.chunks)

    @property
    def stats(self) -> dict:
        return {"documents": len(self.docs), "chunks": len(self.chunks),
                "vocabulary": len(self.vectorizer.vocabulary_)}

    def _el(self, doc_id, page, text, hl=None):
        return Element(text, hl or text, doc_id, self.docs[doc_id].filename, page)

    # ------------------------------------------------------------------ ask
    def ask(self, question: str, top_k: int = 3, min_score: float = 0.05) -> QAResult:
        question = question.strip()
        qtype = detect_question_type(question)
        terms = tokenize_query(question)
        q_vec = self.vectorizer.transform([question])
        if q_vec.nnz == 0:
            return QAResult(False, qtype, terms=terms)

        scores = linear_kernel(q_vec, self.matrix).ravel()
        ranked = np.argsort(scores)[::-1]
        passages = []
        for idx in ranked[:top_k]:
            if scores[idx] < min_score:
                break
            c = self.chunks[idx]
            passages.append(Passage(c.doc_id, c.doc_name, c.page, float(scores[idx]), c.text, terms))
        if not passages:
            return QAResult(False, qtype, terms=terms)

        pool = [int(i) for i in ranked[:max(top_k, 4)] if scores[i] >= min_score]

        result = None
        if qtype == "comparison":
            pair = extract_comparison_terms(question)
            if pair:
                terms = list(dict.fromkeys(terms + [w for e in pair for w in tokenize_query(e)]))
                result = self._answer_comparison(pair, pool, q_vec)
        elif qtype == "list":
            result = self._answer_list(pool, q_vec, terms)
        if result is None:
            if qtype in ("comparison", "list"):
                qtype = "definition" if qtype == "comparison" else "general"
            result = self._answer_sentences(pool, q_vec, terms, qtype)
        if result is None:
            return QAResult(False, qtype, terms=terms)

        result.found, result.confidence = True, passages[0].score
        result.passages, result.terms = passages, terms
        for p in passages:
            p.terms = terms
        return result

    # ------------------------------------------------------- sentence scoring
    def _score_sentences(self, pool, q_vec, terms, wants_definition=False, penalize_short=False):
        cands, seen = [], set()
        for idx in pool:
            chunk = self.chunks[idx]
            sims = linear_kernel(q_vec, self.vectorizer.transform(chunk.sentences)).ravel()
            for pos, (sent, sim) in enumerate(zip(chunk.sentences, sims)):
                key = (chunk.doc_id, chunk.page, chunk.start + pos)
                if key in seen:
                    continue
                seen.add(key)
                low = sent.lower()
                hits = sum(1 for t in terms if t in low)
                score = float(sim) + 0.05 * hits
                if wants_definition and hits and DEFINITION_CUES.search(sent):
                    score += 0.25
                if penalize_short and len(sent.split()) < 5:      # headings / one-word bullets
                    score *= 0.5
                cands.append(Cand(score, chunk.doc_id, chunk.page, chunk.start + pos, sent))
        cands.sort(key=lambda c: c.score, reverse=True)
        return cands

    # ------------------------------------------ definition / explanation / general
    def _answer_sentences(self, pool, q_vec, terms, qtype):
        cands = self._score_sentences(pool, q_vec, terms, wants_definition=(qtype == "definition"), penalize_short=True)
        if not cands:
            return None
        best = cands[0]
        extra = 4 if qtype == "explanation" else 3
        keep = [best] + [c for c in cands[1:extra]
                         if c.score >= 0.6 * best.score and len(c.sent.split()) >= 5
                         and any(t in c.sent.lower() for t in terms)]
        if qtype == "definition" and DEFINITION_CUES.search(best.sent):   # add the explaining follow-up
            sents = self.docs[best.doc_id].sentences[best.page]
            nxt = best.idx + 1
            if nxt < len(sents) and re.match(r"(It|This|These|They|Its|Such|Here)\b", sents[nxt]) \
                    and not any(k.idx == nxt and k.page == best.page and k.doc_id == best.doc_id for k in keep):
                keep.append(Cand(0, best.doc_id, best.page, nxt, sents[nxt]))
        keep.sort(key=lambda c: (c.doc_id, c.page, c.idx))
        return QAResult(qtype=qtype, sentences=[self._el(c.doc_id, c.page, plain(c.sent)) for c in keep])

    # ------------------------------------------------------------------ list
    def _answer_list(self, pool, q_vec, terms):
        cands = self._score_sentences(pool, q_vec, terms)
        if not cands:
            return None
        best = cands[0]
        doc = self.docs[best.doc_id]
        sents = doc.sentences[best.page]
        i = best.idx
        is_b = lambda k: 0 <= k < len(sents) and sents[k].startswith(BULLET)

        # 1) real bullets in the PDF (anchor is the heading, or one of the bullets)
        run = None
        if is_b(i):
            s = i
            while is_b(s - 1):
                s -= 1
            e = i
            while is_b(e + 1):
                e += 1
            run = (s, e, s - 1 if s - 1 >= 0 else None)
        elif is_b(i + 1):
            e = i + 1
            while is_b(e + 1):
                e += 1
            run = (i + 1, e, i)
        if run and run[1] > run[0] - 1:
            s, e, intro_idx = run
            items = [self._el(doc.doc_id, best.page, plain(sents[k])) for k in range(s, min(e, s + 11) + 1)]
            intro = self._el(doc.doc_id, best.page, plain(sents[intro_idx])) if intro_idx is not None else None
            if len(items) >= 1:
                return QAResult(qtype="list", intro=intro, items=items)

        # 2) an enumeration inside one sentence: "... are A, B and C."
        m = _ENUM.search(best.sent)
        if m:
            parts = split_enumeration(m.group(1))
            if parts:
                sentence = plain(best.sent)
                return QAResult(qtype="list",
                                intro=self._el(doc.doc_id, best.page, sentence),
                                items=[self._el(doc.doc_id, best.page, p, hl=sentence) for p in parts])

        # 3) fall back: the most relevant sentences as bullet points
        top = [c for c in cands[:5] if c.score >= 0.4 * best.score][:5]
        if len(top) < 2:
            return None
        top.sort(key=lambda c: (c.doc_id, c.page, c.idx))
        return QAResult(qtype="list", items=[self._el(c.doc_id, c.page, plain(c.sent)) for c in top])

    # ------------------------------------------------------------ comparison
    def _answer_comparison(self, pair, pool, q_vec):
        a, b = pair
        va, vb = self.vectorizer.transform([a]), self.vectorizer.transform([b])
        idxs = list(pool)
        for v in (va, vb):
            if v.nnz:
                sc = linear_kernel(v, self.matrix).ravel()
                idxs += [int(i) for i in np.argsort(sc)[::-1][:5] if sc[i] > 0]
        idxs = list(dict.fromkeys(idxs))
        sa, sb = entity_stems(a), entity_stems(b)

        rows, seen = [], set()
        for idx in idxs:
            chunk = self.chunks[idx]
            M = self.vectorizer.transform(chunk.sentences)
            zero = np.zeros(len(chunk.sentences))
            qa = linear_kernel(va, M).ravel() if va.nnz else zero
            qb = linear_kernel(vb, M).ravel() if vb.nnz else zero
            qq = linear_kernel(q_vec, M).ravel()
            for pos, sent in enumerate(chunk.sentences):
                key = (chunk.doc_id, chunk.page, chunk.start + pos)
                if key in seen:
                    continue
                seen.add(key)
                low = sent.lower()
                ma, mb = mentions(low, sa), mentions(low, sb)
                if not (ma or mb):
                    continue
                bonus = 0.25 if DEFINITION_CUES.search(sent) else 0.0
                rows.append({"key": key, "sent": sent, "ma": ma, "mb": mb,
                             "sa": float(qa[pos]) + bonus, "sb": float(qb[pos]) + bonus, "sq": float(qq[pos])})

        def pick(side, other):
            mine = [r for r in rows if r["m" + side] and not r["m" + other]] or [r for r in rows if r["m" + side]]
            mine.sort(key=lambda r: r["s" + side], reverse=True)
            top = [r for r in mine[:3] if r["s" + side] >= 0.5 * mine[0]["s" + side]] if mine else []
            if top and DEFINITION_CUES.search(mine[0]["sent"]):          # add "It includes ..." follow-up
                d_id, pg, ix = mine[0]["key"]
                sents = self.docs[d_id].sentences[pg]
                if ix + 1 < len(sents) and re.match(r"(It|This|These|They|Its|Such)\b", sents[ix + 1]) \
                        and all(r["key"] != (d_id, pg, ix + 1) for r in top):
                    top.append({"key": (d_id, pg, ix + 1), "sent": sents[ix + 1]})
            top.sort(key=lambda r: r["key"])
            return [self._el(r["key"][0], r["key"][1], plain(r["sent"])) for r in top]

        both = sorted([r for r in rows if r["ma"] and r["mb"] and not r["sent"].startswith(BULLET) and len(r["sent"].split()) >= 6],
                      key=lambda r: r["sq"], reverse=True)[:2]
        col_a, col_b = pick("a", "b"), pick("b", "a")
        if not col_a and not col_b:
            return None
        title = lambda s: s[:1].upper() + s[1:]
        direct = [self._el(r["key"][0], r["key"][1], plain(r["sent"])) for r in sorted(both, key=lambda r: r["key"])]
        return QAResult(qtype="comparison",
                        columns=[{"title": title(a), "items": col_a}, {"title": title(b), "items": col_b}],
                        direct=direct)
