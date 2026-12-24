# SIP Programs helper functions

from __future__ import annotations  # Enables Python 3.10+ syntax in Python 3.9

# standard library imports
import json
import os

# sip module imports
import gv

# local submodule imports
from .logs import run_schedule_completed
from .stations import (
    schedule_stations,
    stations_stop,
    stations_stop_pid,
)
from .utils import plugin_adjustment

##############################
# Public Functions
#


def run_program(pid):
    """
    Run a program, pid == program index
    called from UI (webpages)
    """
    
    nr_run = 0
    for stn in gv.rs:
        if stn[3] == 100:
            nr_run = 1
            break
    if nr_run:  # Stop all stations except if run by Node-Red
        stations_stop_pid(100 - 1, include=False)
    else:  # Stop all stations
        stations_stop()
    p = gv.pd[pid]  # program data
    next_start = gv.now

    return #TODO Broken - use new schedule builder function and bypass schedule_station

    masid = gv.sd["mas"] - 1 if gv.sd["mas"] else None
    # check each station per boards listed in program up to number of boards in Options
    for b in range(len(p["station_mask"])):  # len == number of bytes
        for s in range(8):
            sid = b * 8 + s  # station index
            if sid == masid:
                continue  # skip, this is master station
            # station duration conditionally scaled by "water level"
            if gv.sd["iw"][b] & (1 << s):  # If ignore water level.
                duration_adj = 1.0
                if gv.sd["idd"]:  # If individual duration per station.
                    duration = p["duration_sec"][sid]
                else:
                    duration = p["duration_sec"][0]
            else:
                duration_adj = (gv.sd["wl"] / 100.0) * plugin_adjustment()
                if gv.sd["idd"]:
                    duration = p["duration_sec"][sid] * duration_adj
                else:
                    duration = p["duration_sec"][0] * duration_adj
            duration = round(duration)  # convert to int
            if (
                p["station_mask"][b]
                & (1 << s)  # if this station is scheduled in this program
                and duration  # station has a duration
            ):
                next_stop = next_start + duration
                pnum = pid + 1
                gv.rs[sid] = [next_start, next_stop, duration, pnum]
                gv.ps[sid] = [pnum, duration]
                if gv.sd["seq"]:
                    next_start = next_stop
    schedule_stations(p["station_mask"])


def run_once(bump=None, pnum=98):
    """
    Runs a one-time program based on a list of durations. One for each station
    gv.rovals must contain a list of durations in seconds.

    Args:
        bump: controls if running program will be stopped (bumped).
        pnum: program number, default 98 (run once). Used in log.

        | bump         | None | None | 0  | 0  | 1   | 1    |
        | ------------ | ---- | ---- | -- | -- | --- | ---- |
        | Sequential   | 0    | 1    | 0  | 1  | 0   | 1    |
        | Stop running | No   | Yes  | No | No | Yes | Yes  |
    """
    stations = [0] * gv.sd["nbrd"]
    if gv.sd["seq"] and bump != 0 or (not gv.sd["seq"] and bump == 1):
        stations_stop()
    next_start = gv.now
    for sid, duration in enumerate(gv.rovals):
        if (
            gv.srvals[sid]  # this station is on
            and not gv.sd["seq"]  # concurrent mode
            and gv.rovals[sid]  # this station has been rescheduled.
        ):
            p_start_s, __, __, p_pnum = gv.rs[sid]
            run_schedule_completed(p_start_s, gv.now, sid, p_pnum, False)
        if duration:  # if this element has a value
            next_stop = next_start + duration
            gv.rs[sid] = [next_start, next_stop, duration, pnum]
            gv.ps[sid] = [pnum, duration]
            if gv.sd["seq"]:
                next_start = next_stop
            stations[sid // 8] += 2 ** (sid % 8)
    schedule_stations(stations)


def load_programs():
    """
    Load program data into memory from /data/programData.json file if it exists.
    Otherwise create an empty programs data list (gv.pd) or convert from old style format.
    """
    try:
        with open("./data/programData.json", "r") as pf:
            gv.pd = json.load(pf)
            gv.pnames = []
            for idx, p in enumerate(gv.pd):
                if p["name"] == "":
                    gv.pnames.append(idx + 1)
                else:
                    gv.pnames.append(str(p["name"]))
    except OSError:
        #  Check if programs.json file exists (old format) and if so, run conversion
        if os.path.isfile("./data/programs.json"):
            import convert_progs

            gv.pd = convert_progs.convert()
        else:
            gv.pd = []  # A config file -- create empty file if not found.
        with open("./data/programData.json", "w") as pf:
            json.dump(gv.pd, pf, indent=4, sort_keys=True)
    return gv.pd


def clear_mm():
    """
    **DEPRECATED**: Replaced by core stations_stop()
    Clear manual mode settings and stop any running stations.
    """
    if gv.sd["mm"]:
        stations_stop()
