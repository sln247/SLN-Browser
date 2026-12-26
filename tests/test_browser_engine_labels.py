import pathlib
import unittest


class BrowserEngineLabelTests(unittest.TestCase):
    def test_ui_exposes_only_sln_owned_browser_engines(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("SLN Local · ফ্রি, HTML/PDF/DOCX (JavaScript ছাড়া)", html)
        self.assertIn("SLN Interactive", html)
        self.assertNotIn("TinyFish Cloud", html)
        self.assertNotIn("tinyfishUrl", html)


if __name__ == "__main__":
    unittest.main()
