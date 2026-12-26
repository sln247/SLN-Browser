"""Tests for deterministic Agent task planning."""
import unittest

from agent_planner import build_agent_plan


class AgentPlannerTests(unittest.TestCase):
    def test_direct_url_plan_is_single_page_and_read_only(self):
        plan = build_agent_plan("https://example.com/article")
        self.assertEqual(plan["task_type"], "browse")
        self.assertEqual(plan["target_pages"], 1)
        self.assertTrue(plan["read_only"])
        self.assertEqual(plan["steps"][0]["action"], "navigate")

    def test_compare_plan_has_structuring_step(self):
        plan = build_agent_plan("দুটি মোবাইলের তুলনা করো")
        self.assertEqual(plan["task_type"], "compare")
        self.assertEqual(plan["target_pages"], 8)
        self.assertIn("structure_findings", [step["action"] for step in plan["steps"]])

    def test_explicit_bengali_page_count_is_bounded(self):
        plan = build_agent_plan("বিস্তারিত গবেষণা করো সর্বোচ্চ ২০টি উৎস")
        self.assertEqual(plan["target_pages"], 12)

    def test_mutating_intent_requires_confirmation(self):
        plan = build_agent_plan("এই ওয়েবসাইটে পোস্ট করো")
        self.assertFalse(plan["read_only"])
        self.assertTrue(plan["requires_confirmation"])

    def test_normal_search_is_bounded(self):
        plan = build_agent_plan("বাংলাদেশের নদী সম্পর্কে জানাও")
        self.assertEqual(plan["task_type"], "search")
        self.assertEqual(plan["target_pages"], 5)
        self.assertTrue(plan["read_only"])


if __name__ == "__main__":
    unittest.main()
