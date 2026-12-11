"""Per-user schedules, created just in time on each person's Slack DM."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from langchain.agents.middleware import AgentMiddleware, AgentState, hook_config
from langchain.messages import AIMessage
from langgraph.config import get_config
from managed_deepagents import ManagedRuntime, ScheduleNotFoundError
from typing_extensions import override

from slack_conversation import is_trusted_schedule_delivery_run
from tools import owner as ownership

USER = {"type": "user"}
#: Schedule metadata: the UTC date of the person's latest DM.
LAST_DM = "last_dm"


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
        idle_days: Delete the schedule after this many days without a DM from its
            person. Their next DM creates it again.
    """

    key: str
    cron: str
    timezone: str
    prompt: str
    new_thread: bool = False
    idle_days: int | None = None


class PerUserSchedulesMiddleware(AgentMiddleware):
    """Gives each person their own copy of a set of schedules.

    Before the model runs on a person's one-on-one Slack DM, this middleware makes
    sure they have exactly one of each schedule: it creates any that are missing,
    owned by that person so each run has their memory and apps. Existing schedules
    are left as they are, including paused ones. It deletes the person's schedules
    under a `retired` key, and those from before keys whose `metadata["kind"]` is a
    current or retired key. Channels, group DMs, scheduled runs and runs without a
    person are skipped.

    A schedule with `idle_days` stores the date of the person's latest DM. When it
    fires after that many days without one, it deletes itself and ends quietly.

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
        self._idle_days = {s.key: s.idle_days for s in schedules if s.idle_days}

    @hook_config(can_jump_to=["end"])
    @override
    async def abefore_agent(
        self, state: AgentState, runtime: ManagedRuntime
    ) -> dict[str, Any] | None:
        """Set up this person's schedules on their DM, or stop an idle one's run.

        Args:
            state: The current agent state. Unused.
            runtime: The managed runtime, for the caller and the schedules API.

        Returns:
            A jump to the end with a quiet reply if an idle schedule deleted itself,
            else `None`.
        """
        if not _is_person(runtime):
            return None
        config = get_config()
        configurable = config.get("configurable") or {}
        metadata = config.get("metadata") or {}
        if is_trusted_schedule_delivery_run(configurable, metadata):
            return await self._stop_if_idle(runtime, metadata)
        if ownership.private(runtime) and configurable.get("thread_id"):
            await self._set_up(runtime)
        return None

    async def _set_up(self, runtime: ManagedRuntime) -> None:
        """Create missing schedules, record this DM and delete replaced schedules."""
        today = _today().isoformat()
        for schedule in self.schedules:
            item = await runtime.schedules.create(
                owner=USER,
                cron=schedule.cron,
                timezone=schedule.timezone,
                new_thread=schedule.new_thread,
                prompt=schedule.prompt,
                metadata={LAST_DM: today} if schedule.idle_days else {},
                key=schedule.key,
                if_exists="do_nothing",
            )
            stored = item.get("metadata") or {}
            if schedule.idle_days and stored.get(LAST_DM) != today:
                patch = {"metadata": {**stored, LAST_DM: today}}
                try:
                    await runtime.schedules.update(item["id"], patch, owner=USER)
                except ScheduleNotFoundError:
                    pass  # a concurrent DM deleted it
        for schedule in await _list(runtime):
            if self._replaced(schedule):
                await _delete(runtime, schedule["id"])

    async def _stop_if_idle(
        self, runtime: ManagedRuntime, metadata: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """Delete the firing schedule and end its run if its person stopped DMing."""
        key = metadata.get("mda_schedule_key")
        if (idle_days := self._idle_days.get(key)) is None:
            return None
        item = next((s for s in await _list(runtime) if s.get("key") == key), None)
        last = (item.get("metadata") or {}).get(LAST_DM) if item else None
        if not isinstance(last, str):
            return None
        if (_today() - date.fromisoformat(last)).days < idle_days:
            return None
        await _delete(runtime, item["id"])
        return {"jump_to": "end", "messages": [AIMessage("[quiet]")]}

    def _replaced(self, schedule: dict) -> bool:
        if schedule.get("key") is not None:
            return schedule["key"] in self.retired
        return (schedule.get("metadata") or {}).get("kind") in self._kinds


def _is_person(runtime: ManagedRuntime) -> bool:
    """Whether this run runs as a person, whose schedules `USER` names."""
    person = runtime.server_info.principal if runtime.server_info else None
    return person is not None and person.kind == "person"


def _today() -> date:
    return datetime.now(UTC).date()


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
