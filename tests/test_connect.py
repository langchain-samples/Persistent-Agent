"""connect_apps: what it tells the model for each Tool Gateway answer."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from tools import connect

SERVERS = [
    {"id": "gh", "name": "GitHub", "connected": False},
    {"id": "gm", "name": "Gmail", "connected": True},
    {"id": "li", "name": "Linear", "connected": False},
]


def handler(request: httpx.Request) -> httpx.Response:
    if request.method == "GET":
        return httpx.Response(200, json={"items": SERVERS})
    server = request.url.path.rsplit("/", 1)[1]
    return httpx.Response(
        201, json={"slug": server, "verification_url": f"https://sign.in/{server}"}
    )


def run(apps=None, *, kit="me", private=True):
    client = httpx.AsyncClient
    with (
        patch.object(connect, "KIT_ID", kit),
        patch.object(connect, "private", return_value=private),
        patch.object(
            connect, "connecting_caller", return_value=SimpleNamespace(context=None)
        ),
        patch.object(
            connect,
            "tool_gateway_context",
            return_value=SimpleNamespace(base_url="https://api.test/"),
        ),
        patch.object(connect, "langsmith_headers", return_value={}),
        patch.object(
            connect.httpx,
            "AsyncClient",
            lambda **kw: client(transport=httpx.MockTransport(handler), **kw),
        ),
    ):
        return asyncio.run(connect.connect_apps.coroutine(None, apps))


class ConnectApps(unittest.TestCase):
    def test_lists_connected_and_available_without_apps(self):
        self.assertEqual(run(), "Connected: Gmail.\nCan connect: GitHub, Linear.")

    def test_links_only_the_apps_asked_for_in_any_case(self):
        result = run(["github"])
        self.assertIn("Sign in to GitHub: https://sign.in/gh", result)
        self.assertNotIn("Linear", result)

    def test_names_apps_it_does_not_know(self):
        result = run(["Notion", "GitHub"])
        self.assertIn("Sign in to GitHub", result)
        self.assertIn("No app called Notion. Can connect: GitHub, Linear.", result)

    def test_an_app_already_connected_gets_no_link(self):
        self.assertEqual(run(["Gmail"]), "Connected: Gmail.")

    def test_no_links_outside_the_dm(self):
        self.assertEqual(
            run(["GitHub"], private=False),
            "Sign-in links only go out in the person's DM.",
        )

    def test_needs_a_kit(self):
        self.assertIn("isn't a tool kit's MCP URL", run(kit=""))


if __name__ == "__main__":
    unittest.main()
