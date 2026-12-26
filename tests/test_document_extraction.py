"""Tests for bounded PDF/DOCX extraction and result relevance."""
import unittest
from io import BytesIO
import zipfile

from fastapi import HTTPException

from document_extractor import extract_docx, extract_pdf
from server import agent_search_result_is_relevant


class AgentSearchRelevanceTests(unittest.TestCase):
    def test_single_incidental_snippet_term_is_rejected(self):
        self.assertFalse(agent_search_result_is_relevant(
            "retrospective cohort study", "Clinical Research", "A cohort of patients was observed."
        ))

    def test_two_topic_terms_with_title_match_are_accepted(self):
        self.assertTrue(agent_search_result_is_relevant(
            "retrospective cohort study", "Retrospective Cohort Methods", "Study design and analysis."
        ))

    def test_all_topic_terms_in_title_are_accepted(self):
        self.assertTrue(agent_search_result_is_relevant(
            "retrospective cohort study", "Retrospective Cohort Study Protocol", ""
        ))

    def test_empty_topic_query_is_rejected(self):
        self.assertFalse(agent_search_result_is_relevant("what is the", "What is this", "The answer."))


class PdfExtractionTests(unittest.TestCase):
    def test_invalid_pdf_is_rejected_with_clear_error(self):
        with self.assertRaises(HTTPException) as context:
            extract_pdf(b\"not a pdf\")
        self.assertEqual(context.exception.status_code, 422)


class DocxExtractionTests(unittest.TestCase):
    def _docx(self, xml: bytes) -> bytes:
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", xml)
        return buffer.getvalue()

    def test_extracts_docx_paragraph_text(self):
        xml = b'''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Observational study protocol</w:t></w:r></w:p></w:body></w:document>'''
        self.assertEqual(extract_docx(self._docx(xml)), "Observational study protocol")

    def test_invalid_docx_is_rejected(self):
        with self.assertRaises(HTTPException):
            extract_docx(b"not a docx")


if __name__ == "__main__":
    unittest.main()
