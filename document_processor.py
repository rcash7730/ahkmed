# -*- coding: utf-8 -*-
"""Safe document extraction, chunking, indexing, and FTS5 search.

Original source files are read-only; only extracted text and metadata enter SQLite.
"""
import hashlib
import logging
import re
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from backend import agent6_storage as storage

log = logging.getLogger(__name__)
SUPPORTED_FORMATS = {".pdf", ".txt", ".md", ".markdown", ".docx"}
DEFAULT_CHUNK_SIZE = 1600
DEFAULT_CHUNK_OVERLAP = 200


class DocumentProcessor:
    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}
        root = self.config.get("library_root") or self.config.get("root")
        self.library_root = Path(root).expanduser().resolve() if root else None
        self.chunk_size = max(300, int(self.config.get("chunk_size", DEFAULT_CHUNK_SIZE)))
        self.chunk_overlap = min(max(0, int(self.config.get("chunk_overlap", DEFAULT_CHUNK_OVERLAP))), self.chunk_size // 2)
        self.max_file_bytes = max(1, int(self.config.get("max_file_bytes", 512 * 1024 * 1024)))

    def _resolve_source(self, document_path: str) -> Path:
        path = Path(document_path).expanduser().resolve(strict=True)
        if not path.is_file():
            raise ValueError(f"Not a regular file: {path}")
        if self.library_root is not None:
            try:
                path.relative_to(self.library_root)
            except ValueError as exc:
                raise ValueError("Document is outside the configured library root") from exc
        if path.suffix.lower() not in SUPPORTED_FORMATS:
            raise ValueError(f"Unsupported document format: {path.suffix or '(no extension)'}")
        if path.stat().st_size > self.max_file_bytes:
            raise ValueError(f"Document exceeds configured size limit ({self.max_file_bytes} bytes)")
        return path

    @staticmethod
    def _read_text(path: Path) -> str:
        raw = path.read_bytes()
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                return raw.decode("cp1252")
            except UnicodeDecodeError as exc:
                raise ValueError(f"Unable to decode text file: {path.name}") from exc

    def process_txt(self, document_path: str) -> List[Dict]:
        text = self._read_text(self._resolve_source(document_path))
        return [{"page_number": None, "section_title": None, "content": text}] if text.strip() else []

    def process_markdown(self, document_path: str) -> List[Dict]:
        text = self._read_text(self._resolve_source(document_path))
        sections, heading, body = [], None, []
        for line in text.splitlines():
            match = re.match(r"^#{1,6}\s+(.+?)\s*#*\s*$", line)
            if match:
                if "\n".join(body).strip():
                    sections.append({"page_number": None, "section_title": heading, "content": "\n".join(body).strip()})
                heading, body = match.group(1).strip(), []
            else:
                body.append(line)
        if "\n".join(body).strip():
            sections.append({"page_number": None, "section_title": heading, "content": "\n".join(body).strip()})
        if not sections and text.strip():
            sections.append({"page_number": None, "section_title": None, "content": text.strip()})
        return sections

    def process_pdf(self, document_path: str) -> List[Dict]:
        path = self._resolve_source(document_path)
        try:
            import pymupdf as fitz
        except ImportError:
            try:
                import fitz
            except ImportError as exc:
                raise RuntimeError("PDF ingestion requires PyMuPDF: python -m pip install PyMuPDF") from exc
        pages = []
        with fitz.open(str(path)) as pdf:
            for number, page in enumerate(pdf, 1):
                text = page.get_text("text") or ""
                if text.strip():
                    pages.append({"page_number": number, "section_title": None, "content": text.strip()})
        return pages

    def process_docx(self, document_path: str) -> List[Dict]:
        path = self._resolve_source(document_path)
        try:
            from docx import Document
        except ImportError as exc:
            raise RuntimeError("DOCX ingestion requires python-docx: python -m pip install python-docx") from exc
        doc = Document(str(path))
        sections, heading, body = [], None, []
        for paragraph in doc.paragraphs:
            text = paragraph.text.strip()
            if not text:
                continue
            style = (paragraph.style.name or "").lower() if paragraph.style else ""
            if style.startswith("heading") or style == "title":
                if body:
                    sections.append({"page_number": None, "section_title": heading, "content": "\\n".join(body)})
                heading, body = text, []
            else:
                body.append(text)
        # Tables frequently hold specifications and reference data in DOCX files.
        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip().replace("\\n", " / ") for cell in row.cells]
                row_text = " | ".join(cell for cell in cells if cell)
                if row_text:
                    body.append(row_text)
        if body:
            sections.append({"page_number": None, "section_title": heading, "content": "\\n".join(body)})
        if not sections and heading:
            sections.append({"page_number": None, "section_title": heading, "content": heading})
        return sections

    def _extract(self, path: Path) -> List[Dict]:
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            return self.process_pdf(str(path))
        if suffix == ".txt":
            return self.process_txt(str(path))
        if suffix in {".md", ".markdown"}:
            return self.process_markdown(str(path))
        if suffix == ".docx":
            return self.process_docx(str(path))
        raise ValueError(f"Unsupported document format: {suffix}")

    def _chunk_sections(self, sections: Iterable[Dict]) -> List[Dict]:
        chunks = []
        for section in sections:
            text = re.sub(r"\r\n?", "\n", section.get("content") or "").strip()
            if not text:
                continue
            paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()] or [text]
            pieces, current = [], ""
            for paragraph in paragraphs:
                while len(paragraph) > self.chunk_size:
                    if current:
                        pieces.append(current)
                        current = ""
                    cut = paragraph.rfind(" ", 0, self.chunk_size + 1)
                    if cut < self.chunk_size // 2:
                        cut = self.chunk_size
                    pieces.append(paragraph[:cut].strip())
                    paragraph = paragraph[cut:].strip()
                candidate = (current + "\n\n" + paragraph).strip() if current else paragraph
                if current and len(candidate) > self.chunk_size:
                    pieces.append(current)
                    overlap = current[-self.chunk_overlap:] if self.chunk_overlap else ""
                    if overlap:
                        available = max(0, self.chunk_size - len(paragraph) - 1)
                        overlap = overlap[-available:] if available else ""
                    current = (overlap + "\n" + paragraph).strip() if overlap else paragraph
                else:
                    current = candidate
            if current:
                pieces.append(current)
            for piece in pieces:
                if piece.strip():
                    chunks.append({"page_number": section.get("page_number"),
                                   "section_title": section.get("section_title"),
                                   "content": piece.strip()})
        return chunks

    @staticmethod
    def _hash_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    def index_document(self, document_path: str, force: bool = False) -> Dict:
        path = self._resolve_source(document_path)
        stat, digest, conn, now = path.stat(), self._hash_file(path), storage.connection(), time.time()
        existing = conn.execute("SELECT id,content_hash,status FROM documents WHERE source_path=?", (str(path),)).fetchone()
        if existing and existing["content_hash"] == digest and existing["status"] == "indexed" and not force:
            count = conn.execute("SELECT COUNT(*) FROM document_chunks WHERE document_id=?", (existing["id"],)).fetchone()[0]
            return {"document_id": existing["id"], "path": str(path), "status": "unchanged", "chunks": count}
        try:
            chunks = self._chunk_sections(self._extract(path))
            if not chunks:
                raise ValueError("No extractable text was found in this document")
            with storage.transaction(conn, immediate=True):
                conn.execute(
                    """INSERT INTO documents(source_path,display_name,file_type,size_bytes,modified_ns,content_hash,
                       status,error,indexed_at,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,'indexed',NULL,?,?,?)
                       ON CONFLICT(source_path) DO UPDATE SET display_name=excluded.display_name,
                       file_type=excluded.file_type,size_bytes=excluded.size_bytes,modified_ns=excluded.modified_ns,
                       content_hash=excluded.content_hash,status='indexed',error=NULL,
                       indexed_at=excluded.indexed_at,updated_at=excluded.updated_at""",
                    (str(path), path.name, path.suffix.lower().lstrip("."), stat.st_size, stat.st_mtime_ns, digest, now, now, now))
                doc_id = conn.execute("SELECT id FROM documents WHERE source_path=?", (str(path),)).fetchone()[0]
                conn.execute("DELETE FROM document_chunks WHERE document_id=?", (doc_id,))
                conn.executemany(
                    """INSERT INTO document_chunks(document_id,chunk_index,page_number,section_title,content,
                       char_count,token_count,content_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                    [(doc_id, i, c["page_number"], c["section_title"], c["content"], len(c["content"]), None,
                      hashlib.sha256(c["content"].encode("utf-8")).hexdigest(), now) for i, c in enumerate(chunks)])
            return {"document_id": doc_id, "path": str(path), "status": "indexed", "chunks": len(chunks)}
        except Exception as exc:
            log.exception("Document indexing failed for %s", path)
            with storage.transaction(conn, immediate=True):
                conn.execute(
                    """INSERT INTO documents(source_path,display_name,file_type,size_bytes,modified_ns,content_hash,
                       status,error,created_at,updated_at) VALUES(?,?,?,?,?,?,'error',?,?,?)
                       ON CONFLICT(source_path) DO UPDATE SET status='error',error=excluded.error,
                       size_bytes=excluded.size_bytes,modified_ns=excluded.modified_ns,updated_at=excluded.updated_at""",
                    (str(path), path.name, path.suffix.lower().lstrip("."), stat.st_size, stat.st_mtime_ns,
                     digest, str(exc)[:2000], now, now))
                failed_doc = conn.execute("SELECT id FROM documents WHERE source_path=?", (str(path),)).fetchone()
                if failed_doc:
                    conn.execute("DELETE FROM document_chunks WHERE document_id=?", (failed_doc["id"],))
            return {"path": str(path), "status": "error", "error": str(exc)}

    def index_directory(self, directory: Optional[str] = None, recursive: bool = True) -> Dict:
        root = Path(directory or self.library_root or "").expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError(f"Not a directory: {root}")
        if self.library_root is not None:
            try:
                root.relative_to(self.library_root)
            except ValueError as exc:
                raise ValueError("Directory is outside the configured library root") from exc
        iterator = root.rglob("*") if recursive else root.glob("*")
        results = []
        for candidate in sorted(iterator):
            if candidate.is_symlink() or not candidate.is_file() or candidate.suffix.lower() not in SUPPORTED_FORMATS:
                continue
            results.append(self.index_document(str(candidate)))
        return {"root": str(root), "scanned": len(results),
                "indexed": sum(r["status"] == "indexed" for r in results),
                "unchanged": sum(r["status"] == "unchanged" for r in results),
                "errors": [r for r in results if r["status"] == "error"], "results": results}

    def search_document(self, query: str, limit: int = 10) -> List[Dict]:
        terms = re.findall(r"[\w]+", query or "", flags=re.UNICODE)
        if not terms:
            return []
        match_query = " AND ".join('"' + term.replace('"', '""') + '"' for term in terms)
        limit = min(max(int(limit), 1), 100)
        rows = storage.connection().execute(
            """SELECT d.id AS document_id,d.display_name,d.source_path,d.file_type,
                      c.id AS chunk_id,c.chunk_index,c.page_number,c.section_title,
                      snippet(document_chunks_fts,0,'<mark>','</mark>','…',18) AS excerpt,
                      bm25(document_chunks_fts) AS rank
               FROM document_chunks_fts
               JOIN document_chunks c ON c.id=document_chunks_fts.rowid
               JOIN documents d ON d.id=c.document_id
               WHERE document_chunks_fts MATCH ? AND d.status='indexed'
               ORDER BY rank LIMIT ?""", (match_query, limit)).fetchall()
        return [dict(row) for row in rows]
