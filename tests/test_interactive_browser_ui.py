import pathlib
import unittest


class InteractiveBrowserUiTests(unittest.TestCase):
    def test_browser_page_has_capability_discovery_and_real_controls(self):
        html = (pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="browserEngine"', html)
        self.assertIn('id="browserInteractiveControls"', html)
        self.assertIn('/api/browser/interactive/navigate', html)
        self.assertIn('/api/browser/interactive/type', html)
        self.assertIn('/api/browser/interactive/scroll', html)
        self.assertIn('/api/browser/interactive/screenshot', html)
        self.assertIn('/api/browser/interactive/session/', html)
        self.assertIn('browser_engine:useInteractive ? "playwright_cdp" : "local"', html)
        self.assertIn('SLN Interactive · CDP configured', html)
        self.assertIn('window.confirm(error.message', html)


if __name__ == "__main__":
    unittest.main()
