"""Bounded text extraction for public PDF and DOCX documents."""
from __future__ import annotations

from io import BytesIO
import zipfile
import xml.etree.ElementTree as ET

from fastapi import HTTPException

MAX_EXTRACTED_CHARS = 18_000
MAX_DOCX_EXPANDED_BYTES = 12_000_000
MAX_DOCX_ENTRIES = 200
MAX_PDF_PAGES = 30


def extract_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(BytesIO(data), strict=False)
        chunks: list[str] = []
        total = 0
        for page in reader.pages[:MAX_PDF_PAGES]:
            text = (page.extract_text() or "").strip()
            if not text:
                continue
            remaining = MAX_EXTRACTED_CHARS - total
            if remaining <= 0:
                break
            chunks.append(text[:remaining])
            total += min(len(text), remaining)
        result = "\\n".join(chunks).strip()
        if not result:
            raise HTTPException(422, "PDF-এ পাঠযোগ্য text পাওয়া যায়নি; এটি scanned PDF হতে পারে।")
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "PDF থেকে text বের করা যায়নি।") from exc


def extract_docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                raise HTTPException(413, "DOCX ফাইলে অতিরিক্ত archive entry রয়েছে।")
            expanded = sum(info.file_size for info in infos)
            if expanded > MAX_DOCX_EXPANDED_BYTES:
                raise HTTPException(413, "DOCX-এর expanded size নিরাপত্তা সীমা ছাড়িয়েছে।")
            try:
                xml_data = archive.read("word/document.xml")
            except KeyError as exc:
                raise HTTPException(422, "DOCX-এর মূল document পাওয়া যায়নি।") from exc
        root = ET.fromstring(xml_data)
        namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        paragraphs = []
        for paragraph in root.findall(".//w:p", namespace):
            value = "".join(node.text or "" for node in paragraph.findall(".//w:t", namespace))
            if value.strip():
                paragraphs.append(value.strip())
            if sum(map(len, paragraphs)) >= MAX_EXTRACTED_CHARS:
                break
        result = "\\n".join(paragraphs)[:MAX_EXTRACTED_CHARS].strip()
        if not result:
            raise HTTPException(422, "DOCX-এ পাঠযোগ্য text পাওয়া যায়নি।")
        return result
    except HTTPException:
        raise
    except (zipfile.BadZipFile, ET.ParseError, OSError) as exc:
        raise HTTPException(422, "DOCX ফাইলটি পড়া যায়নি বা সঠিক format নয়।") from exc
