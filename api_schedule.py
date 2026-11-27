# Web API station schedule handler
#
# Used to query the station schedule history, active running stations
# and programs planned station schedule for a specific date.
# Primary use is by Web UI to built the station graph display.
# Query results are cached. The cached results are cleared when related source
# data is changed or on demand.

from __future__ import annotations  # Enables Python 3.10+ syntax in Python 3.9

# standard library imports
import json
from datetime import date, datetime, timedelta
from threading import RLock

# local module imports
import gv
import web
from blinker import signal
from helpers import prog_name, read_log
from scheduler import prog_station_sched_date
from webpages import ProtectedPage

#############################
# Local constants and variables
#

CACHE_MAX_SIZE = 15  # max number of cached dates and options

##############################
# Local helper functions
#
# TODO: Some functions could be moved to helpers.py for reusability.


def clock_time_to_seconds(time_str: str) -> int:
    """
    Convert clock time string as HH:MM:SS, MM:SS or SS to total seconds
    """
    try:
        parts = time_str.split(":")
        if len(parts) > 3:
            raise ValueError(f"Invalid time format: {time_str}")
        duration = 0
        for i in range(0, len(parts), 1):
            k = int(parts[i])
            if 0 <= k <= 59:
                duration = duration * 60 + k
            else:
                raise ValueError(f"Invalid time format: {time_str}")
        return duration
    except (ValueError, TypeError, AttributeError):
        # Gracefully handle non-strings, None values, or non-numeric text
        return 0


def get_api_option_str(
    options: dict, parameter: str, default: str, values: list
) -> str:
    """
    Get API validated parameter value from a case insensitive option list.
    Return default value if invalid or not present
    """
    value = str(options.get(parameter, "")).lower()
    return value if value in values else default


##############################
# Local functions
#


class _schedule_cache:
    """
    Simple Station Schedule Cache for API Schedule
    Cache data for specific dates and options.
    The cache is cleared when the underlying schedule data sources change.
    """

    def __init__(self, size: int = CACHE_MAX_SIZE):
        self._cache = {}
        self._cache_lock = RLock()  # Lock to ensure thread-safe access to the cache
        self._size = size
        self._verbose = False

        # Minimal set of signals invalidating the Web API schedule cache.
        self._monitored_signals_names = {
            "station_log_added": self._clear_today,
            "program_schedule_change": self._clear_today_onwards,
            "rain_changed": self._clear_today_onwards,
            "station_names": self._clear_today_onwards,
            "station_scheduled": self._clear_today,
        }
        self._monitored_signals = {}
        self._monitored_signals_lock = RLock()
        self._start_listening()

    def _cache_collector(self, timeout: int = 3600) -> None:
        """
        Remove item(s) from the cache if the last access time exceeds the limit.
        :param timeout: Time in seconds after which the cache item is considered
            expired (default: 3600 seconds = 1 hour)
        """
        with self._cache_lock:
            for key in list(self._cache.keys()):
                if (
                    datetime.now() - self._cache[key]["last_access"]
                ).total_seconds() > timeout:
                    del self._cache[key]
                    self._log(f"EXPIRED {key}")

    def clear(self) -> None:
        """
        Empty the cache.
        """
        with self._cache_lock:
            self._cache.clear()
            self._log("CLEAR ALL")

    def _clear_today(self, name):
        """
        Clear today cached items
        """
        self._cache_collector()
        today = date.today()
        with self._cache_lock:
            keys_to_remove = [
                key
                for key in self._cache
                if datetime.strptime(key.split("_")[0], "%Y-%m-%d").date() == today
            ]
            for key in keys_to_remove:
                del self._cache[key]
                self._log(f"CLEAR TODAY {key}")

        gv.schedule_last_update_s = gv.now

    def _clear_today_onwards(self, name):
        """
        Clear cached items starting from today
        """
        self._cache_collector()
        today = date.today()
        with self._cache_lock:
            keys_to_remove = [
                key
                for key in self._cache
                if datetime.strptime(key.split("_")[0], "%Y-%m-%d").date() >= today
            ]
            for key in keys_to_remove:
                del self._cache[key]
                self._log(f"CLEAR TODAY ONWARDS {key}")

        gv.schedule_last_update_s = gv.now

    def get(self, cache_key: str) -> str | None:
        """
        Retrieve the cached data for the given cache_key, if it exists.
        Update the hit count and last access time.
        """
        self._cache_collector()

        with self._cache_lock:
            if cache_key in self._cache:
                self._cache[cache_key]["hit"] += 1
                self._cache[cache_key]["last_access"] = datetime.now()
                self._log(f"RETRIEVE {cache_key}")
                return self._cache[cache_key]["data"]
            else:
                self._log(f"MISSING {cache_key}")
                return None

    def get_cache_key(
        self, date_d: date, dtFormat: str, scope: str, pNames: str
    ) -> str:
        """
        Return the cache key used based on the Web API date, scope, pName
        and dtFormat options.
        """
        return f"{date_d.strftime('%Y-%m-%d')}_{scope}_{pNames}_{dtFormat}"

    def set(self, cache_key: str, data: str) -> None:
        """
        Store the data in the cache with the given cache_key.
        If the cache exceeds the maximum size, remove the item with the lowest hit count
        and oldest last access time.
        """
        self._cache_collector()

        with self._cache_lock:
            while cache_key not in self._cache and len(self._cache) >= self._size:
                # Remove the items with the lowest hit count and oldest last access time
                # Sorted by hit count first (ascending), then by last access time (ascending)
                oldest = min(
                    self._cache,
                    key=lambda k: (
                        self._cache[k]["hit"],
                        self._cache[k]["last_access"],
                    ),
                )
                del self._cache[oldest]
                self._log(f"REMOVE {oldest}")

            self._cache[cache_key] = {
                "data": data,
                "hit": 0,
                "last_access": datetime.now(),
            }
            self._log(f"ADD {cache_key}")

    def _start_listening(self):
        """Connect to monitored signals"""
        with self._monitored_signals_lock:
            if len(self._monitored_signals) > 0:  # Already listening
                return

            for signal_name, action in self._monitored_signals_names.items():
                self._monitored_signals[signal_name] = signal(signal_name)
                self._monitored_signals[signal_name].connect(action)
            self._log("EVENT CONNECT")

    def _stop_listening(self):
        """Disconnect from monitored signals"""
        with self._monitored_signals_lock:
            if len(self._monitored_signals) == 0:  # Not listening
                return

            for signal_name, action in self._monitored_signals.items():
                self._monitored_signals[signal_name].disconnect(action)
            self._monitored_signals = {}
            self._log("EVENT DISCONNECT")

    def _log(self, message: str = ""):
        """Send cache trace message to terminal if verbose is set"""
        if self._verbose:
            print(
                f"WEB API - Schedule - Cache [{len(self._cache)}:{self._size}]: {message}"
            )

    def verbose(self, val: bool | None = None) -> bool:
        if val is None:
            return self._verbose

        if val == self.verbose:
            return self._verbose
        
        if val: # Change verbose
            self._verbose = True
            self._log("VERBOSE ON")
        else:
            self._log("VERBOSE OFF")
            self._verbose = False
        return self._verbose


_sched_cache = _schedule_cache()


##############################
# Public Functions
#


class api_schedule(ProtectedPage):
    """
    Simple Station Schedule Query API to be used with wep.py
    Return ended, active and planned scheduled stations for a specific date.

    Station schedule periods data sources:
       ended:    logfile
       active:   gv.rs[]
       planned:  program station scheduler

    Query parameters:
    - clearCache: If present, clear schedule cache before responding.
        For testing purpose only.
    - date: YYYY-MM-DD (default: today)
    - dtFormat: Device time date and time format.
        Values: {epoch, iso}. Default: epoch.
    - pNames: add program names to the schedule based on scope.
        Values: {active, all, ended, none, planned}. Default: all.
    - scope: control the data source included in the response
        Values: {active, all, ended, merged, planned}. Default: merged.
    - verbose: print cache logs messages to terminal. For testing only.
        Values: {off, on}, Default: off

    Query parameters values definitions:
    - dtFormat:
        - epoch: List of integers containing
            [ UTC epoch seconds , ISO UTC offset seconds],
        - iso: ISO 8601 format with timezone offset string
    - pNames and scope:
        - all: all data sources schedules and program names without filtering
            duplicate
        - ended: use data from station ended stored in the logfile
        - merged [scope only]: combined the data sources from
            logfile (past / ended), running stations (present / active)
            and planned program station list (future) avoiding duplicates
        - none [pNames only]: don't use any data source
        - planned: use planned program station list only for that day.

    Return schedule list as [ [start, stop, sid, pid, cycle, scope, pName] ]
    - start: start date and time with specified format (epoch or iso)
    - stop: stop date and time with specified format (epoch or iso)
    - sid: station number (0 based)
    - pid: program index (0 based)
    - cycle: cycle number for interval programs starting at 1, otherwise 0.
        Only valid for planned station schedule.
    - scope: schedule origin :
        "E" = Ended (log entries),
        "A" = Active running stations,
        "P" = Planned program schedule.
    - pName: program name string or "Manual Mode" or "Run-once Program"
        or "Node-red Program".

    Note:The returned station schedule start and stop data and time may be outside
        the requested date if a program started before midnight or ended after
        midnight.

    Results are cached. Cache is cleared on data source change.
    """

    def __init__(self):
        super().__init__()
        self.tz = gv.tz_info

    def _fmt_dt(self, epoch_s: int, format: str) -> str | list:
        dt = datetime.fromtimestamp(epoch_s, tz=self.tz)

        if format == "iso":
            return dt.isoformat()
        else:
            utc_offset = int((dt.utcoffset() or timedelta(0)).total_seconds())
            return [epoch_s, utc_offset]

    def GET(self):
        qDict = web.input()
        today = date.today()

        # Verbose - enable/disable cache log messages to terminal
        verbose = get_api_option_str(qDict, "verbose", "", ["off", "on"])
        if verbose == "on":
            _sched_cache.verbose(True)
        elif verbose == "off":
            _sched_cache.verbose(False)

        # Clear data cache
        if "clearCache" in qDict:
            _sched_cache.clear()

        # Date parameter
        date_d = today
        if "date" in qDict:
            date_str = qDict["date"]
            try:
                # %Y = 4-digit year, %m = 2-digit month, %d = 2-digit day
                date_d = datetime.strptime(date_str, "%Y-%m-%d").date()
            except ValueError:
                web.header("Content-Type", "application/json")
                return json.dumps({"error": "Invalid date format. Use YYYY-MM-DD."})

        # Date and time format option
        dtFormat = get_api_option_str(qDict, "dtFormat", "epoch", ["epoch", "iso"])

        # Program names option
        pNames = get_api_option_str(
            qDict, "pNames", "all", ["active", "all", "ended", "none", "planned"]
        )

        # Schedule Scope option
        scope = get_api_option_str(
            qDict, "scope", "merged", ["active", "all", "ended", "merged", "planned"]
        )

        cache_key = _sched_cache.get_cache_key(date_d, dtFormat, scope, pNames)

        # Check if the schedule for this date is already cached
        if data := _sched_cache.get(cache_key):
            web.header("Content-Type", "application/json")
            return data

        # Compose the station schedules for the specified date not in cache
        data = []
        yesterday = today - timedelta(days=1)

        # Get ended station schedules from log file
        if date_d <= today and scope in ["all", "ended", "merged"]:
            records = read_log()
            before_date_d = date_d - timedelta(days=1)
            for event in records:
                event_date = date(*map(int, event["date"].split("-")))

                if event_date in [
                    date_d,
                    before_date_d,
                ]:  # process desired date and unfinished schedule from previous day
                    start_s = int(
                        datetime.strptime(
                            event["date"] + " " + event["start"], "%Y-%m-%d %H:%M:%S"
                        ).timestamp()
                    )
                    duration = clock_time_to_seconds(event["duration"])
                    stop_s = start_s + duration

                    start_d = datetime.fromtimestamp(start_s, tz=self.tz).date()
                    stop_d = datetime.fromtimestamp(stop_s, tz=self.tz).date()
                    if (
                        start_d == before_date_d and stop_d != date_d
                    ):  # skip previous day completed schedule
                        continue

                    sid = event["station"]
                    pid = (
                        int(event.get("program_index", None))
                        if event.get("program_index", None) is not None
                        else -1
                    )
                    cycle = 0
                    try:
                        adjustment = int(event.get("adjustment", -1))
                    except (ValueError, TypeError):
                        adjustment = -1
                    pName = ""
                    if pNames in ["all", "ended"]:
                        pName = event.get("program", "")
                        if pName == "" and pid >= 0:
                            pName = prog_name(pid + 1)
                    data.append(
                        [
                            self._fmt_dt(start_s, dtFormat),
                            self._fmt_dt(stop_s, dtFormat),
                            sid,
                            pid,
                            cycle,
                            adjustment,
                            "E",
                            pName,
                        ]
                    )

        # Get active station schedule from gv.rs[]
        if (date_d == today or date_d == yesterday) and scope in [
            "active",
            "all",
            "merged",
        ]:
            for sid, rs_entry in enumerate(gv.rs):
                start_s, stop_s, _, pnum = rs_entry
                if start_s > 0 and stop_s > 0:  # Active station schedule only
                    pid = pnum - 1
                    pName = prog_name(pid + 1) if pNames in ["active", "all"] else ""
                    data.append(
                        [
                            self._fmt_dt(start_s, dtFormat),
                            self._fmt_dt(stop_s, dtFormat),
                            sid,
                            pid,
                            0,
                            -1,
                            "A",
                            pName,
                        ]
                    )

        # Get planned station schedule for the specified date
        if date_d >= today and scope in ["all", "merged", "planned"]:
            planned_sched = prog_station_sched_date(date_d)
            now_s = gv.now
            for s in planned_sched:
                start_s, stop_s, sid, pnum, cycle = s
                # Exclude schedule that started in the past, unless asked for it
                if start_s < now_s and scope != "planned":
                    continue
                pid = pnum - 1
                pName = prog_name(pid + 1) if pNames in ["all", "planned"] else ""
                data.append(
                    [
                        self._fmt_dt(start_s, dtFormat),
                        self._fmt_dt(stop_s, dtFormat),
                        sid,
                        pid,
                        cycle,
                        -1,
                        "P",
                        pName,
                    ]
                )

        # Cache the schedule for this date
        cache_key = _sched_cache.get_cache_key(date_d, dtFormat, scope, pNames)
        json_data = json.dumps(data)
        _sched_cache.set(cache_key, json_data)

        web.header("Content-Type", "application/json")
        return json_data
