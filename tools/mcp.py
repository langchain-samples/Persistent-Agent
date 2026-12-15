"""Tool Gateway: the person's tools, searched rather than all loaded.

Tools run as the person talking, with their accounts; TOOLS_PROFILE runs them as a
profile's accounts instead. Without TOOLS_MCP_URL, the agent uses the me kit: every tool
the person can use, including LangSmith's built-in servers, with no kit to create. Set
TOOLS_MCP_URL to a saved kit's MCP URL to give the agent only that kit's tools.

Docs:
- https://docs.langchain.com/langsmith/python/managed-agents-mcp-connectors
- https://docs.langchain.com/langsmith/tool-gateway-tool-kits#use-the-me-kit
"""

import os

from managed_deepagents import define_mcp
from managed_deepagents._langsmith_env import resolve_langsmith_endpoint
from managed_deepagents._langsmith_urls import platform_api_base

TOOLS_PROFILE = os.environ.get("TOOLS_PROFILE", "")
_custom_url = os.environ.get("TOOLS_MCP_URL", "")
# A value that isn't a URL, such as the placeholder from .env.example, means the me kit.
# The me kit is on the deployment's own LangSmith API, so it follows its region.
TOOLS_MCP_URL = (
    _custom_url
    if _custom_url.startswith(("https://", "http://"))
    else f"{platform_api_base(resolve_langsmith_endpoint())}/v1/managed-tools/kits/me/mcp"
)

mcp = define_mcp(
    servers={
        "tools": {
            "transport": "http",
            "url": f"{TOOLS_MCP_URL.split('?')[0]}?mode=search",
            "auth": {"type": "langsmith", "profile": TOOLS_PROFILE}
            if TOOLS_PROFILE
            else "langsmith",
        }
    },
    # Without the Tool Gateway (a plan or region that lacks it), the me kit fails to
    # load: answer without tools rather than not at all. A kit you set must load.
    throw_on_load_error=TOOLS_MCP_URL == _custom_url,
)
