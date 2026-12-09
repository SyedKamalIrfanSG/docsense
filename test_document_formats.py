import os
import tempfile
import unittest

from docx import Document as WordFile
from pptx import Presentation
from pptx.util import Inches

from qa_engine import Document, SearchIndex


class DocumentFormatTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp_dir.cleanup()

    def path(self, filename):
        return os.path.join(self.temp_dir.name, filename)

    def test_word_document_sections_and_tables_are_extracted(self):
        path = self.path("notes.docx")
        word = WordFile()
        word.add_heading("Memory", level=1)
        word.add_paragraph("The kernel manages memory for every running process.")
        table = word.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Paging"
        table.cell(0, 1).text = "Maps virtual memory."
        word.add_heading("Scheduling", level=1)
        word.add_paragraph("The scheduler selects a process for the processor.")
        word.save(path)

        doc = Document(1, path, "notes.docx")

        self.assertEqual(doc.total_pages, 2)
        self.assertIn("Maps virtual memory", doc.pages[0][1])
        self.assertIn("scheduler selects", doc.pages[1][1])

    def test_powerpoint_uses_slides_as_source_units(self):
        path = self.path("lecture.pptx")
        deck = Presentation()
        layout = deck.slide_layouts[6]
        first = deck.slides.add_slide(layout)
        first.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1)).text = (
            "A router forwards network packets between connected networks.")
        second = deck.slides.add_slide(layout)
        second.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1)).text = (
            "A switch connects devices inside a local network.")
        deck.save(path)

        doc = Document(2, path, "lecture.pptx")
        index = SearchIndex([doc])

        self.assertEqual(doc.total_pages, 2)
        self.assertEqual([page for page, _ in doc.pages], [1, 2])
        self.assertTrue(index.ask("What does a router forward?").found)

    def test_text_file_form_feeds_preserve_source_page_numbers(self):
        path = self.path("notes.txt")
        with open(path, "w", encoding="utf-8") as target:
            target.write("A kernel manages memory and processes.\fA scheduler selects tasks for execution.")

        doc = Document(3, path, "notes.txt")

        self.assertEqual(doc.total_pages, 2)
        self.assertEqual([page for page, _ in doc.pages], [1, 2])


if __name__ == "__main__":
    unittest.main()
