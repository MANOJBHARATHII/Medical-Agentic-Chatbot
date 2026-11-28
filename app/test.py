import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import agent
from app import knowledge
from app.config import settings


def groq_response(content):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
    )


class AgentWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.groq_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=Mock()))
        )
        self.client_patch = patch(
            "app.agent.client",
            return_value=(None, self.groq_client),
        )
        self.search_patch = patch("app.agent.search_kb", return_value=[])
        self.client_patch.start()
        self.search_kb = self.search_patch.start()
        self.addCleanup(self.client_patch.stop)
        self.addCleanup(self.search_patch.stop)

    def test_retrieves_reference_before_answering_when_planner_requests_it(self):
        self.groq_client.chat.completions.create.side_effect = [
            groq_response(json.dumps({
                "needs_retrieval": True,
                "search_query": "headache causes",
            })),
            groq_response("Common causes are listed in the reference (page 4)."),
        ]
        self.search_kb.return_value = [
            {"page": 4, "text": "Reference about headaches.", "source": "test"}
        ]

        answer = agent.respond(
            [{"role": "user", "content": "What causes headaches?"}],
            use_knowledge=True,
        )

        self.assertIn("page 4", answer)
        self.search_kb.assert_called_once_with("headache causes")
        self.assertEqual(self.groq_client.chat.completions.create.call_count, 2)
        final_messages = self.groq_client.chat.completions.create.call_args_list[1].kwargs["messages"]
        self.assertIn("Reference about headaches.", final_messages[0]["content"])

    def test_skips_planner_and_retrieval_when_knowledge_is_disabled(self):
        self.groq_client.chat.completions.create.return_value = groq_response("Hello.")

        answer = agent.respond(
            [{"role": "user", "content": "Hello"}],
            use_knowledge=False,
        )

        self.assertEqual(answer, "Hello.")
        self.search_kb.assert_not_called()
        self.groq_client.chat.completions.create.assert_called_once()

    def test_skips_retrieval_when_planner_says_it_is_not_needed(self):
        self.groq_client.chat.completions.create.side_effect = [
            groq_response(json.dumps({
                "needs_retrieval": False,
                "search_query": "",
            })),
            groq_response("Hello."),
        ]

        answer = agent.respond([{"role": "user", "content": "Hello"}])

        self.assertEqual(answer, "Hello.")
        self.search_kb.assert_not_called()
        self.assertEqual(self.groq_client.chat.completions.create.call_count, 2)

    def test_image_request_uses_vision_model_and_image_content(self):
        self.groq_client.chat.completions.create.return_value = groq_response(
            "I cannot diagnose an image."
        )

        agent.respond(
            [{"role": "user", "content": "What is shown here?"}],
            image_url="data:image/png;base64,AAAA",
            use_knowledge=False,
        )

        request = self.groq_client.chat.completions.create.call_args.kwargs
        self.assertEqual(request["model"], settings.vision_model)
        user_content = request["messages"][-1]["content"]
        self.assertEqual(user_content[0]["type"], "text")
        self.assertEqual(user_content[1]["type"], "image_url")

    def test_requires_a_user_message(self):
        with self.assertRaisesRegex(ValueError, "At least one user message"):
            agent.respond([{"role": "assistant", "content": "How can I help?"}])

    def test_rejects_malformed_retrieval_plan(self):
        self.groq_client.chat.completions.create.return_value = groq_response(
            '{"needs_retrieval": "yes", "search_query": "test"}'
        )

        with self.assertRaisesRegex(RuntimeError, "invalid shape"):
            agent.respond([{"role": "user", "content": "A health question"}])


class KnowledgeTests(unittest.TestCase):
    def test_client_returns_pinecone_and_groq_clients(self):
        knowledge.client.cache_clear()
        self.addCleanup(knowledge.client.cache_clear)

        with (
            patch("app.knowledge.pinecone.Pinecone") as pinecone_client,
            patch("app.knowledge.Groq") as groq_client,
        ):
            result = knowledge.client()

        self.assertEqual(result, (pinecone_client.return_value, groq_client.return_value))
        pinecone_client.assert_called_once_with(api_key=settings.PINECONE_API_KEY)
        groq_client.assert_called_once_with(api_key=settings.GROQ_API_KEY)

    def test_creates_index_using_configured_embedding_dimension(self):
        pinecone_client = Mock()
        pinecone_client.has_index.return_value = False
        embedding_model = Mock()
        embedding_model.get_sentence_embedding_dimension.return_value = 384
        serverless_spec = object()

        with (
            patch("app.knowledge.client", return_value=(pinecone_client, None)),
            patch("app.knowledge.embedding_model", return_value=embedding_model),
            patch("app.knowledge.pinecone.ServerlessSpec", return_value=serverless_spec),
        ):
            result = knowledge.ensure_index()

        self.assertIs(result, pinecone_client.Index.return_value)
        pinecone_client.create_index.assert_called_once_with(
            name=settings.PINECONE_INDEX,
            dimension=384,
            metric="cosine",
            spec=serverless_spec,
        )

    def test_embed_returns_local_model_vectors(self):
        embedding_model = Mock()
        embedding_model.encode.return_value.tolist.return_value = [[0.1, 0.2]]

        with patch("app.knowledge.embedding_model", return_value=embedding_model):
            vectors = knowledge.embed(["a medical question"])

        self.assertEqual(vectors, [[0.1, 0.2]])
        embedding_model.encode.assert_called_once_with(["a medical question"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
