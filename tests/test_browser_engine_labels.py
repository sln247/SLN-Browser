import pathlib
import unittest


class BrowserEngineLabelTests(unittest.TestCase):
    def test_ui_distinguishes_local_engine_from_paid_cloud_provider(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("SLN Local · ফ্রি, HTML/PDF/DOCX (JavaScript ছাড়া)", html)
        self.assertIn("TinyFish Cloud · বাহ্যিক সার্ভিস (ক্রেডিট লাগে)", html)
        self.assertIn("SLN-এর নিজস্ব ইঞ্জিন নয়", html)
        self.assertIn("wallet credit প্রয়োজন", html)


if __name__ == "__main__":
    unittest.main()
