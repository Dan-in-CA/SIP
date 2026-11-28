# SIP Helper functions

from __future__ import annotations  # Enables Python 3.10+ syntax in Python 3.9

# standard library imports
import ast
import datetime
import errno
import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from functools import reduce
from hashlib import sha256
from threading import Thread
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# local module imports
import gv
import i18n  # noqa: F401
import web
from blinker import signal
from gpio_pins import set_output
from i18n import _
from web import form

try:
    from gpio_pins import GPIO, pin_rain_sense, set_output

    if gv.use_pigpio:
        import pigpio
        pi = pigpio.pi()
except ImportError:
    print("error importing GPIO pins into helpers")


##############################
# Signal producer helper functions 

new_day = signal("new_day")
def report_new_day(txt=None):
    """
    Send blinker signal indicating that a new day has started.
    """
    new_day.send()


station_completed = signal("station_completed")
def report_station_completed(station, **kw):
    """
    Send blinker signal indicating that a station has completed.
    Include the station number as data.
    """
    station_completed.send(station, **kw)


stations_scheduled = signal("stations_scheduled") #TODO verify if required. Not used.

station_scheduled = signal("station_scheduled")
def report_station_scheduled(snum, **kw):
    """
    Send blinker signal indicating that a station (snum) has been scheduled.
    """
    pnum = gv.rs[snum -1][3]
    if pnum not in gv.pon_list and pnum > 0: # new program started
            gv.pon_list.append(pnum)
            gv.pon_list.sort()
            report_program_start(pnum)
    station_scheduled.send(snum, **kw)


program_start = signal("program_start")
def report_program_start(pnum):
    """
    Send blinker signal indicating that a program (pnum) has been activated
    and in association with a running station.
    """   
    program_start.send(None, pnum = pnum)


program_stop = signal("program_stop")
def report_program_stop(pnum):
    """
    Send blinker signal indicating that a program (pnum) is no longer activated
    in association with a running station.
    """
    program_stop.send(None, pnum = pnum)


# DEPRECATED - replaced by program_start / program_stop
running_program_change = signal("running_program_change")
def report_running_program_change():
    """
    Send blinker signal indicating that running program changed.
    """
    running_program_change.send()    


rain_changed = signal("rain_changed")
def report_rain_changed(txt=None):
    """
    Send blinker signal indicating that rain sensor changed.
    """
    rain_changed.send()


rain_delay_change = signal("rain_delay_change")
def report_rain_delay_change():
    """
    Send blinker signal indicating that rain delay changed.
    """
    rain_delay_change.send()


restarting = signal("restarting")  #: Signal to send on software restart
def report_restart(txt=None):
    """
    Send blinker signal indicating system will restart.
    """
    restarting.send()
    

rebooted = signal("rebooted")
def report_rebooted():
    rebooted.send()

    
rs_ready = signal("rs_ready")  #: Signal to send on gv.rs ready
def report_rs_ready(txt=None):
    """
    Send blinker signal indicating run schedule (gv.rs) is ready
    """
    rs_ready.send()    


plugin_setting_change = signal("plugin_setting_change")
def report_plugin_setting_change(name, **kw) -> None:
    """
    Send blinker signal indicating that plugin settings changed.
    """
    plugin_setting_change.send(name, **kw)


##############################
#### Function Definitions ####


def reboot(wait=1, block=False):
    """
    Stop all stations and reboots the Raspberry Pi from a new thread.
    Set to True at start of thread (recursive).
    """
    if block:
        stop_stations()
        time.sleep(2) # Required for log queue timeout expiration and writing to file
        report_rebooted()
        if gv.use_pigpio:
            pass
        else:
            try:
                GPIO.cleanup()
            except NameError:
                pass
        time.sleep(wait)
        try:
            print(_("Rebooting..."))
        except Exception:
            pass
        subprocess.Popen(["reboot"])
    else:
        t = Thread(target=reboot, args=(wait, True))
        t.start()


def poweroff(wait=1, block=False):
    """
    Powers off the Raspberry Pi from a new thread.
    Set to True at start of thread (recursive).
    """
    if block:
        gv.srvals = [0] * (gv.sd["nst"])
        set_output()
        if gv.use_pigpio:
            pass
        else:
            GPIO.cleanup()
        time.sleep(wait)
        try:
            print(_("Powering off..."))
        except Exception:
            pass
        subprocess.Popen(["poweroff"])
    else:
        t = Thread(target=poweroff, args=(wait, True))
        t.start()


def restart(wait=1, block=False):
    """
    Stop all stations and restarts the software from a new thread.
    Set to True at start of thread (recursive). 
    """
    if block:
        stop_stations()
        time.sleep(2) # Required for log queue timeout expiration and writing to file
        report_restart()
        if gv.use_pigpio:
            pass
        else:
            try:
                GPIO.cleanup()
            except NameError:
                pass
        time.sleep(wait)
        try:
            print(_("Restarting..."))
        except Exception:
            pass
        try:
            command = "systemctl status sip"
            subprocess.check_output(command.split())
            command = "systemctl restart sip"
            subprocess.Popen(command.split())
        except subprocess.CalledProcessError:
            gv.restarted = 0
    else:
        t = Thread(target=restart, args=(wait, True))
        t.start()


def uptime():
    """
    Returns UpTime for RPi
    """
    string = "Error 1: uptime"

    with open("/proc/uptime") as f:
        total_sec = float(f.read().split()[0])
        string = str(timedelta(seconds=total_sec)).split(".")[0]

    return string


def get_ip():
    """
    Returns the IP address of the system if available.
    """
    try:
        arg = "ip route list"
        p = subprocess.Popen(arg, shell=True, stdout=subprocess.PIPE)
        data = p.communicate()
        split_data = data[0].decode(encoding="utf-8").split()
        ipaddr = split_data[split_data.index("src") + 1]
        return ipaddr
    except:
        return "No IP Settings"


def get_rpi_revision():
    """
    Returns the hardware revision of the Raspberry Pi
    using the RPI_REVISION method from RPi.GPIO.
    """
    try:
        from RPi import GPIO

        return GPIO.RPI_REVISION
    except ImportError:
        return 0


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


def mkdir_p(path):
    try:
        os.makedirs(path)
    except OSError as exc:  # Python >2.5
        if exc.errno == errno.EEXIST and os.path.isdir(path):
            pass
        else:
            raise


def check_rain():
    """
    Checks status of an installed rain sensor.
    Handles normally open and normally closed rain sensors
    Sets gv.sd["rs"] to 1 if rain is detected otherwise 0.
    """
    global pi, rain
    rain_sensor = gv.sd["rs"]
    try:
        if gv.sd["rst"] == 1:  # Rain sensor type normally open (default)
            if gv.use_pigpio:
                if not pi.read(pin_rain_sense):  # Rain detected
                    rain_sensor = 1
                else:
                    rain_sensor = 0
            else:
                if (
                    GPIO.input(pin_rain_sense) == rain_sensor
                ):  #  Rain sensor changed, reading and gv.sd["rs"] are inverse.
                    rain_sensor = 1 - rain_sensor  #  toggle
        elif gv.sd["rst"] == 0:  # Rain sensor type normally closed
            if gv.use_pigpio:
                if pi.read(pin_rain_sense):  # Rain detected
                    rain_sensor = 1
                else:
                    rain_sensor = 0
            else:
                if GPIO.input(pin_rain_sense) != rain_sensor:  # Rain sensor changed
                    rain_sensor = 1 - rain_sensor  #  toggle
    except NameError:
        pass
    
    except RuntimeError:
        pass

    if gv.sd["rs"] != rain_sensor:  # Update if rain sensor changed
        gv.sd["rs"] = rain_sensor
        report_rain_changed()


def clear_mm():
    """
    Clear manual mode settings and stop any running stations.
    """
    if gv.sd["mm"]:
        gv.sbits = [0] * (gv.sd["nbrd"] + 1)
        gv.ps = []
        for i in range(gv.sd["nst"]):
            gv.ps.append([0, 0])
        gv.rs = []
        for i in range(gv.sd["nst"]):
            gv.rs.append([0, 0, 0, 0])
        gv.srvals = [0] * (gv.sd["nst"])
        set_output()


def plugin_adjustment():
    """
    Sums irrigation time (water level) adjustments from multiple plugins.

    The adjustment value output from a plugin must be
    a unique element in the gv.sd dictionary with a key starting with "wl_"
    """
    duration_adjustments = [gv.sd[entry] for entry in gv.sd if entry.startswith("wl_")]
    result = reduce(lambda x, y: x * y / 100.0, duration_adjustments, 1.0)
    gv.plugin_adj = result
    return result


def get_cpu_temp() -> str:
    """
    Reads and returns the Celsius temperature of the CPU if available.
    If unit is F, temperature is returned as Fahrenheit otherwise Celsius.
    """
    try:
        if gv.platform == "bo":
            with open("/sys/class/hwmon/hwmon0/device/temp1_input") as cpu_temp:
                res = float(cpu_temp.readline())
            temp = f"{(res / 1000.0):.1f}"
        elif gv.platform == "pi":
            with open("/sys/class/thermal/thermal_zone0/temp") as cpu_temp:
                res = float(cpu_temp.readline())
            temp = f"{(res / 1000.0):.1f}"
        else:
            return ""
        return temp
    except Exception:
        return ""

def total_adjustment():
    """
    Sums irrigation time (water level) adjustments from multiple plugins.
    """
    duration_adjustments = [gv.sd[entry] for entry in gv.sd if entry.startswith('wl_')]
    result = float(gv.sd["wl"])
    for entry in duration_adjustments:
        result *= entry/100.0
    return f'{result:.0f}'


def timestr(t):
    """
    Convert duration in seconds to string in the form h:mm:ss.
    """
    m, s = divmod(t, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h:d}:{m:02d}:{s:02d}"
    else:
        return f"{m:02d}:{s:02d}"


def prog_name(pnum: int) -> str:
    """
    Return the program name
    """
    if pnum == 98:
        return _("Run-once")

    elif pnum == 99:
        return _("Manual")

    elif pnum == 100:
        return "Node-red"

    elif 0 < pnum <= len(gv.pd):
        pid = pnum -1
        if gv.pd[pid]["name"] != "":
            return str(gv.pd[pid]["name"])
        else:
            return "" + str(pnum)
    else:
         return "" + str(pnum)


def log_run():
    """
    Add run data to json log file - most recent first.
    If a record limit is specified (gv.sd["lr"]) the number of records is truncated.
    DEPRECATED: Replaced by station_run_completed() or run_schedule_logger().
    """
    if not gv.sd["lg"]:
        return  # skip
    
    pnum = gv.lrun[1]

    if pnum == 0:  # skip program 0
        return
    
    pid = pnum -1
    sid = gv.lrun[0]
    start = gv.rs[sid][0]
    duration = gv.lrun[2]

    if 0 < pnum < 98:  # calculate effective runtime duration %
        if not gv.sd["idd"]:
            pdur = gv.pd[pid]["duration_sec"][0]
        else:
            pdur = gv.pd[pid]["duration_sec"][sid]

        duration_adj = round((duration * 100) / int(pdur))
    else:
        duration_adj = None

    run_schedule_logger(sid, pid, start, duration, duration_adj)


def run_schedule_completed(sid: int, start: int, stop: int, pnum: int, clear_rs: bool = True) -> None:
    """
    Should be called when running schedule for a station ran out of time,
    was forced to stop, or rescheduled without stopping.
    To be called prior to change to gv.rs[sid].

    sid = station index in gv.rs[]
    start = running schedule start time in sec ( gv.rs[sid][0] )
    stop = effective stop time in sec ( gv.now )
    pnum = program number ( gv.rs[sid][3] )

    Sample usage:
        station_run_completed(sid, gv.rs[sid][0], gv.now, gv.rs[sid][3] )
    
    Do:
    - Calculate effective duration in % based on program schedule duration for the station
    - Report station completed event
    - Update UI display : Reset program schedule ( gv.ps[sid] = [0,0])
    - By default, will reset running station data ( gv.rs[sid] = [0,0,0,0])
    """
  
    if pnum == 0:  # skip program 0
        return
    pid = pnum -1
    snum = sid + 1
    duration = stop - start

    if 0 < pnum < 98:  # calculate effective runtime duration %
        if not gv.sd["idd"]:
            pdur = gv.pd[pid]["duration_sec"][0]
        else:
            pdur = gv.pd[pid]["duration_sec"][sid]

        if pdur:
            duration_adj = round((duration * 100) / int(pdur))
        else:
            duration_adj = None
    else:
        duration_adj = None

    gv.ps[sid] = [0, 0]  # update UI display
    if clear_rs:
        gv.rs[sid] = [0, 0, 0, 0] # clear running schedule data

    report_station_completed(
        snum, pid = pid , start = start, duration = duration,
        duration_adj = duration_adj
    )

    run_schedule_logger(sid, pid, start, duration, duration_adj)


def run_schedule_logger(sid: int, pid: int, start: int, duration: int, duration_adj: int | None ) -> None:
    """
    If log enabled, save completed running station info to json file
    Displayed in the Log tab in the Web UI

    Do:
    - Add run data to json log file - most recent first.
    - If a record limit is specified (gv.sd["lr"]) the number of records is truncated.
    """
  
    if gv.sd["lg"]:  # station log enabled 
        start_time = time.localtime(start)
        pnum = pid + 1
        log_line = {}
        log_line["program"] = prog_name(pid + 1)
        log_line["adjustment"] = str(duration_adj) if duration_adj else "---"
        log_line["station"] = sid
        log_line["duration"] = timestr(duration)
        log_line["start"] = f"{start_time.tm_hour:02d}:{start_time.tm_min:02d}:{start_time.tm_sec:02d}"
        log_line["date"] = time.strftime('%Y-%m-%d', start_time)
        log_line["program_index"] = str(pnum)

        _run_sched_log_queue.put(log_line)


def log_writer(
    msg_queue: queue.Queue, filename: str, batch_size: int = 10, timeout: float = 1.5
):
    """
    Wait for and collects in memory multiple one line messages string,
    and prepend them in reverse order to file.

    Messages are processed in batches to reduce I/O overhead.
    File is updated when one of two conditions is met:
    - number of messages received exceeds batch_size
    - timeout expired since the last message

    If a log limit is specified (gv.sd["lr"]) the number of records
    saved is truncated.

    Should be started from a thread
    Will exit if message is None.
    """

    station_log_signal = signal("station_log_added")

    while True:
        log_messages = []
        msg = ""
        while len(log_messages) < batch_size:
            try:
                msg = msg_queue.get(timeout=timeout)
                if msg is None:
                    msg_queue.task_done()
                    break
                log_messages.append(msg)
            except queue.Empty:
                break

        if log_messages:

            log_messages.reverse()

            lines = []
            for r in log_messages:
                lines.append(json.dumps(r) + "\n")

            try:
                # Read and append existing file content
                with open(filename, encoding="utf-8") as f:
                    for r in f:
                        r = r.strip()
                        if not r:
                            continue
                        lines.append(r + "\n")
            except OSError as e:
                print(f"[Warning] Log file not found or failed reading logs: {e}")

            try:
                # Write to file
                with open(filename, "w", encoding="utf-8") as f:
                    if gv.sd["lr"]:
                        f.writelines(lines[: gv.sd["lr"]])
                    else:
                        f.writelines(lines)
            except (OSError, json.JSONDecodeError, ValueError) as e:
                print(f"[Error] Failed writing logs: {e}")

            finally:
                for _ in log_messages:
                    msg_queue.task_done()
                station_log_signal.send()
                
        if msg is None:
            return


def log_writer_thread_init():
    """
    Initialise the thread used for writing running schedule log messages
    Return a queue for messages and a thread handle
    Should be called once.
    Set to write at every 10 messages or timeout of 1.0 sec.
    """

    log_filename = "./data/log.json"
    log_queue = queue.Queue()
    log_thread = threading.Thread(
        target=log_writer,
        args=(log_queue, log_filename),
        kwargs={"batch_size": 10, "timeout": 1.0},
    )
    log_thread.start()

    return log_queue, log_thread

# run schedule logger message queue and thread handler
_run_sched_log_queue, _run_sched_log_thread = log_writer_thread_init()


def days_since_epoch():
    """ 
    Helper function for calculating interval program day stamp, relative to local device time
    """
    epoch = date(1970, 1, 1)   # no timezone info, so we can treat the epoch start in the local timezone instead of utc
    today = datetime.now()
    current_date = date(today.year, today.month, today.day)
    days = (current_date - epoch).days
    return days


def schedule_stations(stations) -> None:
    """
    Schedule stations/valves/zones to run based on gv.rs[].
    Set gv.ps[] for display in the UI.
    Turns on gv.sd["bsy"]
    """
    if (gv.sd["rd"]   #  If rain delay
        or (gv.sd["urs"]
            and gv.sd["rs"]
            ) #  rain detected by sensor
        ):
        rain = True
    else:
        rain = False

    if gv.sd["seq"]:  # sequential mode, stations run one after another
        accumulate_time = gv.now
        for b in range(len(stations)):  # stations is a list of bitmasks in the program, one per board
            for s in range(8):
                sid = b * 8 + s  # station index
                if (not gv.rs[sid][2]
                    or gv.halted[sid]
                    ):  # if station has no duration or was halted by stop_stations()
                    continue # skip
                if (not rain
                    or gv.sd["ir"][b] & 1 << s 
                    ):  # if no rain or station ignores rain
                    if accumulate_time >= gv.rs[sid][1]: # is later than run time of station
                            gv.rs[sid] = [0, 0, 0, 0]
                            continue
                    elif (accumulate_time > gv.rs[sid][0]
                            and accumulate_time < gv.rs[sid][1]
                        ): # if starting in scheduled period, resume with remaining station run time
                        gv.rs[sid][0] = accumulate_time # change start time
                        gv.rs[sid][2] = gv.rs[sid][1] - accumulate_time  # set duration to time remaining
                        accumulate_time = gv.rs[sid][1] + int(gv.sd["sdt"]) # add station delay to stop time for next station
                        report_station_scheduled(sid+1)  # station number
                        gv.sd["bsy"] = 1
                    else:                      
                        gv.rs[sid][0] = accumulate_time # change start time
                        accumulate_time += gv.rs[sid][2]  # add duration
                        gv.rs[sid][1] = accumulate_time  # set new stop time
                        accumulate_time = gv.rs[sid][1] + int(gv.sd["sdt"]) # add station delay to stop time for next station
                        report_station_scheduled(sid+1)  # station number
                        gv.sd["bsy"] = 1
                else: # if rain and station does not ignore, clear station
                    gv.sbits[b] &= ~1 << s # turn off station sbit
                    gv.rs[sid] = [0, 0, 0, 0]

                # update gv.ps for display
                gv.ps[sid] = [ gv.rs[sid][3], gv.rs[sid][2] ]

    else:  # concurrent mode, stations allowed to run in parallel
        for b in range(len(stations)):
            for s in range(8):
                sid = b * 8 + s  # station index
                if not stations[b] & 1 << s:
                    continue  # skip stations not in prog # or already running
                if (not gv.rs[sid][2]
                    or gv.halted[sid]
                    ):  # if station has no duration or was halted by stop_stations()
                    continue # skip
                if (not rain
                    or gv.sd["ir"][b] & 1 << s
                ):  # if no rain or station ignores rain
                    if (gv.now > gv.rs[sid][0]
                        and gv.now < gv.rs[sid][1]
                        ): # if starting in scheduled period, resume with remaining station run time
                        gv.rs[sid][0] = gv.now # change start time to now
                        gv.rs[sid][2] = gv.rs[sid][1] - gv.now  # set duration to time remaining
                    else:
                        gv.rs[sid][0] = gv.now
                        gv.rs[sid][1] = gv.now + gv.rs[sid][2]
                    report_station_scheduled(sid+1)
                    gv.sd["bsy"] = 1
                else:  # if rain and station does not ignore, clear station
                    gv.sbits[b] &= ~1 << s
                    gv.rs[sid] = [0,0,0,0]
        
                # update gv.ps for display
                gv.ps[sid] = [ gv.rs[sid][3],  gv.rs[sid][2] ]

    report_rs_ready()

def stop_onrain():
    """
    Stop stations that do not ignore rain.
    """
    do_set_output = False
    for b in range(gv.sd["nbrd"]):
        for s in range(8):
            sid = b * 8 + s  # station index
            if gv.sd["ir"][b] & 1 << s:  # if station ignores rain...
                continue
            elif not all(v == 0 for v in gv.rs[sid]):
                gv.srvals[sid] = 0
                do_set_output = True
                gv.sbits[b] &= ~1 << s  # Clears stopped stations from display
                run_schedule_completed(sid, gv.rs[sid][0], gv.now, gv.rs[sid][3])
    if do_set_output:
        set_output()


def stop_stations():
    """
    Stop all running stations output, clear schedules and send to log.
    """
    gv.halted =  gv.srvals
    gv.srvals = [0] * (gv.sd["nst"])
    set_output() #  This stops all stations
    gv.sbits = [0] * (gv.sd["nbrd"] + 1)
    # log data for halted station
    for sid in range(len(gv.halted)):
        if sid == gv.sd["mas"] -1:  # skip master:
            continue
        if gv.halted[sid]:
            run_schedule_completed(sid, gv.rs[sid][0], gv.now, gv.rs[sid][3], False)
    # clear schedules
    gv.rs = [[0, 0, 0, 0] for x in range(gv.sd["nst"])]
    gv.ps = [[0, 0] for x in range(gv.sd["nst"])] 


def stop_stations_pid(pid: int) -> None:
    """
    Remove running stations for program pid.
    """
    pnum = pid + 1  # program number
    for sid in range(len(gv.rs)):
        if gv.rs[sid][3] == pnum:
            start, stop, _, pnum = gv.rs[sid]
            run_schedule_completed(sid, start, stop, pnum)


def station_stop_on_rain(b: int, s: int) -> bool:
    """
    Return True if rain detected or rain delay timer not expired
    b = station board index
    s = station bit
    """
    return (
        gv.sd["rd"]  #  rain detected by sensor
        or (
            gv.sd["urs"] and gv.sd["rs"]  # rain delay or
        )
        and not gv.sd["ir"][b] & 1 << s  # station ignore rain
    )
            
            
def preempt_program():
    """
    Stop all running stations, clear schedules.
    """
    if gv.pon:
        gv.halted =  gv.srvals
        gv.srvals = [0] * gv.sd["nst"]       
        set_output() #  This stops all stations
        gv.sbits = [0] * (gv.sd["nbrd"] + 1)
        
        # log data for halted station
        for sid in range(len(gv.halted)):
            if sid == gv.sd["mas"] -1:  # skip master:
                continue
            if gv.halted[sid]:
                run_schedule_completed(sid, gv.rs[sid][0], gv.now, gv.rs[sid][3])
        
        gv.rs = [[0, 0, 0, 0] for x in range(gv.sd["nst"])]
        gv.ps = [[0, 0] for x in range(gv.sd["nst"])]           
        gv.pon = None
        # gv.halted = [0] * gv.sd["nst"]


def read_log():
    """
    Read data from irrigation log file.
    """
    result = []
    try:
        with open("./data/log.json") as logf:
            records = logf.readlines()
            for i in records:
                try:
                    rec = ast.literal_eval(json.loads(i))
                except ValueError:
                    rec = json.loads(i)
                result.append(rec)
        return result
    except OSError:
        return result

def clear_stations():
    for sid, stn in enumerate(gv.rs):
        if stn[3] == 100:
            continue # skip stations run by node-red
        run_schedule_completed(sid, stn[0], gv.now, stn[3])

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
    if nr_run:
        clear_stations()
    else:
        preempt_program()
        # stop_stations()
    p = gv.pd[pid]  # program data
    next_start = gv.now
    
    # check each station per boards listed in program up to number of boards in Options                           
    for b in range(len(p["station_mask"])):  # len == number of bytes
        for s in range(8):
            sid = b * 8 + s  # station index      
            if sid == gv.sd["mas"] - 1: 
                continue  # skip, this is master station                               
            # station duration conditionally scaled by "water level"
            if gv.sd["iw"][b] & 1 << s: # If ignore water level.
                duration_adj = 1.0
                if gv.sd["idd"]:  # If individual duration per station.
                    duration = p["duration_sec"][sid]
                else:
                    duration = p["duration_sec"][0]
            else:
                duration_adj = (
                    gv.sd["wl"] / 100.0
                ) * plugin_adjustment()
                if gv.sd["idd"]:
                    duration = (
                        p["duration_sec"][sid] * duration_adj
                    )
                else:
                    duration = p["duration_sec"][0] * duration_adj
            duration = round(duration)  # convert to int
            if (p["station_mask"][b] & 1 << s  # if this station is scheduled in this program
                and duration # station has a duration
                ):                                   
                next_stop = next_start + duration
                pnum = pid + 1
                gv.rs[sid] = [ next_start, next_stop, duration , pnum ]
                gv.ps[sid] = [ pnum,  duration ]
                if gv.sd["seq"]:
                    next_start = next_stop
    schedule_stations(p["station_mask"])  

def run_once(bump = None, pnum = 98):
    """
    Runs a one-time program based on a list of durations. One for each station
    gv.rovals must contain a list of durations in seconds.
    Arguments:
    bump: controls if running program will be stopped (bumped).
    pnum: program number, default 98 (run once). Used in log.

    | bump         | None | None | 0  | 0  | 1   | 1    |
    | Sequential   | 0    | 1    | 0  | 1  | 0   | 1    |
    | Stop running | No   | Yes  | No | No | Yes | Yes  |
    """
    stations = [0] * gv.sd["nbrd"]
    if(gv.sd["seq"] and bump != 0
        or (not gv.sd["seq"] and bump == 1)
        ):
        stop_stations()
    next_start = gv.now
    for sid, duration in enumerate(gv.rovals):
        if (gv.srvals[sid]  # this station is on
            and not gv.sd["seq"]  # concurrent mode
            and gv.rovals[sid]  # this station has been rescheduled.
            ):
            run_schedule_completed(sid, gv.rs[sid][0], gv.now, gv.rs[sid][3], False)
        if duration:  # if this element has a value
            next_stop = next_start + duration
            gv.rs[sid] = [ next_start, next_stop, duration , pnum ]
            gv.ps[sid] = [ pnum,  duration ]
            if gv.sd["seq"]:
                next_start = next_stop            
            stations[sid // 8] += 2 ** (sid % 8)               
    schedule_stations(stations)


def jsave(data, fname):
    """
    Save data to a json file.
    """
    with open("./data/" + fname + ".json", "w") as f:
        json.dump(data, f, indent=4, sort_keys=True)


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


def password_hash(passphrase):
    """
    Generate passphrase hash using sha256.
    """
    pwd_hash = sha256(passphrase.encode()).hexdigest()
    return pwd_hash


########################
#### Login Handling ####


def check_login(redirect=False):
    """
    Check login.
    """
    qdict = web.input()
    try:
        if gv.sd["upas"] == 0:
            return True

        if web.config._session.user == "admin":
            return True
    except KeyError:
        pass

    if "pw" in qdict:
        if gv.sd["passphrase"] == password_hash(qdict["pw"]):
            return True
        if redirect:
            raise web.unauthorized()
        return False

    if redirect:
        raise web.seeother("/login")
    return False


signin_form = form.Form(
    form.Password(
        name='password', description=_("Passphrase") + ":", value=''
        ),

    validators=[
        form.Validator(
            _("Incorrect passphrase, please try again"),
            lambda x: gv.sd["passphrase"] == password_hash(x.password),
        )
    ],
)


def get_input(qdict, key, default=None, cast=None):
    """
    Checks data returned from a UI web page.
    """
    result = default
    if key in qdict:
        result = qdict[key]
        if cast is not None:
            result = cast(result)
    return result


def convert_temp(temp, from_unit='C', to_unit='F'):
    """
      Convert Temperature
      supported units :
      Celsius, Fahrenheit, Kelvin
     """
    try:
        temp = float(temp)
    except(ValueError, TypeError):
        return float('nan')

    from_unit = from_unit.upper()  # handle lower case input
    to_unit = to_unit.upper()

    if from_unit == to_unit:
        return round(temp, 2)
    if from_unit == 'C':
        if to_unit == 'F':
            temp = (1.8 * temp) + 32
        elif to_unit == 'K':
            temp += 273.15
    elif from_unit == 'F':
        c_temp = (temp - 32) * 5 / 9
        return convert_temp(c_temp, 'C', to_unit)
    elif from_unit == 'K':
        c_temp = temp - 273.15
        return convert_temp(c_temp, 'C', to_unit)

    return round(temp, 2)

def temp_string(temp, unit):
    if math.isnan(temp):
        return "--"
    return str(temp) + "° " + unit
