"""
pdf_viewer.py
-------------
Renders ONE page of a PDF as a PNG and highlights the sentences that were used as the answer.

How the highlight is found
    1. pdfium gives every character of the page with its position.
    2. Characters are grouped into words; words are normalised (lower-case, letters/digits only).
    3. The answer sentence is aligned against the page words (difflib), tolerant of small differences
       such as ligatures, hyphenation or different line breaks.
    4. The words of the matched span are merged into one rectangle per text line and painted
       yellow with a "multiply" blend, exactly like a highlighter pen (the text stays readable).
"""
import io
import re
import threading
from difflib import SequenceMatcher

import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageDraw

_LOCK = threading.Lock()            # pdfium is not thread-safe
HIGHLIGHT_RGB = (255, 232, 40)


def _norm(word: str) -> str:
    return re.sub(r"[^0-9a-z]", "", word.lower())


def _page_words(textpage):
    """[(normalised_word, first_char_index, last_char_index_exclusive)] in reading order."""
    n = textpage.count_chars()
    text = textpage.get_text_range(0, n)
    if len(text) != n:              # surrogate pairs etc.: fall back to char-by-char
        text = "".join((textpage.get_text_range(i, 1) or " ")[:1] for i in range(n))
    words, start = [], None
    for i, ch in enumerate(text):
        if ch.isspace():
            if start is not None:
                words.append((start, i))
                start = None
        elif start is None:
            start = i
    if start is not None:
        words.append((start, len(text)))
    out = []
    for s, e in words:
        w = _norm(text[s:e])
        if w:
            out.append((w, s, e))
    return out


def _locate(page_tokens, target, min_cov=0.6):
    """Find where `target` (list of words) sits inside `page_tokens`.  -> (start, end) or None."""
    n = len(target)
    if n == 0 or not page_tokens:
        return None
    sm = SequenceMatcher(None, page_tokens, target, autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size > 0]
    if not blocks:
        return None
    anchor = max(blocks, key=lambda b: b.size)
    if anchor.size < min(3, n):
        return None
    diag = anchor.a - anchor.b
    tol = max(6, n // 2)
    kept = [b for b in blocks if abs((b.a - b.b) - diag) <= tol]
    matched = sum(b.size for b in kept)
    if matched / n < min_cov:
        return None
    start = min(b.a for b in kept)
    end = max(b.a + b.size for b in kept)
    return start, min(end, start + int(n * 1.6) + 5)


def _line_rects(textpage, words):
    """Union the character boxes of each word, then merge words on the same text line."""
    boxes = []
    for _, s, e in words:
        ls, bs, rs, ts = [], [], [], []
        for i in range(s, e):
            l, b, r, t = textpage.get_charbox(i)
            if r - l > 0 and t - b > 0:
                ls.append(l); bs.append(b); rs.append(r); ts.append(t)
        if ls:
            boxes.append([min(ls), min(bs), max(rs), max(ts)])
    merged = []
    for l, b, r, t in boxes:
        if merged:
            L, B, R, T = merged[-1]
            overlap = min(T, t) - max(B, b)
            if overlap > 0.5 * min(T - B, t - b) and l <= R + 12:      # same line
                merged[-1] = [min(L, l), min(B, b), max(R, r), max(T, t)]
                continue
        merged.append([l, b, r, t])
    return merged


def render_page(path: str, page_no: int, highlights=None, scale: float = 1.5):
    """Return (png_bytes, total_pages, page_used, highlighted_sentence_count)."""
    scale = max(0.8, min(float(scale), 3.0))
    with _LOCK:
        pdf = pdfium.PdfDocument(path)
        try:
            total = len(pdf)
            page_no = max(1, min(int(page_no), total))
            page = pdf[page_no - 1]
            img = page.render(scale=scale).to_pil().convert("RGB")
            hits = 0
            if highlights and page.get_rotation() == 0:
                tp = page.get_textpage()
                words = _page_words(tp)
                tokens = [w[0] for w in words]
                left, bottom, right, top = page.get_cropbox()
                layer = Image.new("RGB", img.size, "white")
                draw = ImageDraw.Draw(layer)
                for text in highlights:
                    target = [w for w in (_norm(x) for x in text.split()) if w]
                    span = _locate(tokens, target)
                    if not span:
                        continue
                    hits += 1
                    for l, b, r, t in _line_rects(tp, words[span[0]:span[1]]):
                        draw.rectangle([(l - left) * scale - 2, (top - t) * scale - 1,
                                        (r - left) * scale + 2, (top - b) * scale + 1],
                                       fill=HIGHLIGHT_RGB)
                if hits:
                    img = ImageChops.multiply(img, layer)
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=False)
            return buf.getvalue(), total, page_no, hits
        finally:
            pdf.close()
