# -*- coding: utf- -*-

import logging
import os
import json
from typing import Dict, List

from PyMuPDF import fitz

class DocumentProcessor:
    def __init__(self, config: Dict):
        self.config = config
        self.document_formats = {
            'pdf': self.process_pdf,
            'txt': self.process_txt,
            'markdown': self.process_markdown,
            'docx': self.process_docx
        }

    def process_pdf(self, document_path: str):
        # Process PDF document
        pass

    def process_txt(self, document_path: str):
        # Process TXT document
        pass

    def process_markdown(self, document_path: str):
        # Process Markdown document
        pass

    def process_docx(self, document_path: str):
        # Process DOCX document
        pass

    def index_document(self, document_path: str):
        # Index document
        pass

    def search_document(self, query: str):
        # Search document
        pass