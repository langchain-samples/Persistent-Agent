"""Per-user schedules, created just in time on each person's Slack DM."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from langchain.agents.middleware import AgentMiddleware, AgentState, hook_config
from langchain.messages import AIMessage
from langgraph.config import get_config
from managed_deepagents import ManagedRuntime, ScheduleNotFoundError
from typing_extensions import override

from slack_conversation import is_trusted_schedule_delivery_run
from tools import owner as ownership

USER = {"type": "user"}
#: Schedule metadata: the date of the person's latest DM, in the schedule's timezone.
LAST_DM = "last_dm"
#: Schedule metadata: paused for lack of DMs, so the person's next DM resumes it.
IDLE = "idle"


@dataclass(frozen=True)
class PersonalSchedule:
    """A schedule every person gets.

    Attributes:
        key: Identifies the schedule; each person has one per key.
        cron: Standard 5-field cron expression.
        timezone: IANA timezone the cron runs in.
        prompt: What each run is asked to do.
        new_thread: Start a new thread each run instead of continuing the one it was
            created in.
        idle_working_days: Pause the schedule after more than this many full working
            days (Monday to Friday, in its timezone) without a DM from its person.
            Their next DM resumes it.
    """

    key: str
    cron: str
    timezone: str
    prompt: str
    new_thread: bool = False
    idle_working_days: int | None = None


class PerUserSchedulesMiddleware(AgentMiddleware):
    """Gives each person their own copy of a set of schedules.

    Before the model runs on a person's one-on-one Slack DM, this middleware makes
    sure they have exactly one of each schedule: it creates any that are missing,
    owned by that person so each run has their memory and apps. Existing schedules
    keep their paused state, but get the current cron and timezone. It deletes the person's schedules
    under a `retired` key, and those from before keys whose `metadata["kind"]` is a
    current or retired key. Channels, group DMs, scheduled runs and runs without a
    person are skipped.

    A schedule with `idle_working_days` stores the date of the person's latest DM.
    When it fires after more than that many working days without one, it pauses
    itself and ends quietly. Their next DM resumes it; a pause they chose stays.

    Schedules are created just in time because they must run as their person, whose
    identity is only available on that person's own request.

    Async only: the schedules API is async.

    Example:
        ```python
        from managed_deepagents import define_deep_agent

        from middleware.per_user_schedules import (
            PersonalSchedule,
            PerUserSchedulesMiddleware,
        )

        heartbeat = PersonalSchedule("heartbeat", "0 * * * *", "UTC", "Check on goals.")

        agent = define_deep_agent(
            name="assistant",
            middleware=[PerUserSchedulesMiddleware(schedules=[heartbeat])],
        )
        ```
    """

    def __init__(
        self, *, schedules: Sequence[PersonalSchedule], retired: Sequence[str] = ()
    ) -> None:
        """Initialize the per-user schedules middleware.

        Args:
            schedules: The schedules every person gets. Keys must be unique.
            retired: Keys of schedules these replace, to delete.

        Raises:
            ValueError: If `schedules` is empty or two share a key.
        """
        super().__init__()
        if not schedules:
            msg = "At least one schedule must be specified"
            raise ValueError(msg)
        keys = [schedule.key for schedule in schedules]
        if len(set(keys)) != len(keys):
            msg = f"Schedule keys must be unique, got: {keys}"
            raise ValueError(msg)
        self.schedules = tuple(schedules)
        self.retired = frozenset(retired)
        self._kinds = self.retired | set(keys)
        self._idle = {s.key: s for s in schedules if s.idle_working_days is not None}

    @hook_config(can_jump_to=["end"])
    @override
    async def abefore_agent(
        self, state: AgentState, runtime: ManagedRuntime
    ) -> dict[str, Any] | None:
        """Set up this person's schedules on their DM, or pause an idle one.

        Args:
            state: The current agent state. Unused.
            runtime: The managed runtime, for the caller and the schedules API.

        Returns:
            A jump to the end with a quiet reply if an idle schedule paused itself,
            else `None`.
        """
        if not _is_person(runtime):
            return None
        config = get_config()
        configurable = config.get("configurable") or {}
        metadata = config.get("metadata") or {}
        if is_trusted_schedule_delivery_run(configurable, metadata):
            return await self._pause_if_idle(runtime, metadata)
        if ownership.private(runtime) and configurable.get("thread_id"):
            await self._set_up(runtime)
        return None

    async def _set_up(self, runtime: ManagedRuntime) -> None:
        """Create or update schedules, record this DM and delete replaced ones."""
        for schedule in self.schedules:
            idle = schedule.idle_working_days is not None
            today = _today(schedule.timezone).isoformat()
            item = await runtime.schedules.create(
                owner=USER,
                cron=schedule.cron,
                timezone=schedule.timezone,
                new_thread=schedule.new_thread,
                prompt=schedule.prompt,
                metadata={LAST_DM: today, IDLE: False} if idle else {},
                key=schedule.key,
                if_exists="do_nothing",
            )
            patch: dict[str, Any] = {}
            if (item.get("cron"), item.get("timezone")) != (
                schedule.cron,
                schedule.timezone,
            ):
                patch |= {"cron": schedule.cron, "timezone": schedule.timezone}
            stored = item.get("metadata") or {}
            if idle and (stored.get(LAST_DM) != today or stored.get(IDLE)):
                patch["metadata"] = {**stored, LAST_DM: today, IDLE: False}
                if stored.get(IDLE):
                    patch["paused"] = False
            if patch:
                await _update(runtime, item["id"], patch)
        for schedule in await _list(runtime):
            if self._replaced(schedule):
                await _delete(runtime, schedule["id"])

    async def _pause_if_idle(
        self, runtime: ManagedRuntime, metadata: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """Pause the firing schedule and end its run if its person stopped DMing."""
        key = metadata.get("mda_schedule_key")
        if (schedule := self._idle.get(key)) is None:
            return None
        item = next((s for s in await _list(runtime) if s.get("key") == key), None)
        stored = (item.get("metadata") or {}) if item else {}
        last = stored.get(LAST_DM)
        if not isinstance(last, str):
            return None
        since = working_days_between(
            date.fromisoformat(last), _today(schedule.timezone)
        )
        if since <= schedule.idle_working_days:
            return None
        patch = {"paused": True, "metadata": {**stored, IDLE: True}}
        await _update(runtime, item["id"], patch)
        return {"jump_to": "end", "messages": [AIMessage("[quiet]")]}

    def _replaced(self, schedule: dict) -> bool:
        if schedule.get("key") is not None:
            return schedule["key"] in self.retired
        return (schedule.get("metadata") or {}).get("kind") in self._kinds


def _is_person(runtime: ManagedRuntime) -> bool:
    """Whether this run runs as a person, whose schedules `USER` names."""
    person = runtime.server_info.principal if runtime.server_info else None
    return person is not None and person.kind == "person"


def _today(timezone: str) -> date:
    return datetime.now(ZoneInfo(timezone)).date()


def working_days_between(start: date, end: date) -> int:
    """Monday-to-Friday days after `start` and before `end`."""
    days = (start + timedelta(n) for n in range(1, (end - start).days))
    return sum(day.weekday() < 5 for day in days)


async def _update(runtime: ManagedRuntime, schedule_id: str, patch: dict) -> None:
    try:
        await runtime.schedules.update(schedule_id, patch, owner=USER)
    except ScheduleNotFoundError:
        pass  # a concurrent run deleted it


async def _delete(runtime: ManagedRuntime, schedule_id: str) -> None:
    try:
        await runtime.schedules.delete(schedule_id, owner=USER)
    except ScheduleNotFoundError:
        pass  # a concurrent run deleted it


async def _list(runtime: ManagedRuntime) -> list[dict]:
    """This person's schedules, every page."""
    items, offset = [], 0
    while offset is not None:
        page = await runtime.schedules.list(owner=USER, limit=100, offset=offset)
        items += page["items"]
        offset = page["next_offset"]
    return items
