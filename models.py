"""Chat models from `provider:model` names, as in `AGENT_MODEL`."""

import os

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel

GATEWAY = "https://gateway.smith.langchain.com"
GATEWAY_ANTHROPIC = "langsmith:anthropic/"


def chat_model(name: str, **kwargs) -> BaseChatModel:
    """Build `name` with `init_chat_model`.

    `langsmith:anthropic/...` models use the Gateway's Anthropic API. `init_chat_model`
    would send them through its OpenAI Responses API, where Anthropic prompt caching
    does not apply.
    """
    if not name.startswith(GATEWAY_ANTHROPIC):
        return init_chat_model(name, **kwargs)
    gateway = os.environ.get("LANGSMITH_GATEWAY", "")
    base = gateway.rstrip("/") if gateway.startswith("http") else GATEWAY
    return init_chat_model(
        f"anthropic:{name.removeprefix(GATEWAY_ANTHROPIC)}",
        base_url=f"{base}/anthropic",
        api_key=os.environ.get("LANGSMITH_GATEWAY_API_KEY")
        or os.environ["LANGSMITH_API_KEY"],
        **kwargs,
    )
