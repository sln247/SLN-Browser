"""Tests for the bounded Hybrid AI Planner."""
import os
import unittest
from threading import Barrier
from unittest.mock import Mock, patch

import agent_hybrid


def api_response(output):
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"output": output}
    return response


class HybridPlannerTests(unittest.TestCase):
    def test_disabled_without_api_key(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(agent_hybrid.run_hybrid_agent("find something", lambda q, n: [], lambda u: {}))

    def test_hybrid_planner_checks_cancellation_after_provider_response(self):
        from server import AgentRunCancelled

        cancel_check = Mock(side_effect=[None, AgentRunCancelled()])
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", return_value=api_response([])) as post:
                with self.assertRaises(AgentRunCancelled):
                    agent_hybrid.run_hybrid_agent(
                        "research", lambda q, n: [], lambda url: {},
                        cancel_check=cancel_check,
                    )
        post.assert_called_once()
        self.assertEqual(cancel_check.call_count, 2)

    def test_model_selects_search_then_returns_answer(self):
        tool_call = {
            "type": "function_call", "name": "search_web",
            "call_id": "call_search_1", "arguments": '{"query":"বাংলাদেশ"}',
        }
        final = {
            "type": "message",
            "content": [{"type": "output_text", "text": "উৎসভিত্তিক উত্তর"}],
        }
        search_fn = Mock(return_value=[{
            "title": "বাংলাদেশ", "url": "https://example.com",
            "snippet": "তথ্য", "source": "Test",
        }])
        progress_snapshots = []
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([tool_call]), api_response([final])
            ]) as post:
                result = agent_hybrid.run_hybrid_agent(
                    "বাংলাদেশ সম্পর্কে জানাও", search_fn, lambda url: {},
                    progress_callback=progress_snapshots.append,
                )
        self.assertEqual(result["answer"], "উৎসভিত্তিক উত্তর")
        self.assertEqual(result["agent_mode"], "hybrid_ai")
        search_fn.assert_called_once_with("বাংলাদেশ", 5)
        self.assertEqual(post.call_count, 2)
        self.assertTrue(progress_snapshots)
        self.assertEqual(progress_snapshots[-1][0]["action"], "ai_search")
        second_input = post.call_args_list[1].kwargs["json"]["input"]
        self.assertTrue(any(item.get("type") == "function_call_output" for item in second_input))
        self.assertFalse(post.call_args.kwargs["json"]["store"])

    def test_open_page_rejects_localhost_before_fetch(self):
        call = {
            "type": "function_call", "name": "open_page",
            "call_id": "call_open_1", "arguments": '{"url":"http://localhost/admin"}',
        }
        final = {"type": "message", "content":[{"type":"output_text","text":"লোকাল ঠিকানা পড়া হয়নি।"}]}
        open_fn = Mock()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([call]), api_response([final])
            ]):
                result = agent_hybrid.run_hybrid_agent("ওয়েবসাইটটি দেখো", lambda q, n: [], open_fn)
        open_fn.assert_not_called()
        self.assertEqual(result["answer"], "লোকাল ঠিকানা পড়া হয়নি।")
        self.assertEqual(result["steps"][0]["status"], "failed")

    def test_api_failure_requests_deterministic_fallback(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=agent_hybrid.requests.Timeout):
                self.assertIsNone(agent_hybrid.run_hybrid_agent("research", lambda q, n: [], lambda u: {}))


    def test_model_can_follow_link_from_opened_page(self):
        session_id = "a" * 32
        open_call = {
            "type": "function_call", "name": "open_page",
            "call_id": "call_open_1", "arguments": '{"url":"https://example.com"}',
        }
        click_call = {
            "type": "function_call", "name": "click_link",
            "call_id": "call_click_1",
            "arguments": '{"session_id":"' + session_id + '","index":1}',
        }
        final = {
            "type": "message",
            "content": [{"type": "output_text", "text": "লিংকের তথ্যসহ উত্তর"}],
        }
        first_page = {
            "session_id": session_id, "url": "https://example.com",
            "title": "Example", "text": "প্রথম পৃষ্ঠা",
            "links": [{"index": 1, "text": "Details"}],
        }
        second_page = {
            "session_id": session_id, "url": "https://example.com/details",
            "title": "Details", "text": "দ্বিতীয় পৃষ্ঠার তথ্য", "links": [],
        }
        browser_session = Mock()
        browser_session.click.return_value = second_page
        checkpoint_snapshots = []
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([open_call]), api_response([click_call]), api_response([final])
            ]):
                with patch("browser_engine.get_session", return_value=browser_session):
                    result = agent_hybrid.run_hybrid_agent(
                        "example সাইটের বিস্তারিত দেখো", lambda q, n: [],
                        Mock(return_value=first_page),
                        checkpoint_callback=lambda steps, findings: checkpoint_snapshots.append((steps, findings)),
                    )
        browser_session.click.assert_called_once_with(1)
        self.assertEqual(result["limits"]["pages_opened"], 2)
        self.assertEqual(result["findings"][1]["url"], "https://example.com/details")
        self.assertEqual(result["steps"][-1]["action"], "ai_click_link")
        self.assertEqual(len(checkpoint_snapshots), 2)
        self.assertEqual(len(checkpoint_snapshots[-1][1]), 2)
        self.assertEqual(checkpoint_snapshots[-1][1][-1]["url"], "https://example.com/details")

    def test_model_follows_link_through_selected_browser_backend(self):
        session_id = "c" * 32
        open_call = {
            "type": "function_call", "name": "open_page",
            "call_id": "call_open_selected", "arguments": '{"url":"https://example.com"}',
        }
        click_call = {
            "type": "function_call", "name": "click_link",
            "call_id": "call_click_selected",
            "arguments": '{"session_id":"' + session_id + '","index":0}',
        }
        final = {
            "type": "message",
            "content": [{"type": "output_text", "text": "Interactive browser link read"}],
        }
        first_page = {
            "session_id": session_id, "url": "https://example.com",
            "title": "Example", "text": "Home", "links": [{"index": 0, "text": "Details"}],
        }
        second_page = {
            "session_id": session_id, "url": "https://example.com/details",
            "title": "Details", "text": "Rendered details", "links": [],
        }
        open_fn = Mock(return_value=first_page)
        click_fn = Mock(return_value=second_page)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([open_call]), api_response([click_call]), api_response([final])
            ]):
                with patch("browser_engine.get_session") as legacy_session:
                    result = agent_hybrid.run_hybrid_agent(
                        "example details read", lambda q, n: [], open_fn, click_fn=click_fn
                    )
        click_fn.assert_called_once_with(session_id, 0)
        legacy_session.assert_not_called()
        self.assertEqual(result["findings"][1]["snippet"], "Rendered details")

    def test_model_can_fill_a_public_text_field_only_with_interactive_backend(self):
        session_id = "f" * 32
        open_call = {
            "type": "function_call", "name": "open_page",
            "call_id": "call_open_fill", "arguments": '{"url":"https://example.com"}',
        }
        fill_call = {
            "type": "function_call", "name": "fill_field",
            "call_id": "call_fill",
            "arguments": '{"session_id":"' + session_id + '","selector":"#search","text":"Bangladesh"}',
        }
        final = {
            "type": "message",
            "content": [{"type": "output_text", "text": "Search field পূরণ করা হয়েছে।"}],
        }
        page = {
            "session_id": session_id,
            "url": "https://example.com",
            "title": "Example",
            "text": "Search page",
            "links": [],
            "fields": [{
                "selector": "#search", "tag": "input", "type": "search",
                "name": "q", "placeholder": "Search the web",
                "aria_label": "Search", "label": "Search",
            }],
        }
        open_fn = Mock(return_value=page)
        fill_fn = Mock(return_value=page)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([open_call]), api_response([fill_call]), api_response([final])
            ]) as post:
                result = agent_hybrid.run_hybrid_agent(
                    "Search field-এ Bangladesh লিখে দাও",
                    lambda q, n: [],
                    open_fn,
                    fill_fn=fill_fn,
                )
        fill_fn.assert_called_once_with(session_id, "#search", "Bangladesh")
        tool_names = [tool["name"] for tool in post.call_args_list[0].kwargs["json"]["tools"]]
        self.assertIn("fill_field", tool_names)
        self.assertIn("#search", str(post.call_args_list[1].kwargs["json"]["input"]))
        self.assertEqual(result["steps"][-1]["action"], "ai_fill_field")
        self.assertIn("form submit করা হয়নি", result["steps"][-1]["detail"])

    def test_fill_field_rejects_session_not_opened_in_this_run(self):
        session_id = "e" * 32
        fill_call = {
            "type": "function_call", "name": "fill_field",
            "call_id": "call_fill_foreign",
            "arguments": '{"session_id":"' + session_id + '","selector":"#q","text":"hello"}',
        }
        final = {
            "type": "message",
            "content": [{"type": "output_text", "text": "বিদেশি session প্রত্যাখ্যাত"}],
        }
        fill_fn = Mock()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([fill_call]), api_response([final])
            ]):
                result = agent_hybrid.run_hybrid_agent(
                    "Search field-এ hello লিখে দাও",
                    lambda q, n: [],
                    lambda url: {},
                    fill_fn=fill_fn,
                )
        fill_fn.assert_not_called()
        self.assertEqual(result["steps"][0]["status"], "failed")

    def test_fill_field_is_not_advertised_for_local_http_backend(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", return_value=api_response([])) as post:
                agent_hybrid.run_hybrid_agent(
                    "research", lambda q, n: [], lambda url: {}
                )
        tool_names = [tool["name"] for tool in post.call_args.kwargs["json"]["tools"]]
        self.assertNotIn("fill_field", tool_names)

    def test_form_submit_tool_requires_callback_and_is_not_available_by_default(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", return_value=api_response([])) as post:
                agent_hybrid.run_hybrid_agent(
                    "research", lambda q, n: [], lambda url: {}
                )
        tool_names = [tool["name"] for tool in post.call_args.kwargs["json"]["tools"]]
        self.assertNotIn("request_form_submit", tool_names)

    def test_form_submit_tool_waits_for_approval_callback_result(self):
        session_id = "9" * 32
        open_call = {
            "type": "function_call", "name": "open_page",
            "call_id": "call_open_form", "arguments": '{"url":"https://example.com"}',
        }
        submit_call = {
            "type": "function_call", "name": "request_form_submit",
            "call_id": "call_submit_form",
            "arguments": '{"session_id":"' + session_id + '","selector":"#send"}',
        }
        final = {
            "type": "message",
            "content": [{"type": "output_text", "text": "Form approved and submitted"}],
        }
        page = {
            "session_id": session_id, "url": "https://example.com",
            "title": "Example", "text": "Submitted", "links": [],
            "fields": [],
        }
        open_fn = Mock(return_value=page)
        submit_fn = Mock(return_value={"approved": True, "page": page})
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([open_call]), api_response([submit_call]), api_response([final])
            ]) as post:
                result = agent_hybrid.run_hybrid_agent(
                    "https://example.com-এর contact form পূরণ করে submit করো",
                    lambda q, n: [],
                    open_fn,
                    form_submit_fn=submit_fn,
                )
        submit_fn.assert_called_once_with(session_id, "#send")
        tool_names = [tool["name"] for tool in post.call_args_list[0].kwargs["json"]["tools"]]
        self.assertIn("request_form_submit", tool_names)
        self.assertEqual(result["steps"][-1]["action"], "ai_form_submit")
        self.assertEqual(result["steps"][-1]["status"], "completed")

    def test_form_submit_tool_records_rejected_approval_without_submitting(self):
        session_id = "8" * 32
        open_call = {
            "type": "function_call", "name": "open_page",
            "call_id": "call_open_reject", "arguments": '{"url":"https://example.com"}',
        }
        submit_call = {
            "type": "function_call", "name": "request_form_submit",
            "call_id": "call_reject_form",
            "arguments": '{"session_id":"' + session_id + '","selector":"#send"}',
        }
        final = {
            "type": "message",
            "content": [{"type": "output_text", "text": "Submission cancelled"}],
        }
        page = {
            "session_id": session_id, "url": "https://example.com",
            "title": "Example", "text": "Contact form", "links": [],
        }
        submit_fn = Mock(return_value={"approved": False, "reason": "User rejected"})
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([open_call]), api_response([submit_call]), api_response([final])
            ]):
                result = agent_hybrid.run_hybrid_agent(
                    "Submit this form only after asking me",
                    lambda q, n: [],
                    Mock(return_value=page),
                    form_submit_fn=submit_fn,
                )
        submit_fn.assert_called_once_with(session_id, "#send")
        self.assertEqual(result["steps"][-1]["status"], "skipped")

    def test_model_can_scroll_interactive_page_for_lazy_loaded_content(self):
        session_id = "d" * 32
        open_call = {
            "type": "function_call", "name": "open_page",
            "call_id": "call_open_scroll", "arguments": '{"url":"https://example.com"}',
        }
        scroll_call = {
            "type": "function_call", "name": "scroll_page",
            "call_id": "call_scroll",
            "arguments": '{"session_id":"' + session_id + '","delta_y":800}',
        }
        final = {
            "type": "message",
            "content": [{"type": "output_text", "text": "স্ক্রল করা তথ্যসহ উত্তর"}],
        }
        first_page = {
            "session_id": session_id, "url": "https://example.com",
            "title": "Example", "text": "Above the fold", "links": [],
        }
        scrolled_page = {
            "session_id": session_id, "url": "https://example.com",
            "title": "Example", "text": "Above the fold More content", "links": [],
        }
        open_fn = Mock(return_value=first_page)
        scroll_fn = Mock(return_value=scrolled_page)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([open_call]), api_response([scroll_call]), api_response([final])
            ]) as post:
                result = agent_hybrid.run_hybrid_agent(
                    "example সাইটের আরও তথ্য পড়ো",
                    lambda q, n: [],
                    open_fn,
                    scroll_fn=scroll_fn,
                )
        scroll_fn.assert_called_once_with(session_id, 800)
        tool_names = [tool["name"] for tool in post.call_args_list[0].kwargs["json"]["tools"]]
        self.assertIn("scroll_page", tool_names)
        self.assertEqual(result["findings"][0]["snippet"], "Above the fold More content")
        self.assertEqual(result["limits"]["pages_opened"], 1)

    def test_click_link_rejects_invalid_session_and_index(self):
        invalid_session_call = {
            "type": "function_call", "name": "click_link",
            "call_id": "call_click_bad",
            "arguments": '{"session_id":"not-a-session","index":0}',
        }
        final = {
            "type": "message",
            "content": [{"type": "output_text", "text": "নিরাপদে প্রত্যাখ্যান"}],
        }
        browser_get_session = Mock()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([invalid_session_call]), api_response([final])
            ]):
                with patch("browser_engine.get_session", browser_get_session):
                    result = agent_hybrid.run_hybrid_agent(
                        "লিংক দেখো", lambda q, n: [], lambda url: {}
                    )
        browser_get_session.assert_not_called()
        self.assertEqual(result["steps"][0]["status"], "failed")



    def test_gemini_model_selects_search_then_returns_answer(self):
        function_call = {
            "name": "search_web",
            "id": "gemini-call-1",
            "arguments": {"query": "বাংলাদেশ"},
        }
        search_response = Mock()
        search_response.raise_for_status.return_value = None
        search_response.json.return_value = {
            "steps": [{"type": "function_call", **function_call}]
        }
        final_response = Mock()
        final_response.raise_for_status.return_value = None
        final_response.json.return_value = {
            "steps": [{"type": "text", "text": "Gemini-এর উৎসভিত্তিক উত্তর"}],
            "output_text": "Gemini-এর উৎসভিত্তিক উত্তর",
        }
        search_fn = Mock(return_value=[{
            "title": "বাংলাদেশ", "url": "https://example.com",
            "snippet": "তথ্য", "source": "Test",
        }])
        with patch.dict(os.environ, {
            "SLN_AI_PROVIDER": "gemini",
            "GEMINI_API_KEY": "gemini-test-key",
        }, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                search_response, final_response
            ]) as post:
                result = agent_hybrid.run_hybrid_agent(
                    "বাংলাদেশ সম্পর্কে জানাও", search_fn, lambda url: {}
                )

        self.assertEqual(result["answer"], "Gemini-এর উৎসভিত্তিক উত্তর")
        self.assertEqual(result["provider"], "gemini")
        self.assertEqual(result["agent_mode"], "hybrid_ai")
        search_fn.assert_called_once_with("বাংলাদেশ", 5)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(
            post.call_args_list[0].args[0],
            "https://generativelanguage.googleapis.com/v1beta/interactions",
        )
        first_payload = post.call_args_list[0].kwargs["json"]
        self.assertEqual(first_payload["system_instruction"], agent_hybrid.INSTRUCTIONS)
        self.assertFalse(first_payload["store"])
        self.assertEqual(first_payload["tools"][0]["name"], "search_web")
        self.assertEqual(post.call_args_list[0].kwargs["headers"]["x-goog-api-key"], "gemini-test-key")
        second_input = post.call_args_list[1].kwargs["json"]["input"]
        self.assertTrue(any(
            step.get("type") == "function_result"
            and step.get("name") == "search_web"
            and step.get("call_id") == "gemini-call-1"
            for step in second_input
        ))



    def test_open_pages_reads_multiple_sources_concurrently_and_keeps_partial_success(self):
        call = {
            "type": "function_call",
            "name": "open_pages",
            "call_id": "call_parallel_1",
            "arguments": (
                '{"urls":["https://example.com/one","https://example.org/two"]}'
            ),
        }
        final = {
            "type": "message",
            "content": [{"type": "output_text", "text": "দুই উৎস যাচাই করে উত্তর"}],
        }
        barrier = Barrier(2)

        def open_fn(url):
            barrier.wait(timeout=3)
            if url.endswith("/two"):
                raise RuntimeError("upstream unavailable")
            return {
                "session_id": "b" * 32,
                "url": url,
                "title": "Example page",
                "text": "একটি উৎসের যাচাইকৃত তথ্য",
                "document_type": "html",
                "links": [{"index": 0, "text": "More"}],
            }

        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", side_effect=[
                api_response([call]), api_response([final])
            ]):
                with patch("browser_engine.validate_public_url", side_effect=lambda url: url):
                    result = agent_hybrid.run_hybrid_agent(
                        "দুইটি উৎস তুলনা করো", lambda q, n: [], open_fn
                    )

        self.assertEqual(result["answer"], "দুই উৎস যাচাই করে উত্তর")
        self.assertEqual(result["limits"]["pages_opened"], 2)
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["findings"][0]["url"], "https://example.com/one")
        self.assertEqual(len(result["steps"]), 2)
        self.assertEqual(
            sorted(step["status"] for step in result["steps"]),
            ["completed", "failed"],
        )


if __name__ == "__main__":
    unittest.main()
