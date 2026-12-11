"""Each person's hourly heartbeat: advances their goals and, rarely, offers help.

It runs as the person, in a new DM message each working hour, and is created on their
first DM by middleware/per_user_schedules.py. After more than 3 working days without
a DM it pauses itself; their next DM resumes it.
"""

import os
from zoneinfo import ZoneInfo

from middleware.per_user_schedules import PersonalSchedule

#: Working hours: on the hour, 09:00 to 17:00, Monday to Friday.
WORKING_HOURS = "0 9-17 * * 1-5"
TIMEZONE = os.environ.get("HEARTBEAT_TIMEZONE") or "America/Los_Angeles"
ZoneInfo(TIMEZONE)  # fail at startup on an unknown timezone

HEARTBEAT_PROMPT = """Hourly heartbeat: be a helpful work assistant. Follow
the goals skill to advance active goals within existing approvals and follow-up
timing. Even without active goals, occasionally consider a concrete offer to help
with recent work visible in memory or a relevant available playbook.
Follow the skill's attention budget and personal proactivity preferences: offers
are rare, not an every-tick or daily quota. Never repeat ignored or declined offers,
pretend to see activity you cannot access, or treat an offer as permission to act.
Report meaningful progress, completion, a blocker needing the person, or one timely
suggestion that passes those rules. Otherwise reply exactly [quiet]. This is an
automated run, not a new person's first message; do not onboard."""

# "heartbeat" was the same-thread heartbeat, bound to the old single DM thread.
RETIRED = ("heartbeat",)

HEARTBEAT = PersonalSchedule(
    "heartbeat-v2",
    WORKING_HOURS,
    TIMEZONE,
    HEARTBEAT_PROMPT,
    new_thread=True,
    idle_working_days=3,
)
