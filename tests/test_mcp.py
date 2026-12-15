"""Which Tool Gateway kit the agent loads, from TOOLS_MCP_URL and the region."""

import importlib
import os
import unittest
from unittest.mock import patch

from tools import mcp


def load(**env):
    with patch.dict(os.environ, env, clear=True):
        return importlib.reload(mcp)


class ToolsMcpUrl(unittest.TestCase):
    def tearDown(self):
        load()

    def test_me_kit_by_default_and_answers_if_it_fails(self):
        module = load()
        self.assertEqual(
            module.TOOLS_MCP_URL,
            "https://api.smith.langchain.com/v1/managed-tools/kits/me/mcp",
        )
        self.assertFalse(module.mcp.config["throw_on_load_error"])

    def test_me_kit_follows_the_region(self):
        module = load(LANGSMITH_ENDPOINT="https://eu.api.smith.langchain.com")
        self.assertTrue(module.TOOLS_MCP_URL.startswith("https://eu.api.smith."))

    def test_placeholder_from_env_example_means_the_me_kit(self):
        module = load(TOOLS_MCP_URL="<your-tool-kit-mcp-url>")
        self.assertTrue(module.TOOLS_MCP_URL.endswith("/kits/me/mcp"))

    def test_a_kit_you_set_is_searched_and_must_load(self):
        url = "https://api.smith.langchain.com/v1/managed-tools/kits/abc/mcp?x=1"
        module = load(TOOLS_MCP_URL=url)
        server = module.mcp.config["servers"]["tools"]
        self.assertEqual(server["url"], url.split("?")[0] + "?mode=search")
        self.assertTrue(module.mcp.config["throw_on_load_error"])


if __name__ == "__main__":
    unittest.main()
