import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from backend import agent6_storage as storage
from document_processor import DocumentProcessor


class DocumentProcessorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "library"
        self.root.mkdir()
        self.old_db_path = storage.DB_PATH
        storage.DB_PATH = str(Path(self.tmp.name) / "test.db")
        storage.close_connection()
        storage.init_db()
        self.processor = DocumentProcessor({
            "library_root": str(self.root),
            "chunk_size": 300,
            "chunk_overlap": 40,
        })

    def tearDown(self):
        storage.close_connection()
        storage.DB_PATH = self.old_db_path
        self.tmp.cleanup()

    def test_txt_indexing_search_and_unchanged_detection(self):
        source = self.root / "manual.txt"
        source.write_text("The hydraulic pressure relief valve protects the pump.", encoding="utf-8")
        original_hash = hashlib.sha256(source.read_bytes()).hexdigest()

        first = self.processor.index_document(str(source))
        self.assertEqual(first["status"], "indexed")
        self.assertGreaterEqual(first["chunks"], 1)
        results = self.processor.search_document("hydraulic pressure")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["display_name"], "manual.txt")
        self.assertIn("hydraulic", results[0]["excerpt"].lower())

        second = self.processor.index_document(str(source))
        self.assertEqual(second["status"], "unchanged")
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), original_hash)

    def test_reindex_replaces_old_chunks_and_fts_entries(self):
        source = self.root / "changing.txt"
        source.write_text("Original turbine bearing inspection procedure.", encoding="utf-8")
        self.processor.index_document(str(source))
        source.write_text("Replacement coolant circulation maintenance procedure.", encoding="utf-8")
        result = self.processor.index_document(str(source))
        self.assertEqual(result["status"], "indexed")
        self.assertEqual(self.processor.search_document("turbine bearing"), [])
        self.assertEqual(len(self.processor.search_document("coolant circulation")), 1)

    def test_chunk_overlap_never_exceeds_configured_limit(self):
        processor = DocumentProcessor({
            "library_root": str(self.root),
            "chunk_size": 300,
            "chunk_overlap": 120,
        })
        source = self.root / "long.txt"
        source.write_text(("hydraulic pressure relief valve inspection " * 40), encoding="utf-8")
        result = processor.index_document(str(source))
        self.assertEqual(result["status"], "indexed")
        rows = storage.connection().execute(
            "SELECT content FROM document_chunks ORDER BY chunk_index"
        ).fetchall()
        self.assertGreater(len(rows), 1)
        self.assertTrue(all(len(row["content"]) <= 300 for row in rows))

    def test_markdown_headings_are_preserved_as_section_metadata(self):
        source = self.root / "guide.md"
        source.write_text("# Overview\n\nIntro text.\n\n## Maintenance\n\nInspect the filter monthly.", encoding="utf-8")
        sections = self.processor.process_markdown(str(source))
        self.assertEqual([s["section_title"] for s in sections], ["Overview", "Maintenance"])
        result = self.processor.index_document(str(source))
        self.assertEqual(result["status"], "indexed")
        found = self.processor.search_document("filter monthly")
        self.assertEqual(found[0]["section_title"], "Maintenance")

    def test_directory_indexing_is_recursive_and_skips_unsupported_files(self):
        nested = self.root / "sub"
        nested.mkdir()
        (nested / "nested.txt").write_text("Nested document content.", encoding="utf-8")
        (self.root / "ignored.bin").write_bytes(b"not a supported document")
        result = self.processor.index_directory()
        self.assertEqual(result["scanned"], 1)
        self.assertEqual(result["indexed"], 1)
        self.assertEqual(result["errors"], [])

    def test_rejects_paths_outside_library_root(self):
        outside = Path(self.tmp.name) / "outside.txt"
        outside.write_text("Not part of the library.", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "outside"):
            self.processor.index_document(str(outside))

    def test_docx_paragraphs_and_tables_are_extracted(self):
        from docx import Document

        source = self.root / "specification.docx"
        doc = Document()
        doc.add_heading("Pump specifications", level=1)
        doc.add_paragraph("Maximum operating pressure is 250 psi.")
        table = doc.add_table(rows=1, cols=2)
        table.rows[0].cells[0].text = "Flow rate"
        table.rows[0].cells[1].text = "18 gallons per minute"
        doc.save(str(source))

        sections = self.processor.process_docx(str(source))
        combined = "\\n".join(section["content"] for section in sections)
        self.assertIn("250 psi", combined)
        self.assertIn("18 gallons per minute", combined)
        result = self.processor.index_document(str(source))
        self.assertEqual(result["status"], "indexed")
        self.assertTrue(self.processor.search_document("gallons minute"))

    def test_pdf_page_numbers_are_preserved(self):
        import pymupdf

        source = self.root / "reference.pdf"
        pdf = pymupdf.open()
        page = pdf.new_page()
        page.insert_text((72, 72), "Hydraulic pump calibration reference")
        pdf.save(str(source))
        pdf.close()

        pages = self.processor.process_pdf(str(source))
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0]["page_number"], 1)
        result = self.processor.index_document(str(source))
        self.assertEqual(result["status"], "indexed")
        found = self.processor.search_document("pump calibration")
        self.assertEqual(found[0]["page_number"], 1)

    def test_empty_document_is_recorded_as_error_without_chunks(self):
        source = self.root / "empty.txt"
        source.write_text("   \n  ", encoding="utf-8")
        result = self.processor.index_document(str(source))
        self.assertEqual(result["status"], "error")
        row = storage.connection().execute(
            "SELECT status,error FROM documents WHERE source_path=?", (str(source.resolve()),)
        ).fetchone()
        self.assertEqual(row["status"], "error")
        self.assertIn("No extractable text", row["error"])
        self.assertEqual(storage.connection().execute("SELECT COUNT(*) FROM document_chunks").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
