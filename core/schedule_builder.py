# SIP Program Scheduler

# This module is responsible for managing the scheduling of programs and resulting
# stations activity in the SIP system. From program data in gv.pd[], it maintains
# a list of running and upcoming program periods, which are then used to generate a
# list of upcoming station periods. The scheduler ensures that station periods
# are applied on time to the running stations list (gv.rs[]), allowing for
# efficient management of irrigation schedules in the timing_loop().

# Program schedules are initialized for the current day on startup and new day
# events and updated by signal events received from the main SIP code. These
# events include new day, program addition, modification, deletion, and toggling.

# Schedule execution is triggered by the timing_loop() in sip.py, which calls
# the prog_station_sched_run() function to process the program and station
# schedules. Execution is conditioned by the system being enabled and not in
# manual mode.

# Program periods are defined by their start and stop times, program index,
# and program cycle number. Program cycle is the occurrence number starting
# at 1 of recurring program. Non recurring programs have a single period
# with cycle number 0. Station periods are defined by their start and stop times,
# station index, program index, and cycle number. The scheduler uses these sorted
# periods lists to determine when to activate or deactivate stations based on the
# defined periods.

# The program periods are stored in _prog_sched_list[], while the station
# periods are stored in _station_sched_list[]. The scheduler uses a lock
# (_prog_station_sched_lock) to synchronize access to these lists, ensuring
# thread safety when adding, removing, or updating schedules. These lists
# and the lock are local variables to this module and should not be accessed
# outside of this module.
#

from __future__ import annotations  # Enables Python 3.10+ syntax in Python 3.9

# standard library imports
import time
from datetime import date, datetime, timedelta, tzinfo
from datetime import time as d_time
from operator import itemgetter
from threading import RLock

# sip module imports
import gv
from blinker import signal
from helpers import (
    days_since_epoch,
    plugin_adjustment,
    report_station_scheduled,
    run_schedule_completed,
    station_stop_on_rain,
)

# local submodule imports
from .time import period_datetime_to_epoch

#############################
# Local variables
#

_prog_sched_list = []
"""Staged program schedule list = [ [start_s, stop_s, pid, cycle] ]"""

_station_sched_list = []
"""Staged station schedule list = [ [start_s, stop_s, sid, pnum, cycle] ]"""

_prog_station_sched_next_time = None
"""Next epoch time for the program or station scheduler to run"""

_prog_station_sched_lock = RLock()
"""Lock for synchronizing access to the program and station schedule lists"""

##############################
# Local helper functions
#
# TODO: Some functions could be moved to helpers.py for reusability.


def prog_data_match_day(prog: dict, match_day: date) -> bool:
    """
    Test if a program is set to run on a specific calendar date
    """
    match_day_t = match_day.timetuple()
    if prog["type"] == "interval":
        if (days_since_epoch() % prog["interval_base_day"]) != prog["day_mask"]:
            return False
    else:  # Weekday program
        if not prog["day_mask"] - 128 & 1 << match_day_t.tm_wday:
            return False
        if prog["type"] == "evendays" and match_day_t.tm_mday % 2 != 0:
            return False
        if prog["type"] == "odddays" and (
            match_day_t.tm_mday == 31
            or (match_day_t.tm_mon == 2 and match_day_t.tm_mday == 29)
            or match_day_t.tm_mday % 2 != 1
        ):
            return False
    return True


def prog_cycle_duration(prog: dict) -> int:
    """
    Calculate program recurring cycle duration in seconds
    """
    if gv.sd["seq"]:  # sequential
        if gv.sd["idd"]:
            return sum(prog["duration_sec"])
        else:
            s_count = 0
            for m in prog["station_mask"]:
                s_count += (m).bit_count()
            return s_count * prog["duration_sec"][0]
    else:  # concurrent
        if gv.sd["idd"]:
            return max(prog["duration_sec"])
        else:
            return prog["duration_sec"][0]


def prog_in_run_schedule(pid: int) -> bool:
    """
    Returns True if a program (pid) is in the running schedule (gv.rs[]).
    """
    pnum = pid + 1
    for sid in range(len(gv.rs)):
        if gv.rs[sid][3] == pnum:
            return True
    return False


def date_str(date_ts: int, tz: tzinfo = gv.tz_info) -> str:
    """
    Convert timestamp (sec since UTC epoch) to local ISO date and time string with UTC offset
    """
    return datetime.fromtimestamp(date_ts, tz=tz).isoformat()


def dur_str(dur: int) -> str:
    """
    Convert duration in seconds to HH:MM:SS
    """
    minutes, s = divmod(dur, 60)
    h, m = divmod(minutes, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def system_enabled_in_auto_mode() -> bool:
    """
    Returns True if the system is enabled and not in manual mode.
    """
    return gv.sd["en"] and not gv.sd["mm"]


def prog_sched_str(period) -> str:
    """
    Convert program schedule period, with duration, to comma separated string values
    Used for exporting program schedule to csv file

    Order: start, stop, duration, pnum, program cycle
    """
    start, stop, pnum, cycle = period
    duration = stop - start
    return (
        f"{date_str(start)}, {date_str(stop)}, {dur_str(duration)}, {pnum}, {cycle}\n"
    )


def prog_sched_list_to_csv_file(filename: str) -> None:
    """
    Export all program schedules on file in csv format
    Used for debugging and testing purposes
    """

    with open(filename, "w", encoding="utf-8") as file:
        header = "start, stop, duration, pnum, cycle\n"
        file.write(header)

        file.writelines(prog_sched_str(period) for period in _prog_sched_list)


def station_sched_str(period) -> str:
    """
    Convert station period, adding duration, to comma separated string values
    Order: start, stop, duration, sid, pnum, program cycle
    """
    start, stop, sid, pnum, cycle = period
    duration = stop - start
    return f"{date_str(start)}, {date_str(stop)}, {dur_str(duration)}, {sid}, {pnum}, {cycle}\n"


def station_sched_list_to_file(filename: str) -> None:
    """
    Export station schedule to file in csv format
    Used for debugging and testing purposes
    """

    with open(filename, "w", encoding="utf-8") as file:
        header = "start, stop, duration, sid, pnum, cycle\n"
        file.write(header)

        file.writelines(station_sched_str(period) for period in _station_sched_list)


# # ###########################
# # Period to Epoch conversion with Daylight Saving Time transition correction
# # and helpers functions
# #


# def utc_offset_s(epoch_s: int, tz: tzinfo) -> int:
#     """UTC offset in seconds of tz at the given UTC epoch second."""
#     return int(
#         (
#             datetime.fromtimestamp(epoch_s, tz).utcoffset() or timedelta(0)
#         ).total_seconds()
#     )


# _transition_cache: dict[tzinfo, list[tuple[int, int, int]]] = {}
# """
# Non persistent sorted list of Time Zone related (transition epoch, offset before, offset after).
# The transition epoch is the first second with the new offset.
# Only forward transitions are cached, about one per time zone per year.
# """


# def dst_transition_find(lo: int, hi: int, offset_s: int, tz: tzinfo) -> tuple[int, int]:
#     """
#     First UTC offset transition of tz in (lo, hi], given offset(lo) == offset_s and offset(hi) != offset_s.
#     Returns (transition epoch: first second with the new offset, new offset in seconds).
#     The transition is taken from the cache if a known transition from offset_s lies in
#     the interval, otherwise it is located by bisection to the second and added to the cache.
#     The cache assumes a single transition in the interval.
#     """
#     known = _transition_cache.setdefault(tz, [])
#     i = bisect_right(
#         known, (lo, sys.maxsize, sys.maxsize)
#     )  # first known transition after lo
#     if i < len(known) and known[i][0] <= hi and known[i][1] == offset_s:
#         return known[i][0], known[i][2]
#     while hi - lo > 1:
#         mid = (lo + hi) // 2
#         if utc_offset_s(mid, tz) == offset_s:
#             lo = mid
#         else:
#             hi = mid
#     new_offset_s = utc_offset_s(hi, tz)
#     insort(known, (hi, offset_s, new_offset_s))
#     return hi, new_offset_s


# def period_datetime_to_epoch(
#     start_dt: datetime, duration_s: int, dst_correction: bool = True
# ) -> tuple[int, int]:
#     """
#     Get program start and stop UTC epoch seconds for a period starting at a timezone aware date and time.
#     - start_dt: beginning of the period as a datetime with timezone (start_dt.tzinfo), microseconds are ignored.
#       The wall clock can be inside a skipped range (forward DST transition), see below.
#     - duration_s: duration of the period in seconds, can exceed one day. A negative value is handled as 0.
#     Returns a tuple containing the period start and stop converted to UTC epoch seconds [start_s, stop_s].
#     Raises ValueError if start_dt has no timezone.

#     With dst_correction enabled:
#     - forward UTC offset change (jump) between the start and the stop epoch:
#       the stop epoch is reduced by the overlap between the wall clock period [start, start + duration) and the
#       skipped wall clock range [jump start wall clock, jump end wall clock), so the period never ends later than the
#       requested stop wall clock, and a period ending inside the skipped range ends at the transition.
#     - forward UTC offset change (jump) with a start wall clock inside the skipped range:
#       the start wall clock does not exist; with dst_correction enabled the start epoch is the
#       end of the skipped range (the transition epoch) and the duration is reduced by the overlap with the skipped range
#       (a period ending inside the skipped range has start == stop).
#     - other cases including backward DST transitions, the period duration is unchanged.
#     """
#     tz = start_dt.tzinfo
#     if tz is None:
#         raise ValueError("start_dt must be a datetime with timezone")
#     start_dt = start_dt.replace(microsecond=0)
#     start_s = int(start_dt.timestamp())
#     duration_s = max(duration_s, 0)  # Duration can't be negative

#     if not dst_correction:
#         return (start_s, start_s + duration_s)

#     start_offset_s = utc_offset_s(start_s, tz)

#     if datetime.fromtimestamp(start_s, tz).replace(tzinfo=None) != start_dt.replace(
#         tzinfo=None
#     ):
#         # Forward transition with start wall clock in the skipped range
#         start_pre_offset_s = int(start_dt.utcoffset().total_seconds())  # type: ignore[union-attr]
#         transition_s, _ = dst_transition_find(
#             start_s - (start_offset_s - start_pre_offset_s),
#             start_s,
#             start_pre_offset_s,
#             tz,
#         )
#         transition_end_wall_s = transition_s + start_offset_s
#         start_wall_s = start_s + start_pre_offset_s
#         duration_s -= min(duration_s, transition_end_wall_s - start_wall_s)
#         start_s = transition_s

#     stop_s = start_s + duration_s
#     stop_offset_s = utc_offset_s(stop_s, tz)
#     if stop_offset_s <= start_offset_s:  # no transition, or backward transition
#         return (start_s, stop_s)

#     # Forward transition: adjust stop epoch to avoid ending later than the requested stop wall clock
#     transition_s, new_offset_s = dst_transition_find(start_s, stop_s, start_offset_s, tz)
#     start_wall_s = start_s + start_offset_s
#     stop_wall_s = start_wall_s + duration_s
#     transition_start_wall_s = transition_s + start_offset_s
#     transition_end_wall_s = transition_s + new_offset_s
#     overlap_s = max(
#         0,
#         min(stop_wall_s, transition_end_wall_s)
#         - max(start_wall_s, transition_start_wall_s),
#     )

#     return (start_s, stop_s - overlap_s)


# ###########################
# Signal events producers functions
#


_program_schedule_change = signal("program_schedule_change")


def _report_program_schedule_change():
    """
    Send blinker signal indicating that a new program schedule has been created.
    """
    _program_schedule_change.send()


# ###########################
# Signal events receivers functions
#


def _prog_sched_on_new_day(name: str) -> None:
    """
    Re-schedule all programs on new day or system (re)start.
    """
    _prog_station_sched_stop()
    _prog_sched_add_program()
    _prog_station_sched_restart()
    _report_program_schedule_change()


_sch_new_day = signal("new_day")
_sch_new_day.connect(_prog_sched_on_new_day)


def _prog_sched_on_program_added(name: str, pid: int) -> None:
    """
    Re-schedule on program added.
    """
    _prog_station_sched_stop()
    _prog_sched_add_program(pid)
    _prog_station_sched_start()
    _report_program_schedule_change()


_sch_program_added = signal("program_added")
_sch_program_added.connect(_prog_sched_on_program_added)


def _prog_sched_on_program_change(name: str, pid: int) -> None:
    """
    Re-schedule on program change.
    """
    _prog_station_sched_stop()
    _prog_sched_remove_program(pid)
    _prog_sched_add_program(pid)
    _prog_station_sched_start()
    _report_program_schedule_change()


_sch_program_change = signal("program_change")
_sch_program_change.connect(_prog_sched_on_program_change)


def _prog_sched_on_program_deleted(name: str, pid: int) -> None:
    """
    Re-schedule on program deleted.
    """
    _prog_station_sched_stop()
    # multiple program pid could have changed - forced to update all program schedules with new pid
    _prog_sched_remove_program()
    _prog_sched_add_program()

    _prog_station_sched_start()
    _report_program_schedule_change()


_sch_program_deleted = signal("program_deleted")
_sch_program_deleted.connect(_prog_sched_on_program_deleted)


def _prog_sched_on_program_deleted_all(name: str) -> None:
    """
    Re-schedule on all program deleted.
    """
    _prog_station_sched_stop()
    _prog_sched_remove_program()
    _report_program_schedule_change()


_sch_program_deleted = signal("program_deleted_all")
_sch_program_deleted.connect(_prog_sched_on_program_deleted_all)


def _prog_sched_on_program_toggled(name: str, pid: int, state: bool) -> None:
    """
    Re-schedule on program toggled (enabled / disabled).
    """
    _prog_station_sched_stop()
    if state:
        _prog_sched_add_program(pid)  # Enabled
    else:
        _prog_sched_remove_program(pid)  # Disabled
    _prog_station_sched_start()
    _report_program_schedule_change()


_sch_program_toggled = signal("program_toggled")
_sch_program_toggled.connect(_prog_sched_on_program_toggled)


def _prog_sched_on_value_change(name, values, **kw):
    """
    System Value Change (Main Webpage Settings)
    """
    if "en" in values:
        if values["en"]:  # System enabled
            _prog_station_sched_stop()
            _prog_sched_add_program()
            _prog_station_sched_start()
        else:  # System disabled
            _prog_station_sched_stop()
            _prog_sched_remove_program()
        _report_program_schedule_change()
        return
    if "mm" in values:
        if values["mm"]:  # Manual Mode
            _prog_station_sched_stop()
            _prog_sched_remove_program()
        else:  # Auto mode
            _prog_station_sched_stop()
            _prog_sched_add_program()
            _prog_station_sched_start()
        _report_program_schedule_change()
        return

    if "wl" in values:  # Water Level
        _prog_station_sched_stop()
        _prog_sched_remove_program()
        _prog_sched_add_program()
        _prog_station_sched_start()
        _report_program_schedule_change()
        return


_sch_value_change = signal("value_change")
_sch_value_change.connect(_prog_sched_on_value_change)


def _prog_sched_rain_delay_change(name, **kw):
    """
    Rain delay timer changed (Main Webpage Settings)
    """
    if gv.sd["rd"]:  # Stop when rain delay is active
        _prog_station_sched_stop()
        _prog_sched_remove_program()
    else:  # Restart when rain delay is cleared
        _prog_station_sched_stop()
        _prog_sched_add_program()
        _prog_station_sched_start()
    _report_program_schedule_change()


_sch_rain_delay_change = signal("rain_delay_change")
_sch_rain_delay_change.connect(_prog_sched_rain_delay_change)


def _prog_sched_system_option_change(name, **kw):
    """
    System options changed
    """
    _prog_station_sched_stop()
    _prog_sched_add_program()
    _prog_station_sched_start()
    _report_program_schedule_change()


_sch_system_option_change = signal("option_change")
_sch_system_option_change.connect(_prog_sched_system_option_change)


##############################
# Local Program and Station Schedule Functions
#


def _prog_station_sched_start() -> None:
    """
    Start trigger for the scheduler running in a separate thread
    """
    global _prog_station_sched_next_time

    # Wait for prog_station_sched_run() to process any pending events
    with _prog_station_sched_lock:
        # Reset the next time for the scheduler to run
        _prog_station_sched_next_time = 0


def _prog_station_sched_stop() -> None:
    """
    Stop the scheduler execution and cancel any scheduled events
    """

    global _prog_station_sched_next_time

    # Wait for prog_station_sched_run() to process any pending events
    with _prog_station_sched_lock:
        # Reset the next time for the scheduler to run
        _prog_station_sched_next_time = None


def _prog_station_sched_restart() -> None:
    """
    Restart the scheduler to process any pending events immediately.
    This function is called when a program is added, changed, or deleted.
    """
    _prog_station_sched_stop()  # Stop the scheduler and cancel any scheduled events
    _prog_station_sched_start()  # Start the scheduler in a separate thread


def _prog_data_to_prog_sched(
    pid: int,
    start_s: int | None = None,
    _get_previous_day: bool = False,
    tz: tzinfo = gv.tz_info,
) -> list:
    """
    Get program's list of running and upcoming period(s) for a specific day and time until next midnight.
    Program can have a single period, or multiple periods for recurring program (one per cycle).
    If _get_previous_day is True, will search for the program periods started in the previous day and still running.
    When start_s is None, current date and time is used.

    Returns periods list = [ [start_s, stop_s, pid, cycle] ]
    - start_s and stop_s: timestamps in seconds since UTC epoch
    - pid: program index
    - cycle: cycle number for recurring program starting at 1,  default to 0 for non-recurring program
    """
    periods = []

    p = gv.pd[pid]  # Get program data

    if not p["enabled"]:
        return periods  # skip disabled programs

    if not any(p["duration_sec"]):
        return periods  # skip program without any station duration

    if start_s is None:  # Default to now
        start_s = round(time.time())

    start_d = datetime.fromtimestamp(start_s, tz=tz).date()

    # get still active program period that started in the previous day
    if not _get_previous_day:
        previous_day_d = start_d - timedelta(days=1)
        previous_day_s = int(
            (
                datetime.combine(previous_day_d, d_time.min, tzinfo=gv.tz_info)
            ).timestamp()
        )
        previous_day_start_periods = _prog_data_to_prog_sched(pid, previous_day_s, True)
        periods.extend(
            [item for item in previous_day_start_periods if item[1] > start_s]
        )

    # check if program is set to run in the current day
    if not prog_data_match_day(p, start_d):
        return periods

    # get DST corrected program period start and stop epoch
    p_start_min = int(p["start_min"])
    h, m = divmod(p_start_min, 60)
    p_start_s, p_stop_s = period_datetime_to_epoch(
        datetime.combine(start_d, d_time(hour=h, minute=m), tzinfo=tz),
        (int(p["stop_min"]) - p_start_min) * 60,
    )

    # skip program that ended before start_s
    if p_stop_s <= start_s:
        return periods

    if p["cycle_min"]:  # recurring program
        cycle = 1
        cycle_start_s = p_start_s
        cycle_duration_s = int(p["cycle_min"]) * 60
        p_stop_s = p_stop_s - cycle_duration_s
        while cycle_start_s <= p_stop_s:
            cycle_stop_s = cycle_start_s + cycle_duration_s
            if cycle_stop_s >= start_s:
                periods.append([cycle_start_s, cycle_stop_s, pid, cycle])
            cycle_start_s = cycle_stop_s
            cycle += 1
    else:  # single pass programs run only once a day
        if p_stop_s > start_s:
            cycle = 0
            periods.append([p_start_s, p_stop_s, pid, cycle])
    return periods


def _prog_data_to_prog_sched_all(start_s: int | None = None) -> list:
    """
    Get period list for **all program** running and upcoming periods in a specific day
    The period are sorted by start_s / stop_s / pid
    periods = [ [start_s, stop_s, pid, cycle] ]
    """
    periods = []
    for pid in range(len(gv.pd)):
        periods.extend(_prog_data_to_prog_sched(pid, start_s))
    periods.sort(key=itemgetter(0, 1, 2))  # sort by start, stop, pid
    return periods


def _prog_sched_remove_program(pid: int | None = None) -> None:
    """
    Remove program (pid) associated periods from programs and station schedules lists.
    If pid is None, all periods will be removed from the lists
    """
    with _prog_station_sched_lock:
        if pid is None:
            del _prog_sched_list[:]
            del _station_sched_list[:]
            return

        # Loop backwards from the last index to 0
        for index in range(len(_prog_sched_list) - 1, -1, -1):
            if _prog_sched_list[index][2] == pid:
                del _prog_sched_list[index]

        for index in range(len(_station_sched_list) - 1, -1, -1):
            if _station_sched_list[index][3] == pid + 1:  # station list holds pnum
                del _station_sched_list[index]


def _prog_sched_add_program(pid: int | None = None, start_s: int | None = None) -> None:
    """
    If system enabled in auto mode, add or update currently active and
    upcoming periods until midnight to program's periods list.

    If pid is None, all programs will be processed
    """

    if not system_enabled_in_auto_mode():
        return  # System is not enabled in auto mode, no need to schedule programs

    _prog_sched_remove_program(pid)  # Remove existing before adding

    with _prog_station_sched_lock:
        for l_pid in [pid] if pid is not None else range(len(gv.pd)):
            # add new schedules
            _prog_sched_list.extend(_prog_data_to_prog_sched(l_pid, start_s))

        # resort all schedules by start, stop, pnum
        _prog_sched_list.sort(key=itemgetter(0, 1, 2))


def _prog_and_station_sched_remove_running_program(
    pid: int | None = None,
) -> None:
    """
    Disable running programs in gv.rs[] from rescheduling until next program schedule update.
    """
    r_pid_list = set()

    for st in gv.rs:
        r_pnum = st[3]
        if (0 < r_pnum < 98) and ((pid is None) or (pid == r_pnum - 1)):
            r_pid_list.add(r_pnum - 1)

    for r_pid in r_pid_list:
        _prog_sched_remove_program(r_pid)


def _prog_sched_to_station_sched(p_sched: list, from_s: int) -> list:
    """
    Produce station periods from program cycle period start and stop time,
    and program data for the station (duration and order).
    Make adjustments based on water level and plugin adjustments and inter station delay.
    Returns a list of station periods = [ [start_s, stop_s, sid, pnum, cycle], ... ]
    - start_s and stop_s: timestamps in seconds since UTC epoch
    - sid: station index
    - pnum: program index + 1 (1-based)
    - cycle: cycle number for recurring program starting at 1, default to 1 for non-recurring program
    """
    p_start, p_stop, pid, cycle = p_sched

    if pid < 0 or pid >= len(gv.pd):
        return []  # Invalid program index

    p = gv.pd[pid]  # get program data

    if gv.sd["mas"]:
        masid = gv.sd["mas"] - 1  # master station index
    else:
        masid = None

    next_start = p_start
    pnum = pid + 1

    schedule_list = []

    # water level adjustment factor
    duration_adj = float((gv.sd["wl"]) / 100.0) * plugin_adjustment()

    # delay subtracted to stations stop and duration time running schedule
    isd_adj = int(gv.sd["sdt"])

    # check each station per boards listed in program up to number of boards in Options
    for b in range(gv.sd["nbrd"]):
        for s in range(8):
            sid = b * 8 + s

            if sid == masid:
                continue  # this is master station

            # station not scheduled in this program
            if not (p["station_mask"][b] & (1 << s)):
                continue  # station not scheduled in this program

            if station_stop_on_rain(b, s):
                continue  # station don't schedule on rain

            if gv.sd["idd"]:  # individual duration per station.
                duration = int(p["duration_sec"][sid])
            else:
                duration = int(p["duration_sec"][0])

            # station duration is adjusted for water level.
            if not (gv.sd["iw"][b] & (1 << s)):
                duration = int(duration * duration_adj)

            if not duration:
                continue  # schedule has no duration for this station

            # staged station start and stop time
            start = next_start
            stop = start + duration

            # running condition exclusion
            if start >= p_stop:
                continue  # will start after program period cycle stop time

            # Adjust to fit into program cycle stop time (before isd_adj)
            stop = min(stop, p_stop)

            # adjust next start time
            if gv.sd["seq"]:
                next_start = stop  # start next station after this one

            # adjust stop time and duration for inter station / program duration delay (isd_adj)
            if gv.sd["seq"]:  # in sequential mode : inter station adjustment
                # delay is subtracted the duration of each station station within a program cycle
                stop -= isd_adj
            else:  # in concurrent mode: inter-program duration adjustment
                #  delay is subtracted to the station duration equal to the program cycle
                if stop == p_stop:
                    stop -= isd_adj

            # the final station duration
            duration = max(0, stop - start)
            if not duration:
                continue  # don't schedule station without duration

            # **new station schedule **
            schedule_list.append([start, stop, sid, pnum, cycle])

    return schedule_list


def _station_sched_to_running_sched(s_sched: list, from_s: int) -> bool:
    """
    Use provided station periods to set/update running schedule for the station
    To be called just in time at the starting time of the station period

    Do:
      - Merge overlapping schedules coming from different programs running in parallel.
        On running station schedule overlap, report active schedule completed without
        interrupting the station.
      - Update running schedule ( gv.rs[] ).
      - Report station scheduled
    """
    start, stop, sid, pnum, _ = s_sched

    # Existing station schedule ending later
    if gv.rs[sid][1] >= stop:
        return False  # Don't schedule

    # Adjust to start at or after from_s
    start = max(start, from_s)

    # the final station duration
    duration = max(0, stop - start)

    # Don't schedule station without duration
    if not duration:
        return False

    # Don't reschedule when already running with the same stop time
    if stop == gv.rs[sid][1]:
        return False

    if gv.rs[sid][3] != 0:  # Changing a running station schedule
        run_schedule_completed(gv.rs[sid][0], from_s, sid, gv.rs[sid][3], False)

    # **new station schedule **
    gv.rs[sid] = [start, stop, duration, pnum]
    report_station_scheduled(sid + 1)  # station activation event

    return True


def _add_master_to_station_sched(station_sched: list, mas_state: int = 0) -> list:
    """
    Add generated master station schedule to station schedule list.
    Adjust station schedule start time if mton < 0 keeping end time

    Args:
        sched: station schedule period list (sorted or not)
        mas_state: master station initial state (0 / 1)

    Return:
        Station schedule with Master schedule period list

    Period list = [ [start_s, stop_s, sid, pnum, cycle] ]
    """

    masid = gv.sd["mas"] - 1 if gv.sd["mas"] else None

    if masid is None or not len(station_sched):
        return station_sched

    nbrd = gv.sd["nbrd"]

    sid_activate_master = [0] * (gv.sd["nbrd"] * 8)
    for b in range(nbrd):
        mo_byte = gv.sd["mo"][b]
        for s in range(8):
            sid = b * 8 + s
            if mo_byte & (1 << s) and sid != masid:
                sid_activate_master[sid] = 1

    station_sched.sort(key=itemgetter(0, 1, 2, 3))

    mton = gv.sd["mton"]
    mtoff = gv.sd["mtoff"]
    mton_gap = max(0, mton)  # gap between master stop and next station start
    mas_sched = []
    mas_is_on = mas_state
    mas_start_s = 0
    mas_stop_s = 0
    mas_pnum = 0
    mas_cycle = 0

    for s in range(len(station_sched)):
        s_start_s, s_stop_s, sid, s_pnum, s_cycle = station_sched[s]
        if sid == masid or not sid_activate_master[sid]:
            continue

        if (
            mas_stop_s < (s_start_s + mton_gap) and mas_stop_s > 0
        ):  # Master schedule ended
            # Save previous master schedule
            mas_sched.append([mas_start_s, mas_stop_s, masid, mas_pnum, mas_cycle])
            mas_is_on = 0

        # Adjust station start (push forward) if negative turn on delay. Duration wil be reduced
        if mton < 0:
            if mas_is_on:  # Partial delay if master already on
                s_new_start_s = max(s_start_s, mas_start_s - mton)
            else:  # Full delay
                s_new_start_s = s_start_s - mton
            station_sched[s] = [s_new_start_s, s_stop_s, sid, s_pnum, s_cycle]

        # Schedule master
        if not mas_is_on:  # Master output is not on
            mas_is_on = 1  # Fist station starting the master schedule
            mas_pnum = s_pnum  # Retain the station pnum
            mas_cycle = s_cycle
            if mton < 0:  # Master has a negative delay
                mas_start_s = s_start_s  # Master start time is now
            else:  # Schedule master for later activation
                mas_start_s = s_start_s + mton

        mas_stop_s = max(mas_stop_s, s_stop_s + mtoff)

    # End of station schedule list
    if mas_is_on:  # Add the ongoing master schedule
        mas_sched.append([mas_start_s, mas_stop_s, masid, mas_pnum, mas_cycle])

    station_sched.extend(mas_sched)
    return station_sched


##############################
# Public Functions
#


def prog_station_sched_run() -> None:
    """
    Process the program schedule and station schedule to update the running schedule (gv.rs[]).

    Periods schedules will be processed if they match the current date and time.
    This function should be called from the main timing loop.

    It use the _prog_station_sched_next_time to determine when to run next.
        - Value == None:  means the schedules lists are empty and no need to run.
        - Value == 0: means the schedules lists are not empty and need to run now.
        - Value > 0: means the schedules lists are not empty and need to run at that time.

    On exit, will set the next time for the scheduler to run at the earliest between
    the next program or station schedule, or set it to None if no more schedules are pending.
    """
    global _prog_station_sched_next_time

    if not system_enabled_in_auto_mode():
        return  # System is not enabled in auto mode, no need to schedule programs

    with _prog_station_sched_lock:
        now = gv.now  # current time in seconds since epoch

        if (
            _prog_station_sched_next_time is not None
            and 0 < _prog_station_sched_next_time
            and _prog_station_sched_next_time > now
        ):
            return  # Not time to process next schedule yet

        # Stage 1: From program schedule to station schedule
        p_sched_processed_idx = []
        p_sched_next_run = None
        s_sched_len = len(_station_sched_list)
        for index, p_sched in enumerate(_prog_sched_list):
            if p_sched[0] > now:  # Period not started yet
                p_sched_next_run = p_sched[0]
                break
            else:
                _station_sched_list.extend(_prog_sched_to_station_sched(p_sched, now))
                p_sched_processed_idx.append(index)

        # Sort only if added station schedule
        if s_sched_len != len(_station_sched_list):
            _station_sched_list.sort(
                key=itemgetter(0, 1, 2, 3)
            )  # resort all periods by start, stop, sid, pnum

        # Stage 2: From station schedule to running schedule
        s_sched_processed_idx = []
        s_sched_next_run = None
        set_busy = False
        for index, s_sched in enumerate(_station_sched_list):
            if s_sched[0] > now:
                s_sched_next_run = s_sched[0]
                break
            if _station_sched_to_running_sched(s_sched, now):
                set_busy = True
            s_sched_processed_idx.append(index)

        # Collector: remove processed schedule(d) from program and station lists
        for index in sorted(p_sched_processed_idx, reverse=True):
            del _prog_sched_list[index]

        for index in sorted(s_sched_processed_idx, reverse=True):
            del _station_sched_list[index]

        # Trigger: enable running station processing in timing_loop()
        if set_busy:
            gv.sd["bsy"] = 1

        # Set Next execution at the earliest between to the next program or station schedule
        _prog_station_sched_next_time = min(
            (x for x in (p_sched_next_run, s_sched_next_run) if x is not None),
            default=None,
        )


def prog_station_sched_date(date_d: date) -> list:
    """
    Get the programs associated station schedules for a specific date (full day).
    Returns a list of station periods = [ [start_s, stop_s, sid, pnum, cycle] ]
    The start_s and stop_s are timestamps in seconds since UTC epoch.
    Include the spillover from the previous day if a program is still running
    into the specified date, and the unterminated programs with the end time in the next day.
    """

    # if not system_enabled_in_auto_mode():
    #     return []  # System is not enabled in auto mode, no upcoming station schedule

    start_s = int(datetime.combine(date_d, d_time.min, tzinfo=gv.tz_info).timestamp())

    # Get all program schedules for the specified date
    prog_sched = _prog_data_to_prog_sched_all(start_s)

    # Convert program schedules to station schedules
    station_sched = []
    for p_sched in prog_sched:
        station_sched.extend(_prog_sched_to_station_sched(p_sched, start_s))

    # Sort all schedules by start, stop, sid, pnum
    station_sched.sort(key=itemgetter(0, 1, 2, 3))

    # Merge overlapping schedules - mirrors just-in-time execution of _station_sched_to_running_sched()
    virtual_rs = [[0, 0, 0, 0] for __ in gv.rs]
    m_sched = []
    for s in station_sched:
        start_s, stop_s, sid, pnum, cycle = s
        if virtual_rs[sid][1] >= stop_s:  # Existing station schedule ending later
            continue  # Skip, don't schedule
        start_s = max(
            start_s, virtual_rs[sid][0]
        )  # Adjust start for an overlapping schedule
        virtual_rs[sid] = [start_s, stop_s, 0, pnum]  # update station schedule
        m_sched.append([start_s, stop_s, sid, pnum, cycle])

    # Add master schedule
    station_sched = _add_master_to_station_sched(m_sched)

    # Sort all schedules by start, stop, sid, pnum
    station_sched.sort(key=itemgetter(0, 1, 2, 3))

    return station_sched
