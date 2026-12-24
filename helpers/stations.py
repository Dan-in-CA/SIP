# SIP Stations helper functions

from __future__ import annotations  # Enables Python 3.10+ syntax in Python 3.9

# standard library imports
import json

# sip module imports
import gv
from gpio_pins import set_output

from .logs import run_schedule_completed

# local module imports
from .signals import report_rs_ready, report_station_scheduled, report_station_start
from .time import get_duration
from .utils import jsave

##############################
# Public Functions
#


def station_names():
    """
    Load station names from /data/stations.json file if it exists
    otherwise create file with defaults.

    Return station names as a list.
    """
    try:
        with open("./data/snames.json", "r") as snf:
            return json.load(snf)
    except OSError:
        stations = ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08"]
        jsave(stations, "snames")
        return stations


def schedule_stations(stations) -> None:
    """
    Schedule stations/valves/zones to run based on gv.rs[].
    Turns on gv.sd["bsy"]
    """
    if (
        gv.sd["rd"]  #  If rain delay
        or (gv.sd["urs"] and gv.sd["rs"])  #  rain detected by sensor
    ):
        rain = True
    else:
        rain = False

    if gv.sd["seq"]:  # sequential mode, stations run one after another
        accumulate_time = gv.now
        for b in range(
            len(stations)
        ):  # stations is a list of bitmasks in the program, one per board
            for s in range(8):
                sid = b * 8 + s  # station index
                start_s, stop_s, duration, pnum = gv.rs[sid]
                if (
                    not duration or gv.halted[sid]
                ):  # if station has no duration or was halted by stop_stations()
                    continue  # skip
                if (
                    not rain or gv.sd["ir"][b] & (1 << s)
                ):  # if no rain or station ignores rain
                    if accumulate_time >= stop_s:  # is later than run time of station
                        gv.rs[sid] = [0, 0, 0, 0]
                        continue
                    elif (
                        accumulate_time > start_s and accumulate_time < stop_s
                    ):  # if starting in scheduled period, resume with remaining station run time
                        start_s = accumulate_time  # change start time
                        duration, _ = get_duration(accumulate_time, stop_s)
                        accumulate_time = stop_s + int(
                            gv.sd["sdt"]
                        )  # add station delay to stop time for next station
                        gv.rs[sid] = [start_s, stop_s, duration, pnum]
                        report_station_scheduled(sid + 1)  # station number
                        gv.sd["bsy"] = 1
                    else:
                        start_s = accumulate_time  # change start time
                        accumulate_time += duration  # add duration
                        stop_s = accumulate_time  # set new stop time
                        accumulate_time = stop_s + int(
                            gv.sd["sdt"]
                        )  # add station delay to stop time for next station
                        gv.rs[sid] = [start_s, stop_s, duration, pnum]
                        report_station_scheduled(sid + 1)  # station number
                        gv.sd["bsy"] = 1
                else:  # if rain and station does not ignore, clear station  # TODO verify if appropriate
                    gv.sbits[b] &= ~(1 << s)  # turn off station sbit
                    gv.rs[sid] = [0, 0, 0, 0]
                # update gv.ps for display
                gv.ps[sid] = [gv.rs[sid][3], gv.rs[sid][2]]

    else:  # concurrent mode, stations allowed to run in parallel
        for b in range(len(stations)):
            for s in range(8):
                sid = b * 8 + s  # station index
                start_s, stop_s, duration, pnum = gv.rs[sid]
                if not stations[b] & (1 << s):
                    continue  # skip stations not in prog # or already running
                if (
                    not duration or gv.halted[sid]
                ):  # if station has no duration or was halted by stop_stations()
                    continue  # skip
                if (
                    not rain or gv.sd["ir"][b] & (1 << s)
                ):  # if no rain or station ignores rain
                    if (
                        gv.now > start_s and gv.now < stop_s
                    ):  # if starting in scheduled period, resume with remaining station run time
                        start_s = gv.now  # change start time to now
                        duration, _ = get_duration(start_s, stop_s)
                    else:
                        start_s = gv.now
                        stop_s = gv.now + duration
                    gv.rs[sid] = [start_s, stop_s, duration, pnum]
                    report_station_scheduled(sid + 1)
                    gv.sd["bsy"] = 1
                else:  # if rain and station does not ignore, clear station  # TODO verify if appropriate
                    gv.sbits[b] &= ~(1 << s)  # turn off station sbit
                    gv.rs[sid] = [0, 0, 0, 0]
                # update gv.ps for display
                gv.ps[sid] = [gv.rs[sid][3], gv.rs[sid][2]]
    report_rs_ready()


def station_schedule_set(sid: int, start: int, stop: float, pnum: int) -> None:
    """
    Set a single station schedule to run based on provided parameters.

    Args:
        start: start UTC epoch second
        stop: stop UTC epoch second. Continuous run if float("inf")
        sid: station ID
        pnum: program number
    """
    duration, _ = get_duration(start, stop)
    gv.rs[sid] = [start, stop, duration, pnum]  # type: ignore
    report_station_scheduled(sid + 1)
    gv.sd["bsy"] = 1


def station_schedule_end_time(sid: int, stop: int) -> None:
    """
    Change an already scheduled station end time.

    Args:
        sid: station id
        stop: stop epoch in seconds
    """
    start_s, __, __, pnum = gv.rs[sid]
    stop_s = max(stop, gv.now)
    duration, _ = get_duration(start_s, stop_s)
    gv.rs[sid] = [start_s, stop_s, duration, pnum]


def station_stop_on_rain(b: int, s: int) -> bool:
    """
    Return True if rain detected or rain delay timer not expired

    Args:
        b: station board index
        s: station bit
    """
    return (
        gv.sd["rd"]  #  rain detected by sensor
        or (
            gv.sd["urs"] and gv.sd["rs"]  # rain delay or
        )
        and not gv.sd["ir"][b] & (1 << s)  # station ignore rain
    )


def master_schedule_update(masid: int | None, stopped: list[int]) -> None:
    """
    Adjust master end time based on scheduled master-dependent stations in gv.rs[].

    Sets master stop time to the latest active station stop time + mtoff,
    or to gv.now + mtoff if no master-dependent stations remain running.
    Must be called when stopping stations before clearing gv.srvals and gv.rs[].

    Args:
        masid: Master station ID. Returns immediately if None.
        stopped: List of station IDs being stopped.
    """
    if masid is None:
        return

    stopped_set = set(stopped)  # remove duplicates
    mas_start_s, __, __, mas_pnum = gv.rs[masid]
    new_stop_s = 0
    for b in range(gv.sd["nbrd"]):
        mo_byte = gv.sd["mo"][b]
        for s in range(8):
            sid = b * 8 + s
            if mo_byte & (1 << s) and sid != masid:  # sid activates master
                __, stop_s, __, pnum = gv.rs[sid]
                if sid in stopped_set:  # just-stopped station
                    stop_s = gv.now
                elif gv.srvals[sid]:  # currently active station
                    if stop_s is None or stop_s == float("inf"):
                        new_start_s = mas_start_s if mas_start_s > 0 else gv.now
                        mas_pnum = mas_pnum if mas_pnum > 0 else pnum
                        gv.rs[masid] = [new_start_s, float("inf"), 0, mas_pnum]  # type: ignore
                        return  # one station is still running continuously
                else:  # skip inactive stations
                    continue
                mas_pnum = pnum if pnum > 0 and stop_s > new_stop_s else mas_pnum
                new_stop_s = max(new_stop_s, stop_s)

    if new_stop_s == 0:
        return  # No active or just-stopped master-dependent stations

    # Adjust master running schedule
    mas_start_s = mas_start_s if mas_start_s > 0 else gv.now
    mas_stop_s = max(gv.now, new_stop_s) + gv.sd["mtoff"]
    mas_duration, _ = get_duration(mas_start_s, mas_stop_s)
    gv.rs[masid] = [mas_start_s, mas_stop_s, mas_duration, mas_pnum]


def stations_start(stations: list) -> None:
    """
    Activate station output present in the station list.
    If a station activate master: master is scheduled or started with station
    start time adjusted according to settings.

    Args:
        stations: List of station (sid) to activate.
    """
    if not stations:
        return

    station_to_start = list(set(stations))  # Remove duplicates from list

    masid = gv.sd["mas"] - 1 if gv.sd["mas"] else None
    mton = gv.sd["mton"]
    mtoff = gv.sd["mtoff"]
    mas_is_on = gv.srvals[masid] if masid is not None else 0
    mas_stop_s = gv.rs[masid][0] if masid is not None else 0
    update_output = False

    for sid in station_to_start:
        if gv.srvals[sid]:  # skip, station already activated!
            continue

        b, s = divmod(sid, 8)
        sid_activate_master = bool(gv.sd["mo"][b] & (1 << s) and sid != masid)
        start_s, stop_s, duration, pnum = gv.rs[sid]

        if (
            sid == masid
            or not sid_activate_master
            or mton >= 0
            or (mas_is_on and start_s >= mas_stop_s - mton)
        ):  # Activate station
            gv.srvals[sid] = 1
            gv.sbits[b] |= (1 << s)
            update_output = True
            report_station_start(sid + 1)

        if masid is None or sid == masid or not sid_activate_master:  # skip
            continue

        mas_start_s, mas_stop_s, mas_duration, mas_pnum = gv.rs[masid]

        # Station start is pushed forward. Its duration wil be reduced
        if mton < 0:  # master to station negative delay
            if mas_is_on:
                start_s = max(start_s, mas_start_s - mton)
            else:
                start_s -= mton
            duration, _ = get_duration(start_s, stop_s)
            gv.rs[sid] = [start_s, stop_s, duration, pnum]

        # Schedule master
        if not mas_is_on:  # master output is not on
            if mton < 0:  # master has a negative delay
                mas_start_s = gv.now  # master start time is now
                mas_stop_s = mas_start_s
                mas_is_on = 1
                if masid not in stations:
                    stations.append(masid)  # add to the list for immediate processing
            else:  # schedule master for later activation
                mas_start_s = gv.now + mton

        if stop_s == float("inf"):
            mas_stop_s = float("inf")
        else:
            mas_stop_s = max(mas_stop_s, stop_s + mtoff)
        mas_duration, _ = get_duration(mas_start_s, mas_stop_s)
        if mas_pnum == 0:
            mas_pnum = pnum
        gv.rs[masid] = [mas_start_s, mas_stop_s, mas_duration, mas_pnum]  # type: ignore

    if update_output:
        set_output()


def stations_stop(stations: list | None = None, exclude_master: bool = False) -> None:
    """
    Deactivate station outputs, clear running schedules, and log completion.

    Args:
        stations: List of station IDs (`sid`) to stop. If None, stops all
            stations and records the active state in `gv.halted`.
        exclude_master: If True, removes the master station from `stations`
            so it is not stopped directly. Defaults to False.
    """
    nst = gv.sd["nst"]
    masid = gv.sd["mas"] - 1 if gv.sd["mas"] > 0 else None

    if stations is None:  # Stop all stations
        gv.halted = gv.srvals.copy()
        station_to_stop = set(range(nst))
    else:
        if not stations:  # Skip if list is empty
            return
        station_to_stop = set(stations)

    if exclude_master and masid is not None:
        station_to_stop.discard(masid)

    stopped = [sid for sid in station_to_stop if gv.srvals[sid]]
    gv.srvals = [0 if sid in station_to_stop else gv.srvals[sid] for sid in range(nst)]

    gv.sbits = [
        sum(1 << s for s, val in enumerate(gv.srvals[b * 8 : (b + 1) * 8]) if val)
        for b in range(gv.sd["nbrd"])
    ] + [0]

    set_output()  # Update hardware outputs after srvals update

    # Update master station schedule
    if not exclude_master:
        master_schedule_update(masid, stopped)

    # handle running station schedule completed
    for sid in station_to_stop:
        start_s, stop_s, __, pnum = gv.rs[sid]
        if stop_s:  # still on schedule
            run_schedule_completed(start_s, gv.now, sid, pnum, True)


def stations_stop_on_rain():
    """
    Stop stations that do not ignore rain.
    """
    stations = []
    for b in range(gv.sd["nbrd"]):
        for s in range(8):
            sid = b * 8 + s  # station index
            if gv.sd["ir"][b] & (1 << s):  # if station ignores rain...
                continue
            else:
                stations.append(sid)
    stations_stop(stations)


def stations_stop_pid(pid: int, include: bool = True) -> None:
    """Stop running stations matching or excluding a given program number.

    Args:
        pnum: The target program number to filter schedules by.
        include: If True, stops stations assigned to ``pnum``. If False,
            stops all active stations (pnum > 0) except those assigned
            to ``pnum``. Defaults to True.
    """
    pnum = pid + 1
    stations = [
        sid
        for sid, sched in enumerate(gv.rs)
        if (sched[3] == pnum if include else 0 < sched[3] != pnum)
    ]
    stations_stop(stations, True)


def stop_stations() -> None:
    """**DEPRECATED:** Replaced by stations_stop()"""
    stations_stop()


def stop_onrain():
    """
    **DEPRECATED:** Replaced by stations_stop_on_rain()
    Stop stations that do not ignore rain.
    """
    stations_stop_on_rain()


def clear_stations():
    """
    **DEPRECATED:** Replace by stations_stop_pid( 100 - 1, False)
    Stop stations not run by Node Red
    """
    stations_stop_pid(100 - 1, False)
