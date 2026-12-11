"""Exercise automatic personal background schedules and delivery."""

import asyncio
import importlib
import os
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableLambda
from managed_deepagents import ScheduleNotFoundError

import heartbeat
from dreaming import DREAM_PROMPT, DREAMING
from heartbeat import HEARTBEAT, HEARTBEAT_PROMPT
from middleware.per_user_schedules import (
    PerUserSchedulesMiddleware,
    working_days_between,
)

ensure_personal_schedules = PerUserSchedulesMiddleware(schedules=[HEARTBEAT, DREAMING])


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

    async def update(self, id, patch, *, owner):
        assert owner == {"type": "user"}
        if id not in self.items:
            raise ScheduleNotFoundError
        self.items[id] = {**self.items[id], **patch}
        return self.items[id]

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
    "source_thread_key": "slack:v1:T123:A123:D123:0",
    "raw_event": {"channel_type": "im"},
    "target": {"address": {"conversation_id": "D123", "thread_id": "1.0"}},
}


TODAY = date(2026, 12, 11)


class HeartbeatTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for target, kwargs in [
            ("tools.owner.current_run_thread", {"side_effect": lambda r, _: r.thread}),
            ("middleware.per_user_schedules._today", {"return_value": TODAY}),
        ]:
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def run_hook(self, value, *, scheduled=False, key=None, kind=None):
        async def invoke(state):
            return await ensure_personal_schedules.abefore_agent(state, value)

        return await RunnableLambda(invoke).ainvoke(
            {"messages": []},
            config={
                "configurable": {
                    "thread_id": "alice-dm-thread",
                    "langgraph_auth_user": {"mda_scheduled_run": scheduled},
                },
                "metadata": {
                    "mda_managed": scheduled,
                    "mda_schedule_key": key,
                    **({"kind": kind} if kind else {}),
                },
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
                    "new_thread": key != "heartbeat",
                    "prompt": prompt,
                    "metadata": metadata,
                }
                for key, cron, timezone, prompt, metadata in [
                    (
                        "heartbeat",
                        "0 9-17 * * 1-5",
                        "America/Los_Angeles",
                        HEARTBEAT_PROMPT,
                        {"last_dm": "2026-12-11", "idle": False},
                    ),
                    (
                        "dreaming",
                        "0 2 * * *",
                        "America/Los_Angeles",
                        DREAM_PROMPT,
                        {},
                    ),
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

    async def test_scheduled_or_noncanonical_dm_cannot_create_schedules(self):
        for channel, scheduled in [
            (DM, True),
            ({**DM, "source_thread_key": "slack:v1:T123:A123:D123:1.0"}, True),
            ({**DM, "source_thread_key": "slack:v1:T123:A123:D123:1.0"}, False),
        ]:
            with self.subTest(channel=channel, scheduled=scheduled):
                schedules = SimpleNamespace(create=AsyncMock())
                await self.run_hook(
                    runtime(channel, schedules=schedules), scheduled=scheduled
                )
                schedules.create.assert_not_awaited()

    async def test_duplicates_from_before_keys_are_deleted_and_others_kept(self):
        old = [
            {"id": "old-heartbeat", "key": None, "metadata": {"kind": "heartbeat"}},
            {"id": "old-dreaming", "key": None, "metadata": {"kind": "dreaming"}},
            {"id": "playbook", "key": None, "metadata": {"kind": "playbook"}},
            {"id": "reminder", "key": None, "metadata": {}},
        ]
        value = runtime(DM, schedules=Schedules(old))
        await asyncio.gather(*(self.run_hook(value) for _ in range(4)))
        self.assertEqual(
            set(value.schedules.items),
            {"heartbeat", "dreaming", "playbook", "reminder"},
        )

    async def test_each_person_gets_their_own_schedules(self):
        alice, bob = runtime(DM), runtime(DM, user="bob")
        await asyncio.gather(self.run_hook(alice), self.run_hook(bob))
        self.assertEqual(len(alice.schedules.items), 2)
        self.assertEqual(len(bob.schedules.items), 2)

    def heartbeat(self, metadata, **fields):
        return {
            "id": "heartbeat",
            "key": "heartbeat",
            "cron": HEARTBEAT.cron,
            "timezone": HEARTBEAT.timezone,
            "paused": False,
            "metadata": metadata,
            **fields,
        }

    async def dm(self, heartbeat):
        value = runtime(DM, schedules=Schedules([heartbeat]))
        await self.run_hook(value)
        return value.schedules.items["heartbeat"]

    async def test_a_dm_records_its_date_and_resumes_only_an_idle_pause(self):
        today = {"last_dm": "2026-12-11", "idle": False}
        idle = self.heartbeat({"last_dm": "2026-12-01", "idle": True}, paused=True)
        self.assertEqual(await self.dm(idle), self.heartbeat(today))
        chosen = self.heartbeat({"last_dm": "2026-12-01", "idle": False}, paused=True)
        self.assertEqual(await self.dm(chosen), self.heartbeat(today, paused=True))

    async def test_a_dm_moves_the_heartbeat_to_the_current_hours(self):
        old = self.heartbeat(
            {"last_dm": "2026-12-11"}, cron="0 * * * *", timezone="UTC"
        )
        updated = await self.dm(old)
        self.assertEqual(
            (updated["cron"], updated["timezone"]),
            ("0 9-17 * * 1-5", "America/Los_Angeles"),
        )

    async def test_a_heartbeat_pauses_after_more_than_3_working_days_without_a_dm(self):
        # TODAY is Friday 2026-12-11.
        for last_dm, pauses in [
            ("2026-12-04", True),  # Friday: Monday to Thursday passed
            ("2026-12-07", False),  # Monday: Tuesday to Thursday passed
        ]:
            with self.subTest(last_dm=last_dm):
                metadata = {"last_dm": last_dm, "idle": False}
                value = runtime(DM, schedules=Schedules([self.heartbeat(metadata)]))
                result = await self.run_hook(value, scheduled=True, key="heartbeat")
                stored = value.schedules.items["heartbeat"]
                self.assertEqual(stored["paused"], pauses)
                if pauses:
                    self.assertTrue(stored["metadata"]["idle"])
                    self.assertEqual(result["jump_to"], "end")
                    self.assertEqual(result["messages"][0].text, "[quiet]")
                else:
                    self.assertIsNone(result)

    async def test_a_heartbeat_from_before_dates_starts_counting_on_its_next_run(self):
        old = self.heartbeat({}, cron="0 * * * *", timezone="UTC")
        value = runtime(DM, schedules=Schedules([old]))
        result = await self.run_hook(value, scheduled=True, key="heartbeat")
        self.assertIsNone(result)
        self.assertEqual(
            value.schedules.items["heartbeat"],
            self.heartbeat({"last_dm": "2026-12-11", "idle": False}),
        )

    def older(self, id, metadata=None):
        """A heartbeat from before keys."""
        return {
            "id": id,
            "key": None,
            "cron": "0 * * * *",
            "timezone": "UTC",
            "paused": False,
            "metadata": {"kind": "heartbeat", **(metadata or {})},
        }

    async def test_a_heartbeat_from_before_keys_moves_hours_and_pauses_when_idle(self):
        value = runtime(DM, schedules=Schedules([self.older("old")]))
        self.assertIsNone(await self.run_hook(value, scheduled=True, kind="heartbeat"))
        old = value.schedules.items["old"]
        self.assertEqual(
            (old["cron"], old["timezone"], old["metadata"]["last_dm"]),
            (HEARTBEAT.cron, HEARTBEAT.timezone, "2026-12-11"),
        )
        idle = self.older("idle", {"last_dm": "2026-12-04", "idle": False})
        value = runtime(DM, schedules=Schedules([idle]))
        result = await self.run_hook(value, scheduled=True, kind="heartbeat")
        self.assertEqual(result["jump_to"], "end")
        self.assertTrue(value.schedules.items["idle"]["paused"])

    async def test_copies_of_a_heartbeat_are_deleted_on_its_run(self):
        keyed = self.heartbeat({"last_dm": "2026-12-11", "idle": False})
        for kind, key, ends in [("heartbeat", None, True), (None, "heartbeat", False)]:
            with self.subTest(key=key):
                old = [self.older("old-1"), self.older("old-2")]
                value = runtime(DM, schedules=Schedules([keyed, *old]))
                result = await self.run_hook(value, scheduled=True, key=key, kind=kind)
                self.assertEqual(set(value.schedules.items), {"heartbeat"})
                self.assertEqual(result is not None, ends)

    async def test_other_scheduled_runs_never_pause(self):
        old = {
            "id": "dreaming",
            "key": "dreaming",
            "metadata": {"last_dm": "2026-01-01"},
        }
        value = runtime(DM, schedules=Schedules([old]))
        self.assertIsNone(await self.run_hook(value, scheduled=True, key="dreaming"))
        self.assertNotIn("paused", value.schedules.items["dreaming"])

    def test_working_days_between(self):
        friday = date(2026, 12, 11)
        for start, days in [
            (friday, 0),
            (date(2026, 12, 10), 0),
            (date(2026, 12, 4), 4),
        ]:
            self.assertEqual(working_days_between(start, friday), days)

    def test_heartbeat_timezone_from_the_environment(self):
        with patch.dict(os.environ, {"HEARTBEAT_TIMEZONE": "Europe/London"}):
            self.assertEqual(
                importlib.reload(heartbeat).HEARTBEAT.timezone, "Europe/London"
            )
        self.assertEqual(
            importlib.reload(heartbeat).HEARTBEAT.timezone, "America/Los_Angeles"
        )
