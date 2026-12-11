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

from slack_conversation import continuous_dm, is_trusted_schedule_delivery_run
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
        new_thread: Start a new thread each run instead of continuing the DM.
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
    keep their paused state, but get the current cron and timezone. It deletes the
    person's schedules from before keys, whose `metadata["kind"]` is a current key.
    Channels, group DMs, scheduled runs and runs without a person are skipped.

    A schedule with `idle_working_days` stores the date of the person's latest DM.
    When it fires after more than that many working days without one, it pauses
    itself and ends quietly. Their next DM resumes it; a pause they chose stays. A
    schedule without a date, from before this, gets the current timing and starts
    counting from its next run.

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

    def __init__(self, *, schedules: Sequence[PersonalSchedule]) -> None:
        """Initialize the per-user schedules middleware.

        Args:
            schedules: The schedules every person gets. Keys must be unique.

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
        self._keys = frozenset(keys)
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
        if _persons_dm(runtime, configurable):
            await self._set_up(runtime)
        return None

    async def _set_up(self, runtime: ManagedRuntime) -> None:
        """Create or update schedules, record this DM and delete duplicates."""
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
            patch = _timing_patch(schedule, item)
            stored = item.get("metadata") or {}
            if idle and (stored.get(LAST_DM) != today or stored.get(IDLE)):
                patch["metadata"] = {**stored, LAST_DM: today, IDLE: False}
                if stored.get(IDLE):
                    patch["paused"] = False
            if patch:
                await _update(runtime, item["id"], patch)
        for schedule in await _list(runtime):
            if schedule.get("key") is None and _kind(schedule) in self._keys:
                await _delete(runtime, schedule["id"])

    async def _pause_if_idle(
        self, runtime: ManagedRuntime, metadata: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """Pause the firing schedule and end its run if its person stopped DMing.

        A schedule from before keys is matched by `metadata["kind"]`. Of a person's
        copies of one schedule, the keyed one, else the oldest, is kept and the
        others are deleted. A run of a copy from before keys then ends quietly,
        since it may be a deleted one.
        """
        key = metadata.get("mda_schedule_key")
        from_before_keys = key is None
        if from_before_keys:
            key = metadata.get("kind")
        if (schedule := self._idle.get(key)) is None:
            return None
        items = await _list(runtime)
        keyed = [s for s in items if s.get("key") == key]
        older = sorted(
            (s for s in items if s.get("key") is None and _kind(s) == key),
            key=lambda s: s["id"],
        )
        copies = keyed + older
        if not copies:
            return None
        item, duplicates = copies[0], copies[1:]
        for duplicate in duplicates:
            await _delete(runtime, duplicate["id"])
        if await _pause_or_count(runtime, schedule, item) or (
            from_before_keys and duplicates
        ):
            return {"jump_to": "end", "messages": [AIMessage("[quiet]")]}
        return None


async def _pause_or_count(
    runtime: ManagedRuntime, schedule: PersonalSchedule, item: Mapping[str, Any]
) -> bool:
    """Pause `item` if its person stopped DMing; return whether it paused.

    An item without a date, from before dates were kept, gets the current timing
    and starts counting today.
    """
    stored = item.get("metadata") or {}
    today = _today(schedule.timezone)
    last = stored.get(LAST_DM)
    if not isinstance(last, str):
        patch = _timing_patch(schedule, item)
        patch["metadata"] = {**stored, LAST_DM: today.isoformat(), IDLE: False}
        await _update(runtime, item["id"], patch)
        return False
    since = working_days_between(date.fromisoformat(last), today)
    if since <= (schedule.idle_working_days or 0):
        return False
    patch = {"paused": True, "metadata": {**stored, IDLE: True}}
    await _update(runtime, item["id"], patch)
    return True


def _kind(schedule: Mapping[str, Any]) -> object:
    return (schedule.get("metadata") or {}).get("kind")


def _persons_dm(runtime: ManagedRuntime, configurable: Mapping[str, Any]) -> bool:
    """Whether this run is the person talking in their own continuous DM."""
    if not ownership.private(runtime) or not configurable.get("thread_id"):
        return False
    origin = ownership.current_run_thread(runtime, configurable).origin
    return continuous_dm(origin) is not None


def _timing_patch(schedule: PersonalSchedule, item: Mapping[str, Any]) -> dict:
    """The update that gives `item` the schedule's current cron and timezone."""
    if (item.get("cron"), item.get("timezone")) == (schedule.cron, schedule.timezone):
        return {}
    return {"cron": schedule.cron, "timezone": schedule.timezone}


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
