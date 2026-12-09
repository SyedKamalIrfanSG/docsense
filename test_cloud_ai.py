import json
import unittest
from io import BytesIO
from urllib.error import HTTPError, URLError
from unittest.mock import patch

import cloud_ai


API_KEY = "test-key"


class CloudAITests(unittest.TestCase):
    def test_sends_optional_sources_to_free_router(self):
        response = BytesIO(json.dumps({
            "model": "provider/model:free",
            "choices": [{"message": {"content": (
                "The kernel manages memory [1].\n\n"
                "Suggested questions:\n"
                "- How does a kernel schedule processes?\n"
                "- What is virtual memory?\n"
                "- How do kernels interact with hardware?\n"
            )}}],
        }).encode())
        history = [{"role": "user", "content": "What does it manage?"}]
        sources = [{"filename": "notes.docx", "location": "Section 1", "text": "The kernel manages memory."}]
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": API_KEY}):
            with patch("cloud_ai.urlopen", return_value=response) as urlopen:
                answer, suggestions = cloud_ai.answer("What does the kernel manage?", sources, history)

        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode())
        self.assertEqual(request.full_url, cloud_ai.API_URL)
        self.assertEqual(request.get_header("Authorization"), f"Bearer {API_KEY}")
        self.assertEqual(payload["model"], "openrouter/free")
        self.assertEqual(payload["max_tokens"], 4096)
        self.assertEqual(payload["provider"], {"data_collection": "deny"})
        self.assertIn("general-purpose assistant", payload["messages"][0]["content"])
        self.assertIn("general knowledge", payload["messages"][0]["content"])
        self.assertIn("The kernel manages memory.", payload["messages"][0]["content"])
        self.assertEqual(payload["messages"][-2:], history + [
            {"role": "user", "content": "What does the kernel manage?"}
        ])
        self.assertEqual(answer, "The kernel manages memory [1].")
        self.assertEqual(len(suggestions), 3)
        self.assertEqual(suggestions[0], "How does a kernel schedule processes?")

    def test_answers_general_questions_without_document_sources(self):
        response = BytesIO(json.dumps({
            "choices": [{"message": {"content": (
                "A black hole is a region of spacetime with gravity so strong that light cannot escape.\n\n"
                "Suggested questions:\n"
                "- How do black holes form?\n"
                "- What is an event horizon?\n"
                "- Can black holes evaporate?\n"
            )}}],
        }).encode())
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": API_KEY}):
            with patch("cloud_ai.urlopen", return_value=response) as urlopen:
                answer, suggestions = cloud_ai.answer("What is a black hole?", [], [])

        payload = json.loads(urlopen.call_args.args[0].data.decode())
        self.assertIn("No relevant document excerpts are available.", payload["messages"][0]["content"])
        self.assertEqual(
            answer,
            "A black hole is a region of spacetime with gravity so strong that light cannot escape.",
        )
        self.assertEqual(len(suggestions), 3)

    def test_keeps_answer_and_adds_suggestions_when_model_omits_them(self):
        response = BytesIO(json.dumps({
            "choices": [{"message": {"content": "Here is an answer without suggestions."}}],
        }).encode())
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": API_KEY}), \
             patch("cloud_ai.urlopen", return_value=response):
            answer, suggestions = cloud_ai.answer("Question", [], [])

        self.assertEqual(answer, "Here is an answer without suggestions.")
        self.assertEqual(suggestions, cloud_ai.FALLBACK_SUGGESTIONS)

    def test_parses_markdown_follow_up_heading_and_numbered_suggestions(self):
        response = BytesIO(json.dumps({
            "choices": [{"message": {"content": (
                "A concise answer.\n\n"
                "### Follow-up questions\n"
                "1. How does this work?\n"
                "2. Can you give an example?\n"
                "3. Why is it useful?\n"
            )}}],
        }).encode())
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": API_KEY}), \
             patch("cloud_ai.urlopen", return_value=response):
            answer, suggestions = cloud_ai.answer("Question", [], [])

        self.assertEqual(answer, "A concise answer.")
        self.assertEqual(len(suggestions), 3)
        self.assertEqual(suggestions[-1], "Why is it useful?")

    def test_handles_reasoning_budget_exhaustion_with_actionable_error(self):
        response = BytesIO(json.dumps({
            "choices": [{
                "message": {"content": "", "reasoning": "not shown to the user"},
                "finish_reason": "length",
            }],
        }).encode())
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": API_KEY}), \
             patch("cloud_ai.urlopen", return_value=response):
            with self.assertRaisesRegex(cloud_ai.CloudAIError, "token limit while reasoning"):
                cloud_ai.answer("Question", [], [])

    def test_reads_text_content_parts(self):
        response = BytesIO(json.dumps({
            "choices": [{"message": {"content": [
                {"type": "text", "text": "A concise answer.\n\n"},
                {"type": "text", "text": "Suggested questions:\n- How does it work?\n- Why does it matter?\n- Can you give an example?\n"},
            ]}}],
        }).encode())
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": API_KEY}), \
             patch("cloud_ai.urlopen", return_value=response):
            answer, suggestions = cloud_ai.answer("Question", [], [])

        self.assertEqual(answer, "A concise answer.")
        self.assertEqual(len(suggestions), 3)

    def test_requires_api_key_without_contacting_provider(self):
        with patch.dict("os.environ", {}, clear=True), patch("cloud_ai.urlopen") as urlopen:
            with self.assertRaisesRegex(cloud_ai.CloudAIError, "OPENROUTER_API_KEY"):
                cloud_ai.answer("Question", [], [])
        urlopen.assert_not_called()

    def test_reports_rate_limit(self):
        error = HTTPError(cloud_ai.API_URL, 429, "rate limited", {}, None)
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": API_KEY}), \
             patch("cloud_ai.urlopen", side_effect=error):
            with self.assertRaisesRegex(cloud_ai.CloudAIError, "request limit"):
                cloud_ai.answer("Question", [], [])

    def test_reports_provider_connection_error(self):
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": API_KEY}), \
             patch("cloud_ai.urlopen", side_effect=URLError("connection refused")):
            with self.assertRaisesRegex(cloud_ai.CloudAIError, "Could not reach OpenRouter"):
                cloud_ai.answer("Question", [], [])


if __name__ == "__main__":
    unittest.main()
