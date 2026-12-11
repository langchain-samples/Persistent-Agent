import os
import unittest
from unittest.mock import patch

from langchain_anthropic import ChatAnthropic

from models import chat_model


class ChatModel(unittest.TestCase):
    def test_gateway_anthropic_uses_the_anthropic_api(self):
        env = {"LANGSMITH_API_KEY": "ls-key"}
        with patch.dict(os.environ, env, clear=True):
            model = chat_model("langsmith:anthropic/claude-opus-5-5")
        self.assertIsInstance(model, ChatAnthropic)
        self.assertEqual(model.model, "claude-opus-5-5")
        self.assertEqual(
            model.anthropic_api_url, "https://gateway.smith.langchain.com/anthropic"
        )
        self.assertEqual(model.anthropic_api_key.get_secret_value(), "ls-key")

    def test_gateway_url_and_key_overrides(self):
        env = {
            "LANGSMITH_API_KEY": "ls-key",
            "LANGSMITH_GATEWAY_API_KEY": "gw-key",
            "LANGSMITH_GATEWAY": "https://gateway.example.com/",
        }
        with patch.dict(os.environ, env, clear=True):
            model = chat_model("langsmith:anthropic/claude-haiku-5-5")
        self.assertEqual(
            model.anthropic_api_url, "https://gateway.example.com/anthropic"
        )
        self.assertEqual(model.anthropic_api_key.get_secret_value(), "gw-key")
