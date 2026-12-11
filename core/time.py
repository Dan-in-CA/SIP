# SIP core time, including daylight transition functions
#

# standard library imports
import sys
from bisect import bisect_right, insort
from datetime import date, datetime, timedelta, tzinfo

# sip modules imports
import gv

# local submodule imports

##############################
# Local persistent variables
#

_transition_cache: dict[tzinfo, list[tuple[int, int, int]]] = {}
"""
Non persistent sorted list of Time Zone related (transition epoch, offset before, offset after).
The transition epoch is the first second with the new offset.
Only forward transitions are cached, about one per time zone per year.
"""


##############################
# Public Functions
#


def utc_offset_s(epoch_s: int, tz: tzinfo) -> int:
    """UTC offset in seconds of tz at the given UTC epoch second."""
    return int(
        (
            datetime.fromtimestamp(epoch_s, tz).utcoffset() or timedelta(0)
        ).total_seconds()
    )


def dst_transition_find(lo: int, hi: int, offset_s: int, tz: tzinfo) -> tuple[int, int]:
    """
    First UTC offset transition of tz in (lo, hi], given offset(lo) == offset_s and offset(hi) != offset_s.
    Returns (transition epoch: first second with the new offset, new offset in seconds).
    The transition is taken from the cache if a known transition from offset_s lies in
    the interval, otherwise it is located by bisection to the second and added to the cache.
    The cache assumes a single transition in the interval.
    """
    known = _transition_cache.setdefault(tz, [])
    i = bisect_right(
        known, (lo, sys.maxsize, sys.maxsize)
    )  # first known transition after lo
    if i < len(known) and known[i][0] <= hi and known[i][1] == offset_s:
        return known[i][0], known[i][2]
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if utc_offset_s(mid, tz) == offset_s:
            lo = mid
        else:
            hi = mid
    new_offset_s = utc_offset_s(hi, tz)
    insort(known, (hi, offset_s, new_offset_s))
    return hi, new_offset_s


def period_datetime_to_epoch(
    start_dt: datetime, duration_s: int, dst_correction: bool = True
) -> tuple[int, int]:
    """
    Get start and stop UTC epoch seconds for a period starting at a timezone aware date and time.
    - start_dt: beginning of the period as a datetime with timezone (start_dt.tzinfo), microseconds are ignored.
      The wall clock can be inside a skipped range (forward DST transition), see below.
    - duration_s: duration of the period in seconds, can exceed one day. A negative value is handled as 0.
    Returns a tuple containing the period start and stop converted to UTC epoch seconds [start_s, stop_s].
    Raises ValueError if start_dt has no timezone.

    With dst_correction enabled:
    - forward UTC offset change (jump) between the start and the stop epoch:
      the stop epoch is reduced by the overlap between the wall clock period [start, start + duration) and the
      skipped wall clock range [jump start wall clock, jump end wall clock), so the period never ends later than the
      requested stop wall clock, and a period ending inside the skipped range ends at the transition.
    - forward UTC offset change (jump) with a start wall clock inside the skipped range:
      the start wall clock does not exist; with dst_correction enabled the start epoch is the
      end of the skipped range (the transition epoch) and the duration is reduced by the overlap with the skipped range
      (a period ending inside the skipped range has start == stop).
    - other cases including backward DST transitions, the period duration is unchanged.
    """
    tz = start_dt.tzinfo
    if tz is None:
        raise ValueError("start_dt must be a datetime with timezone")
    start_dt = start_dt.replace(microsecond=0)
    start_s = int(start_dt.timestamp())
    duration_s = max(duration_s, 0)  # Duration can't be negative

    if not dst_correction:
        return (start_s, start_s + duration_s)

    start_offset_s = utc_offset_s(start_s, tz)

    if datetime.fromtimestamp(start_s, tz).replace(tzinfo=None) != start_dt.replace(
        tzinfo=None
    ):
        # Forward transition with start wall clock in the skipped range
        start_pre_offset_s = int(start_dt.utcoffset().total_seconds())  # type: ignore[union-attr]
        transition_s, _ = dst_transition_find(
            start_s - (start_offset_s - start_pre_offset_s),
            start_s,
            start_pre_offset_s,
            tz,
        )
        transition_end_wall_s = transition_s + start_offset_s
        start_wall_s = start_s + start_pre_offset_s
        duration_s -= min(duration_s, transition_end_wall_s - start_wall_s)
        start_s = transition_s

    stop_s = start_s + duration_s
    stop_offset_s = utc_offset_s(stop_s, tz)
    if stop_offset_s <= start_offset_s:  # no transition, or backward transition
        return (start_s, stop_s)

    # Forward transition: adjust stop epoch to avoid ending later than the requested stop wall clock
    transition_s, new_offset_s = dst_transition_find(
        start_s, stop_s, start_offset_s, tz
    )
    start_wall_s = start_s + start_offset_s
    stop_wall_s = start_wall_s + duration_s
    transition_start_wall_s = transition_s + start_offset_s
    transition_end_wall_s = transition_s + new_offset_s
    overlap_s = max(
        0,
        min(stop_wall_s, transition_end_wall_s)
        - max(start_wall_s, transition_start_wall_s),
    )

    return (start_s, stop_s - overlap_s)


def dst_transition(date_d: date, tz=gv.tz_info) -> tuple[int, int, int]:
    """
    Return the daylight saving time transition period in a specific calendar date and timezone

    Args:
        date_d: calendar date
        tz: timezone info

    Returns a tuple in the form (epoch_s , begin_offset, end_offset)
        epoch_s: UTC epoch seconds at the start of the transition, 0 if no transition
        begin_offset: UTC timezone offset at the start of the DST transition
        end_offset: UTC timezone offset at the end of the DST transition
    """
    begin_s = int(datetime.combine(date_d, datetime.min.time(), tzinfo=tz).timestamp())
    end_s = int(datetime.combine(date_d, datetime.max.time(), tzinfo=tz).timestamp())
    begin_offset = utc_offset_s(begin_s, tz)
    end_offset = utc_offset_s(end_s, tz)

    if begin_offset <= end_offset:  # no transition, or backward transition
        return (0, begin_offset, end_offset)

    transition_s, end_offset = dst_transition_find(begin_s, end_s, begin_offset, tz)
    return (transition_s, begin_offset, end_offset)
