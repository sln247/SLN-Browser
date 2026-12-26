import os
import unittest
from unittest.mock import Mock, patch

import agent_hybrid


def api_response(output):
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"output": output}
    return response


class AgentScrollToolTests(unittest.TestCase):
    def test_scroll_tool_is_only_advertised_when_backend_supports_it(self):
        final = {"type": "message", "content": [{"type": "output_text", "text": "done"}]}
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            with patch.object(agent_hybrid.requests, "post", return_value=api_response([final])) as post:
                agent_hybrid.run_hybrid_agent("research", lambda q, n: [], lambda url: {})
        tool_names = [tool["name"] for tool in post.call_args.kwargs["json"]["tools"]]
        self.assertNotIn("scroll_page", tool_names)


if __name__ == "__main__":
    unittest.main()
