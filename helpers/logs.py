# SIP Station logs helper functions

from __future__ import annotations  # Enables Python 3.10+ syntax in Python 3.9

# standard library imports
import ast
import json
import queue
import threading
import time

# sip module imports
import gv
from blinker import signal

# local submodule imports
from .signals import report_station_completed
from .time import get_duration
from .utils import prog_name, seconds_to_time_str

##############################
# Public Functions
#


def log_run():
    """
    **DEPRECATED:** Replaced by core station_run_completed() or run_schedule_logger().
    Add run data to json log file - most recent first.
    If a record limit is specified (gv.sd["lr"]) the number of records is truncated.
    """
    if not gv.sd["lg"]:
        return  # skip

    pnum = gv.lrun[1]

    if pnum == 0:  # skip program 0
        return

    pid = pnum - 1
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


def read_log():
    """
    Read data from irrigation log file.
    Note: Logs are stored and read in reverse chronological order (LIFO)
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


def run_schedule_completed(
    start: int, stop: int, sid: int, pnum: int, clear_rs: bool = True
) -> None:
    """
    Should be called when running schedule for a station ran out of time,
    was forced to stop, or rescheduled without stopping.
    To be called prior to change to gv.rs[sid].

    Args:
        sid: station index in gv.rs[]
        start: running schedule start time in sec
        stop: effective stop time in sec
        pnum: program number
        clear_rs: if True, clear running station schedule parameters.
            Use False to report and log a schedule before change
            (ex: stop, pnum) (Default = True)
        report: report schedule completed (Default = True)
        log: add to station log file (Default = True)

    Do:
    - Calculate effective duration in % based on program schedule duration for the station
    - Report station completed event
    - Update UI display : Reset program schedule ( gv.ps[sid] = [0,0])
    - By default, will reset running station data ( gv.rs[sid] = [0,0,0,0])
    """

    if pnum == 0:  # skip program 0
        gv.rs[sid] = [0, 0, 0, 0]
        return
    pid = pnum - 1
    snum = sid + 1
    duration, _ = get_duration(start, stop)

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
        gv.rs[sid] = [0, 0, 0, 0]  # clear running schedule data

    report_station_completed(
        snum, pid=pid, start=start, duration=duration, duration_adj=duration_adj
    )

    run_schedule_logger(sid, pid, start, duration, duration_adj)


def run_schedule_logger(
    sid: int, pid: int, start: int, duration: int, duration_adj: int | None
) -> None:
    """
    If log enabled, save completed running station info to json file
    Displayed in the Log tab in the Web UI
    Add run data to json log file - most recent first.
    If a record limit is specified (gv.sd["lr"]) the number of records is truncated.
    """

    if gv.sd["lg"]:  # station log enabled
        start_time = time.localtime(start)
        pnum = pid + 1
        log_line = {}
        log_line["program"] = prog_name(pid + 1)
        log_line["adjustment"] = str(duration_adj) if duration_adj else "---"
        log_line["station"] = sid
        log_line["duration"] = seconds_to_time_str(duration)
        log_line["start"] = (
            f"{start_time.tm_hour:02d}:{start_time.tm_min:02d}:{start_time.tm_sec:02d}"
        )
        log_line["date"] = time.strftime("%Y-%m-%d", start_time)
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
                gv.station_log_update = gv.now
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
