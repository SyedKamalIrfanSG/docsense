"""
quiz_engine.py
--------------
Builds quizzes (and "try asking" suggestions) from the text of uploaded documents.
No AI service: it finds definitions, lists and key terms with simple language rules and
TF-IDF-style word rarity, then creates multiple-choice questions with distractors taken
from the SAME documents.

Question types
    term     "Which term matches this description?"        (description -> term)
    meaning  "Which statement best describes <term>?"      (term -> description)
    blank    "... the _____ manages memory ..."            (fill in the blank)
    list     "Which of these belongs to <list heading>?"   (items of bullet lists / enumerations)
    tf       "True or false: ..."                          (true or a sentence with a swapped term)
"""
import math
import random
import re
from collections import Counter, namedtuple

from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

from qa_engine import BULLET, SUBJECT_CUE, _ENUM, plain, split_enumeration

Sent = namedtuple("Sent", "doc_id doc_name page idx text")

TYPE_LABELS = {"term": "Term", "meaning": "Meaning", "blank": "Fill in the blank",
               "list": "List", "tf": "True or false"}

# words that are poor choices for a blank / distractor (verbs, adjectives, fillers)
GENERIC = set("""
also called known used using uses make makes made allows allow allowed provides provide provided includes include including included
stores stored store manages manage managed based refers refer given gives give takes take taken keeps keep moves move moving become becomes
runs run running selects select selected executes execute executed several various different important common simple basic main large
small fast slow faster slower cheaper higher lower highest lowest best better good great such each every other another within between among
through during without while whether often usually mostly mainly only just very more most less least many much some any both either neither
makes making needs need needed gets get getting goes going comes come coming works work working happens happen happening
represented represents represent contains contain contained consists consist divides divide divided holds hold waits wait blocked
loaded loading saving saved loads shares share sharing creates create creating switching switches describes describe shows show
forwards forward connects connect sends send transmitted transmit received receive governs governs controls control monitors monitor
""".split())
PRONOUN_START = re.compile(r"^(it|this|that|these|those|they|its|their|such|here|there|however|also|thus|therefore|moreover|hence|then|so|but|and|or|while|although)\b", re.I)
WORD = re.compile(r"[A-Za-z][A-Za-z\-]{2,}")


def _words(s):
    return s.split()


def _cap(s):
    return s[:1].upper() + s[1:]


def _stem(w):
    w = w.lower()
    for suf in ("ing", "es", "s", "ed"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[:-len(suf)]
    return w


# ----------------------------------------------------------------------------
# Reading the documents
# ----------------------------------------------------------------------------
def parse_definition(text):
    """'A kernel is the core component of ...' -> ('kernel', 'the core component of ...') or None."""
    m = SUBJECT_CUE.search(text)
    if not m:
        return None
    subj = text[:m.start()].strip(" ,:;")
    subj = re.sub(r"^(?:a|an|the)\s+", "", subj, flags=re.I)
    if (not (1 <= len(subj.split()) <= 4) or PRONOUN_START.match(subj) or re.search(r"[,;:\d]", subj)
            or re.search(r"\b(and|or|of)\b", subj, re.I)):
        return None
    if all(w.lower() in ENGLISH_STOP_WORDS for w in re.findall(r"[A-Za-z]+", subj)):
        return None
    if subj.lower().split()[0] in GENERIC:
        return None
    rest = text[m.end():].strip()
    first = rest.split()[0].lower() if rest else ""
    if len(rest.split()) < 4 or first.endswith("ing") or first in ("not", "also", "very", "only", "often"):
        return None
    term = subj if (subj[1:2].isupper() or subj.isupper()) else subj[:1].lower() + subj[1:]
    return term, rest


class Material:
    """Everything the generators need: sentences, definitions, lists, term pool."""

    def __init__(self, docs):
        self.sentences, self.runs, self.defs = [], [], []
        for d in docs:
            for page, sents in d.sentences.items():
                i = 0
                while i < len(sents):
                    s = sents[i]
                    if s.startswith(BULLET):
                        j = i
                        while j + 1 < len(sents) and sents[j + 1].startswith(BULLET):
                            j += 1
                        intro = sents[i - 1] if i > 0 and not sents[i - 1].startswith(BULLET) else None
                        self.runs.append({"doc": d, "page": page, "intro": intro,
                                          "items": [plain(sents[k]) for k in range(i, j + 1)]})
                        i = j + 1
                        continue
                    sent = Sent(d.doc_id, d.filename, page, i, s)
                    self.sentences.append(sent)
                    parsed = parse_definition(s)
                    if parsed:
                        self.defs.append({"term": parsed[0], "rest": parsed[1], "sent": sent})
                    i += 1

        # word rarity (sentence level) used to find "key" words
        df = Counter()
        for s in self.sentences:
            df.update({w.lower() for w in WORD.findall(s.text)})
        n = max(len(self.sentences), 1)
        self.idf = {w: math.log((n + 1) / (c + 1)) + 1 for w, c in df.items()}
        self.df = df
        self.def_words = {w.lower() for d in self.defs for w in WORD.findall(d["term"])}
        self.pool = self._concept_pool()

    def _concept_pool(self):
        """Real concept terms of the documents: defined terms, acronyms and frequent topic words.
        Used for blanks and for wrong options, so nonsense words never appear as choices."""
        pool = {}
        for d in self.defs:
            pool[d["term"].lower()] = d["term"]
        acr = Counter()
        for s in self.sentences:
            acr.update(re.findall(r"\b[A-Z]{2,6}\b", s.text))
        for a in acr:
            pool[a.lower()] = a
        for w, c in self.df.items():
            if (c >= 3 and len(w) >= 5 and w not in ENGLISH_STOP_WORDS and w not in GENERIC and not w.endswith("ly")
                    and not w.endswith("ing") and self.idf.get(w, 0) >= 1.2 and w.isalpha()
                    and not (w.endswith("s") and not w.endswith("ss") and w[:-1] in self.df)):
                pool.setdefault(w, w)
        return pool

    # -- list groups: bullet runs and "...are A, B and C." sentences
    def list_groups(self):
        groups = []
        for r in self.runs:
            if not r["intro"]:
                continue
            title = r["intro"].rstrip(":. ").strip()
            items = []
            for it in r["items"]:
                label = it.split(":")[0].strip() if ":" in it[:60] else it.rstrip(". ")
                if 1 <= len(label.split()) <= 8:
                    items.append({"label": _cap(label), "full": it})
            if len(items) >= 3 and len(title.split()) >= 2:
                groups.append({"title": title, "items": items, "doc": r["doc"], "page": r["page"],
                               "hl": r["intro"], "kind": "bullets"})
        for s in self.sentences:
            m = _ENUM.search(s.text)
            if not m:
                continue
            parts = split_enumeration(m.group(1))
            topic = re.sub(r"^(?:the|a|an)\s+", "", s.text[:m.start()].strip(" ,:;"), flags=re.I)
            if (len(parts) >= 3 and 2 <= len(topic.split()) <= 9
                    and re.search(r"\b(conditions|goals|types|kinds|steps|stages|phases|layers|components|features|"
                                  r"advantages|disadvantages|examples|functions|principles|methods|services|properties)\b", topic, re.I)):
                groups.append({"title": topic, "items": [{"label": p, "full": s.text} for p in parts],
                               "doc_id": s.doc_id, "doc_name": s.doc_name, "page": s.page, "hl": s.text, "kind": "sentence"})
        return groups

    # -- concept terms found in a sentence, best first (multi-word defined terms win over their parts)
    def key_terms(self, sent_text):
        found = {}
        low = sent_text.lower()
        multi = [k for k in self.pool if (" " in k) and re.search(r"\b" + re.escape(k) + r"(?:es|s)?\b", low)]
        covered = {w for k in multi for w in k.split()}
        for k in multi:
            found[k] = 8.0 + len(k.split())
        for k in self.pool:
            if " " in k or k in covered:
                continue
            if re.search(r"\b" + re.escape(k) + r"(?:es|s)?\b", low):
                score = self.idf.get(k, 1.5) + (1.2 if k in self.def_words else 0) + (0.8 if self.pool[k].isupper() else 0)
                found[k] = score
        return sorted(found.items(), key=lambda kv: kv[1], reverse=True)


# ----------------------------------------------------------------------------
# Question generators
# ----------------------------------------------------------------------------
def _source(sent_or_doc, page=None, hl=""):
    if isinstance(sent_or_doc, Sent):
        return {"doc_id": sent_or_doc.doc_id, "doc_name": sent_or_doc.doc_name, "page": sent_or_doc.page, "hl": plain(sent_or_doc.text)}
    return {"doc_id": sent_or_doc.doc_id, "doc_name": sent_or_doc.filename, "page": page, "hl": hl}


def _trim(text, n):
    w = text.rstrip(". ").split()
    return " ".join(w[:n]) + (" …" if len(w) > n else "")


def _mask(text, term):
    pat = r"\b" + r"\W+".join(re.escape(p) for p in term.split()) + r"\w*"
    return re.sub(pat, "_____", text, flags=re.I)


def _shape(term):
    return ("acro" if term.isupper() and len(term) <= 6 else "multi" if " " in term else "word")


class QuizBuilder:
    def __init__(self, docs, seed=None):
        self.rng = random.Random(seed)
        self.m = Material(docs)

    def _distractors(self, answer, avoid_text, k=3):
        """Wrong options: real concept terms of the same kind (acronym / single word / phrase)."""
        a = answer.lower()
        sh = _shape(answer)
        low = avoid_text.lower()
        cands = []
        for key, shown in self.m.pool.items():
            if key == a or _stem(key) == _stem(a) or a in key or key in a or re.search(r"\b" + re.escape(key) + r"\b", low):
                continue
            if _shape(shown) != sh:
                continue
            cands.append((abs(len(key) - len(a)) + self.rng.random() * 4, shown))
        cands.sort()
        out = []
        for _, shown in cands:
            if shown.lower() not in {o.lower() for o in out}:
                out.append(shown)
            if len(out) == k:
                break
        return out if len(out) == k else None

    @staticmethod
    def _plural(term):
        t = term.lower()
        if t.endswith(("s", "x", "z", "ch", "sh")):
            return term + "es"
        if t.endswith("y") and len(t) > 2 and t[-2] not in "aeiou":
            return term[:-1] + "ies"
        return term + "s"

    @staticmethod
    def _fmt(term, initial=False, suffix=""):
        """Show a term the way it would appear in the sentence (acronym / sentence start / plural)."""
        if term.isupper() and len(term) <= 6:
            return term
        t = QuizBuilder._plural(term) if suffix else term
        return t[:1].upper() + t[1:] if initial else (t[:1].lower() + t[1:] if not t[:2].isupper() else t)

    @staticmethod
    def _neutral_article(prefix):
        """'... core component of an' -> '... core component of a(n)' so the article does not give the answer away."""
        return re.sub(r"\b(an?)\s*$", lambda m: ("A(n) " if m.group(1)[0].isupper() else "a(n) "), prefix, flags=re.I)

    @staticmethod
    def _article(prefix, word):
        """'... of an' + 'computer' -> '... of a' (keeps a / an correct after a word swap)."""
        m = re.search(r"\b(an?)\s*$", prefix, re.I)
        if not m or not word:
            return prefix
        art = "an" if word[0].lower() in "aeiou" else "a"
        art = art.capitalize() if m.group(1)[0].isupper() else art
        return prefix[:m.start(1)] + art + " "

    def _finish(self, qtype, prompt, correct, wrong, explain, source, topic):
        options = [correct] + list(wrong)
        self.rng.shuffle(options)
        return {"type": qtype, "type_label": TYPE_LABELS[qtype], "prompt": prompt, "options": options,
                "answer": options.index(correct), "explain": explain, "source": source, "topic": topic.lower()}

    # ----- term: description -> term
    def gen_term(self):
        out = []
        terms = [d["term"] for d in self.m.defs]
        for d in self.m.defs:
            term, rest = d["term"], d["rest"]
            others = [t for t in terms if t.lower() != term.lower() and _stem(t) != _stem(term)
                      and t.lower() not in term.lower() and term.lower() not in t.lower()]
            if len(others) < 3:
                continue
            same = [t for t in others if len(t.split()) == len(term.split())] or others
            pick = self.rng.sample(same, 3) if len(same) >= 3 else same + self.rng.sample([o for o in others if o not in same], 3 - len(same))
            desc = _mask(_trim(rest, 38), term)
            out.append(self._finish("term", f"Which term is being described?\n“{_cap(desc)}.”", _cap(term), [_cap(p) for p in pick],
                                    f"“{plain(d['sent'].text)}”", _source(d["sent"]), term))
        return out

    # ----- meaning: term -> description
    def gen_meaning(self):
        out = []
        short = [d for d in self.m.defs if len(d["rest"].rstrip(". ").split()) <= 24]
        for d in short:
            others = [o for o in short if o is not d and _stem(o["term"]) != _stem(d["term"])]
            if len(others) < 3:
                continue
            pick = self.rng.sample(others, 3)
            opts = [_cap(x["rest"].rstrip(". ")) + "." for x in [d] + pick]
            if len(set(opts)) < 4:
                continue
            q = self._finish("meaning", f"Which statement best describes “{_cap(d['term'])}”?", opts[0], opts[1:],
                             f"“{plain(d['sent'].text)}”", _source(d["sent"]), d["term"])
            out.append(q)
        return out

    # ----- fill in the blank
    def _good_sentence(self, s):
        t = plain(s.text)
        n = len(t.split())
        return (8 <= n <= 32 and not PRONOUN_START.match(t) and not t.endswith(":") and not re.search(r"\b(figure|table|fig\.)\b", t, re.I)
                and sum(c.isdigit() for c in t) <= 4)

    def _blank_candidates(self):
        for s in self.m.sentences:
            if not self._good_sentence(s):
                continue
            kt = self.m.key_terms(plain(s.text))
            if kt:
                yield s, kt[0][0]

    def _locate(self, text, term):
        m = re.search(r"\b" + re.escape(term) + r"(es|s)?\b", text, re.I)
        return (m, m.group(1) or "") if m else (None, "")

    def gen_blank(self):
        out = []
        for s, term in self._blank_candidates():
            text = plain(s.text)
            m, suffix = self._locate(text, term)
            if not m:
                continue
            wrong = self._distractors(term, text)
            if not wrong:
                continue
            answer = m.group(0)
            initial = m.start() == 0
            fixed_stem = self._neutral_article(text[:m.start()]) + "_____" + text[m.end():]
            out.append(self._finish("blank", f"Fill in the blank:\n“{fixed_stem}”", answer,
                                    [self._fmt(w, initial, suffix) for w in wrong], f"“{text}”", _source(s), term))
        return out

    # ----- list membership
    def gen_list(self):
        out = []
        groups = self.m.list_groups()
        for g in groups:
            other_items = [it for o in groups if o is not g and o["title"] != g["title"] for it in o["items"]]
            labels_here = {i["label"].lower() for i in g["items"]}
            others = [it for it in other_items if it["label"].lower() not in labels_here]
            if len(others) < 3:
                continue
            for item in self.rng.sample(g["items"], min(2, len(g["items"]))):
                near = sorted(others, key=lambda it: abs(len(it["label"]) - len(item["label"])) + self.rng.random() * 8)
                wrong, seen = [], set()
                for it in near:
                    if it["label"].lower() not in seen:
                        seen.add(it["label"].lower()); wrong.append(it["label"])
                    if len(wrong) == 3:
                        break
                if len(wrong) < 3:
                    continue
                if g["kind"] == "bullets":
                    src = _source(g["doc"], g["page"], g["hl"])
                    expl = f"From the list “{g['title']}”: " + "; ".join(i["label"] for i in g["items"]) + "."
                else:
                    src = {"doc_id": g["doc_id"], "doc_name": g["doc_name"], "page": g["page"], "hl": g["hl"]}
                    expl = f"“{g['hl']}”"
                out.append(self._finish("list", f"Which of the following belongs to “{_cap(g['title'])}”?",
                                        item["label"], wrong, expl, src, "list:" + g["title"]))
        return out

    # ----- true / false
    def gen_tf(self):
        out = []
        for s, term in self._blank_candidates():
            text = plain(s.text)
            m, suffix = self._locate(text, term)
            if not m:
                continue
            make_false = self.rng.random() < 0.5
            if make_false:
                wrong = self._distractors(term, text, k=1)
                if not wrong:
                    continue
                new = self._fmt(wrong[0], m.start() == 0, suffix)
                statement = self._article(text[:m.start()], new) + new + text[m.end():]
            else:
                statement = text
            out.append({"type": "tf", "type_label": TYPE_LABELS["tf"], "prompt": f"True or false?\n“{statement}”",
                        "options": ["True", "False"], "answer": 1 if make_false else 0,
                        "explain": (f"False. The document says: “{text}”" if make_false else f"True. “{text}”"),
                        "source": _source(s), "topic": "tf:" + text.lower()})
        return out


# ----------------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------------
ALL_TYPES = ["term", "meaning", "blank", "list", "tf"]


def build_quiz(docs, count=10, types=None, seed=None):
    """Return (questions, note).  `note` explains when fewer questions than asked could be made."""
    types = [t for t in (types or ALL_TYPES) if t in ALL_TYPES] or ALL_TYPES
    qb = QuizBuilder(docs, seed)
    gens = {"term": qb.gen_term, "meaning": qb.gen_meaning, "blank": qb.gen_blank, "list": qb.gen_list, "tf": qb.gen_tf}
    pools = {t: gens[t]() for t in types}
    for p in pools.values():
        qb.rng.shuffle(p)

    chosen, used_src, used_terms = [], set(), set()
    weights = {"tf": 0.5}                       # true/false is easier, so use it a bit less
    rounds = 0
    while len(chosen) < count and any(pools.values()) and rounds < 400:
        rounds += 1
        for t in types:
            if len(chosen) >= count:
                break
            if t in weights and rounds % 2 == 0:
                continue
            while pools[t]:
                q = pools[t].pop()
                key = (q["source"]["doc_id"], q["source"]["page"], q["source"]["hl"])
                topic = q["topic"]
                if key in used_src or topic in used_terms:
                    continue
                used_src.add(key); used_terms.add(topic)
                chosen.append(q)
                break
    qb.rng.shuffle(chosen)
    for i, q in enumerate(chosen):
        q["id"] = i
        q.pop("topic", None)
    note = ""
    if len(chosen) < count:
        note = (f"Only {len(chosen)} good question{'s' if len(chosen) != 1 else ''} could be created from the selected "
                f"document{'s' if len(docs) != 1 else ''}. Add more PDFs or choose more question types for a longer quiz.")
    return chosen, note


# ----------------------------------------------------------------------------
# "Try asking" suggestions + auto-complete for the question box
# ----------------------------------------------------------------------------
def suggestions(docs, n=6, seed=None):
    rng = random.Random(seed)
    m = Material(docs)
    qs = []
    for d in m.defs:
        art = "a " if " " not in d["term"] and d["rest"].lower().startswith(("a ", "an ")) and not d["term"].isupper() else ""
        art = ("an " if art and d["term"][0].lower() in "aeiou" else art)
        qs.append((f"What is {art}{d['term']}?", "definition"))
    for g in m.list_groups():
        t = g["title"]
        qs.append((f"What are the {t[0].lower() + t[1:]}?" if g["kind"] == "sentence" else _cap(t), "list"))
    # comparisons: two defined terms that are mentioned together in a (non-definition) sentence
    def_sents = {d["sent"].text for d in m.defs}
    pairs = []
    for sent in m.sentences:
        if sent.text in def_sents:
            continue
        here = [d["term"] for d in m.defs if re.search(r"\b" + re.escape(d["term"]) + r"(?:es|s)?\b", sent.text, re.I)]
        for x in range(len(here) - 1):
            pair = (here[x], here[x + 1])
            if pair[0].lower() != pair[1].lower() and pair not in pairs and pair[::-1] not in pairs:
                pairs.append(pair)
    rng.shuffle(pairs)
    qs += [(f"Difference between {a} and {b}", "comparison") for a, b in pairs[:4]]

    seen, uniq = set(), []
    for q, kind in qs:
        if q.lower() not in seen:
            seen.add(q.lower()); uniq.append((q, kind))
    # a varied "try asking" row: a mix of kinds
    by_kind = {}
    for q, kind in uniq:
        by_kind.setdefault(kind, []).append(q)
    for v in by_kind.values():
        rng.shuffle(v)
    picks = []
    while len(picks) < n and any(by_kind.values()):
        for kind in ("definition", "list", "comparison"):
            if by_kind.get(kind):
                picks.append(by_kind[kind].pop())
                if len(picks) == n:
                    break
    return picks, [q for q, _ in uniq][:120]
