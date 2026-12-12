# SIP Time helper functions

# standard library imports
import os
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# sip module imports
# local submodule imports

##############################
# Public Functions
#


def days_since_epoch():
    """
    Function for calculating interval program day stamp, relative to local device time
    """
    epoch = date(
        1970, 1, 1
    )  # no timezone info, so we can treat the epoch start in the local timezone instead of utc
    today = datetime.now()
    current_date = date(today.year, today.month, today.day)
    days = (current_date - epoch).days
    return days


def get_duration(start_s: float, stop_s: float) -> tuple[int, bool]:
    """Calculate running station duration.

    By convention, in continuous operation the stop time is float("inf") and
    duration is undefined (0 preferred).

    Args:
        start_s: Start time in epoch seconds.
          values float("inf") or None return a 0 duration
        stop_s: Stop time in epoch seconds,
          values float("inf") or None return a 0 duration and continuous.

    Returns:
        A tuple of (duration, continuous), where:
        - duration in seconds
        - continuous is True if running continuously.
    """
    if start_s == float("inf") or start_s == None:
        return 0, False
    if stop_s == float("inf") or stop_s == None:
        return 0, True
    return max(int(stop_s - start_s), 0), False


def get_system_zoneinfo() -> ZoneInfo:
    """
    Returns the host OS's active IANA ZoneInfo.
    Supports Linux and macOS natively and Windows (via TZ env var).
    Exits immediately if tzdata is missing or the timezone cannot be resolved.
    """
    try:
        # Check TZ environment variable first (required on Windows, optional on POSIX)
        tz_env = os.environ.get("TZ")
        if tz_env:
            return ZoneInfo(tz_env.lstrip(":"))

        if sys.platform == "win32":
            raise SystemExit(
                "Error: Install python tzdata module and set the 'TZ' environment variable "
                "to a valid IANA timezone (ex: 'America/New_York')."
            )

        # Raspberry Pi OS / Debian / Ubuntu (/etc/timezone)
        if os.path.isfile("/etc/timezone"):
            with open("/etc/timezone", "r", encoding="utf-8") as f:
                tz_name = f.read().strip()
            if tz_name:
                return ZoneInfo(tz_name)

        # Standard Linux / macOS (/etc/localtime symlink)
        if os.path.islink("/etc/localtime"):
            target = os.readlink("/etc/localtime")
            if "zoneinfo/" in target:
                tz_name = target.split("zoneinfo/", 1)[-1]
                return ZoneInfo(tz_name)

        # Fallback: load binary tzfile directly from /etc/localtime
        with open("/etc/localtime", "rb") as f:
            return ZoneInfo.from_file(f)

    except (OSError, ZoneInfoNotFoundError) as exc:
        raise SystemExit(f"Error: Failed to determine system timezone: {exc}") from exc
