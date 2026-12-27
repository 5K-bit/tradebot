"""
Work out when, in this machine's own time, to start the bot.

Windows Task Scheduler fires at a local wall-clock time. The trading session is
defined in New York time (config.yaml: session.timezone). Those are the same
thing only on a machine set to New York, so a hardcoded "21:55" is right for
one timezone and silently hours wrong everywhere else - the bot would be
sitting idle while the session it was scheduled for opened and closed.

So the local time is computed from the session, not assumed.

Daylight saving is the awkward part. New York and most other zones change on
different dates (the United States moves on the second Sunday in March and the
first Sunday in November; Europe on the last Sundays in March and October), so
for a few weeks each year the gap between them is an hour different from usual.
A weekly scheduled task fires at a fixed local time and cannot follow that.
`next_shift` finds the date it stops lining up, so the script can say so rather
than let it drift unnoticed.
"""
import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml


def local_start(session_tz, start_hhmm, lead_minutes, on_date, local_tz=None):
    """
    The local time to start, `lead_minutes` before the session opens.

    `local_tz` is the machine's zone; None means ask the machine.
    """
    hour, minute = (int(part) for part in start_hhmm.split(":"))
    opens = datetime.combine(on_date, datetime.min.time(),
                             tzinfo=ZoneInfo(session_tz)).replace(hour=hour, minute=minute)
    start = opens - timedelta(minutes=lead_minutes)
    return start.astimezone(ZoneInfo(local_tz) if local_tz else None)


def next_shift(session_tz, start_hhmm, lead_minutes, on_date, local_tz=None, days=400):
    """
    The first date after `on_date` whose local start time differs, or None.

    This is where a fixed weekly trigger stops matching the session.
    """
    first = local_start(session_tz, start_hhmm, lead_minutes, on_date, local_tz)
    reference = first.strftime("%H:%M")
    for step in range(1, days + 1):
        day = on_date + timedelta(days=step)
        moved = local_start(session_tz, start_hhmm, lead_minutes, day, local_tz)
        if moved.strftime("%H:%M") != reference:
            return day, moved.strftime("%H:%M")
    return None


def session_of(config_path):
    cfg = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    session = cfg["session"]
    return session["timezone"], session["start"], session["end"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--lead-minutes", type=int, default=5,
                    help="start this long before the session opens")
    ap.add_argument("--explain", action="store_true",
                    help="describe the schedule for a person, not a script")
    args = ap.parse_args(argv)

    tz, start, end = session_of(args.config)
    today = datetime.now().date()
    at = local_start(tz, start, args.lead_minutes, today)

    if not args.explain:
        print(at.strftime("%H:%M"))             # the only thing the script needs
        return 0

    local_name = at.tzname() or "local time"
    print(f"Session:     {start}-{end} {tz}")
    print(f"This machine: {local_name}")
    print(f"Start at:    {at.strftime('%H:%M')} local, "
          f"{args.lead_minutes} minutes before the session opens")

    shift = next_shift(tz, start, args.lead_minutes, today)
    if shift is None:
        print("The two zones keep step for the next year.")
    else:
        day, moved = shift
        print(f"NOTE: on {day} this becomes {moved} local, because {tz} and this "
              f"machine change for daylight saving on different dates. A weekly "
              f"task fires at a fixed local time, so re-run this script then.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
