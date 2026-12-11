# SIP Signal reporting helper functions


# standard library imports
# sip module imports
import gv
from blinker import signal

# local submodule imports
from .time import get_duration

##############################
# Signal producer functions
#

_new_day = signal("new_day")


def report_new_day(txt=None):
    """
    Send blinker signal indicating that a new day has started.
    """
    _new_day.send()


_station_scheduled = signal("station_scheduled")


_program_started = signal("program_started")


def _report_program_started(pnum):
    """
    Send blinker signal indicating that a program (pnum) has been activated
    and in association with a running station.
    """
    _program_started.send(None, pnum=pnum)


_program_started = signal("program_started")


def report_station_scheduled(snum, **kw):
    """
    Send blinker signal indicating that a station (snum) has been scheduled.
    """
    sid = snum - 1
    start_s, stop_s, _, pnum = gv.rs[sid]

    # set display values
    duration, _ = get_duration(start_s, stop_s)
    gv.ps[sid] = [pnum, duration]

    hold_over = max(gv.sd["sdt"], 0)
    if pnum not in gv.pon_dict:
        gv.pon_dict[pnum] = hold_over
        _report_program_started(pnum)

    _station_scheduled.send(snum, **kw)


_station_start = signal("station_start")


def report_station_start(snum, **kw):
    """
    Send blinker signal indicating that a station (snum) has started.
    """
    sid = snum - 1
    start_s, stop_s, __, pnum = gv.rs[sid]

    hold_over = max(gv.sd["sdt"], 0)
    if pnum not in gv.pon_dict:
        gv.pon_dict[pnum] = hold_over
        _report_program_started(pnum)

    # set display values
    duration, _ = get_duration(start_s, stop_s)
    gv.ps[sid] = [pnum, duration]

    _station_start.send(snum, **kw)


_station_completed = signal("station_completed")


def report_station_completed(station, **kw):
    """
    Send blinker signal indicating that a station has completed.
    Include the station number as data.
    """
    _station_completed.send(station, **kw)


_program_started = signal("program_started")


def report_program_started(pnum):
    """
    Send blinker signal indicating that a program (pnum) has been activated
    and in association with a running station.
    """
    _program_started.send(None, pnum=pnum)


_program_completed = signal("program_completed")


def report_program_completed(pnum):
    """
    Send blinker signal indicating that a program (pnum) is no longer activated
    in association with a running station.
    """
    _program_completed.send(None, pnum=pnum)


_running_program_change = signal("running_program_change")


def report_running_program_change():
    """
    **DEPRECATED:** Replaced by report_program_started() / report_program_completed()
    Send blinker signal indicating that running program changed.
    """
    _running_program_change.send()


_rain_changed = signal("rain_changed")


def report_rain_changed(txt=None):
    """
    Send blinker signal indicating that rain sensor changed.
    """
    _rain_changed.send()


_rain_delay_change = signal("rain_delay_change")


def report_rain_delay_change():
    """
    Send blinker signal indicating that rain delay changed.
    """
    _rain_delay_change.send()


_restarting = signal("restarting")  #: Signal to send on software restart


def report_restart(txt=None):
    """
    Send blinker signal indicating system will restart.
    """
    _restarting.send()


_rebooted = signal("rebooted")


def report_rebooted():
    _rebooted.send()


_rs_ready = signal("rs_ready")  #: Signal to send on gv.rs ready


def report_rs_ready(txt=None):
    """
    Send blinker signal indicating run schedule (gv.rs) is ready
    """
    _rs_ready.send()


_plugin_setting_change = signal("plugin_setting_change")


def report_plugin_setting_change(name, **kw) -> None:
    """
    Send blinker signal indicating that plugin settings changed.
    """
    _plugin_setting_change.send(name, **kw)
