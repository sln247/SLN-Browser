import pathlib
import unittest


class NoTinyFishRuntimeTests(unittest.TestCase):
    def test_no_tinyfish_key_or_adapter_is_shipped(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        env_example = (root / ".env.example").read_text(encoding="utf-8")
        self.assertNotIn("TINYFISH_API_KEY", env_example)
        self.assertFalse((root / "tinyfish_agent.py").exists())
        self.assertFalse((root / "tests" / "test_tinyfish_agent.py").exists())

    def test_tinyfish_is_documentation_only(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        html = (root / "static" / "index.html").read_text(encoding="utf-8")
        server = (root / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("TinyFish Cloud", html)
        self.assertNotIn("/api/agent/tinyfish", server)
        self.assertNotIn("tinyfish_agent", server)


if __name__ == "__main__":
    unittest.main()
