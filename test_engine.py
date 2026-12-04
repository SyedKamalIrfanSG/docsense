"""Command-line test of the engine (no web server needed).
    python test_engine.py                       -> both sample PDFs, many question types
    python test_engine.py "Your question?" a.pdf b.pdf
"""
import sys
from qa_engine import PDFDocument, SearchIndex

if len(sys.argv) > 2:
    questions, files = [sys.argv[1]], sys.argv[2:]
else:
    files = ["sample/Operating_Systems_Unit1.pdf", "sample/Computer_Networks_Unit1.pdf"]
    questions = ["What is a kernel?", "Difference between process and thread", "monolithic kernel vs microkernel",
                 "Advantages of multithreading", "What are the conditions for deadlock?", "Types of CPU scheduling",
                 "Layers of the OSI model", "What is a router?", "How does round robin work?", "Compare paging and segmentation",
                 "Who won the world cup?"]

index = SearchIndex([PDFDocument(i + 1, f, f.split("/")[-1]) for i, f in enumerate(files)])
print(index.stats, "\n")
for q in questions:
    r = index.ask(q)
    print(f"Q: {q}   [{r.qtype}]")
    if not r.found:
        print("   (nothing relevant found)\n"); continue
    for e in r.sentences:           print(f"   - {e.text}   ({e.doc_name} p.{e.page})")
    if r.intro:                     print(f"   intro: {r.intro.text}   ({r.intro.doc_name} p.{r.intro.page})")
    for e in r.items:               print(f"   * {e.text}")
    for col in r.columns:
        print(f"   [{col['title']}]")
        for e in col["items"]:      print(f"      - {e.text}  (p.{e.page})")
    for e in r.direct:              print(f"   both: {e.text}")
    print()
