"""Tests for bounded Agent source-recovery decisions."""
import unittest

from server import agent_needs_source_recovery


class AgentRecoveryTests(unittest.TestCase):
    def test_recovery_runs_when_sources_are_concentrated_on_one_host(self):
        candidates = [
            {"url": "https://example.com/a"},
            {"url": "https://www.example.com/b"},
        ]
        self.assertTrue(agent_needs_source_recovery(candidates, 5))

    def test_recovery_is_not_needed_with_four_distinct_hosts(self):
        candidates = [
            {"url": f"https://site{i}.example/article"}
            for i in range(4)
        ]
        self.assertFalse(agent_needs_source_recovery(candidates, 5))

    def test_direct_single_page_target_does_not_require_recovery(self):
        self.assertFalse(agent_needs_source_recovery(
            [{"url": "https://example.com/article"}], 1
        ))


if __name__ == "__main__":
    unittest.main()
