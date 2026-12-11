"""Exercise automatic personal background schedules and delivery."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableLambda
from managed_deepagents import ScheduleNotFoundError

from dreaming import DREAM_PROMPT, DREAMING
from heartbeat import HEARTBEAT, HEARTBEAT_PROMPT, RETIRED
from middleware.per_user_schedules import PerUserSchedulesMiddleware

ensure_personal_schedules = PerUserSchedulesMiddleware(
    schedules=[HEARTBEAT, DREAMING], retired=RETIRED
)


class Schedules:
    def __init__(self, old=()):
        self.items = {item["id"]: item for item in old}

    async def create(self, *, key, if_exists, **kwargs):
        assert if_exists == "do_nothing"
        await asyncio.sleep(0)
        return self.items.setdefault(key, {"id": key, "key": key, **kwargs})

    async def list(self, *, owner, limit, offset):
        assert owner == {"type": "user"}
        items = list(self.items.values())[offset : offset + limit]
        end = offset + limit
        return {"items": items, "next_offset": end if end < len(self.items) else None}

    async def delete(self, id, *, owner):
        assert owner == {"type": "user"}
        await asyncio.sleep(0)
        if self.items.pop(id, None) is None:
            raise ScheduleNotFoundError


def runtime(channel=None, *, kind="person", user="alice", schedules=None):
    return SimpleNamespace(
        server_info=SimpleNamespace(principal=SimpleNamespace(kind=kind, id=user)),
        thread=SimpleNamespace(origin=channel),
        schedules=schedules if schedules is not None else Schedules(),
    )


DM = {
    "name": "slack",
    "provider": "slack",
    "transport": "trigger_server",
    "source_thread_key": "slack:v1:T123:A123:D123:1.0",
    "raw_event": {"channel_type": "im"},
    "target": {"address": {"conversation_id": "D123", "thread_id": "1.0"}},
}


class HeartbeatTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.route = patch(
            "tools.owner.current_run_thread", side_effect=lambda r, _: r.thread
        )
        self.route.start()
        self.addCleanup(self.route.stop)

    async def run_hook(self, value, *, scheduled=False):
        async def invoke(state):
            return await ensure_personal_schedules.abefore_agent(state, value)

        return await RunnableLambda(invoke).ainvoke(
            {"messages": []},
            config={
                "configurable": {
                    "thread_id": "alice-dm-thread",
                    "langgraph_auth_user": {"mda_scheduled_run": scheduled},
                },
                "metadata": {"mda_managed": scheduled},
            },
        )

    async def test_first_dm_and_concurrent_repeats_create_one_of_each_schedule(self):
        value = runtime(DM)
        await asyncio.gather(*(self.run_hook(value) for _ in range(8)))
        self.assertEqual(
            value.schedules.items,
            {
                key: {
                    "id": key,
                    "key": key,
                    "owner": {"type": "user"},
                    "cron": cron,
                    "timezone": timezone,
                    "new_thread": True,
                    "prompt": prompt,
                }
                for key, cron, timezone, prompt in [
                    ("heartbeat-v2", "0 * * * *", "UTC", HEARTBEAT_PROMPT),
                    ("dreaming", "0 2 * * *", "America/Los_Angeles", DREAM_PROMPT),
                ]
            },
        )

    async def test_shared_missing_and_service_contexts_do_not_access_schedules(self):
        for channel, kind in [
            (None, "person"),
            ({"provider": "slack", "raw_event": {"channel_type": "channel"}}, "person"),
            ({"provider": "slack", "raw_event": {"channel_type": "group"}}, "person"),
            ({"provider": "slack", "raw_event": {"channel_type": "mpim"}}, "person"),
            ({"provider": "slack"}, "person"),
            (DM, "service"),
        ]:
            with self.subTest(channel=channel, kind=kind):
                schedules = SimpleNamespace(create=AsyncMock())
                await self.run_hook(runtime(channel, kind=kind, schedules=schedules))
                schedules.create.assert_not_awaited()
        value = runtime(DM)
        value.server_info = None
        await self.run_hook(value)
        self.assertEqual(value.schedules.items, {})

    async def test_scheduled_runs_cannot_create_schedules(self):
        schedules = SimpleNamespace(create=AsyncMock())
        await self.run_hook(runtime(DM, schedules=schedules), scheduled=True)
        schedules.create.assert_not_awaited()

    async def test_replaced_schedules_are_deleted_and_others_kept(self):
        old = [
            {"id": "keyed-heartbeat", "key": "heartbeat", "metadata": {}},
            {"id": "old-heartbeat", "key": None, "metadata": {"kind": "heartbeat"}},
            {"id": "old-dreaming", "key": None, "metadata": {"kind": "dreaming"}},
            {"id": "playbook", "key": None, "metadata": {"kind": "playbook"}},
            {"id": "reminder", "key": None, "metadata": {}},
        ]
        value = runtime(DM, schedules=Schedules(old))
        await asyncio.gather(*(self.run_hook(value) for _ in range(4)))
        self.assertEqual(
            set(value.schedules.items),
            {"heartbeat-v2", "dreaming", "playbook", "reminder"},
        )

    async def test_each_person_gets_their_own_schedules(self):
        alice, bob = runtime(DM), runtime(DM, user="bob")
        await asyncio.gather(self.run_hook(alice), self.run_hook(bob))
        self.assertEqual(len(alice.schedules.items), 2)
        self.assertEqual(len(bob.schedules.items), 2)
