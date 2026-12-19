# Station schedule reporter

# This module query the station schedule history (logs), active running stations (gv.rs[])
# and programs planned station schedule by schedule_builder.py for a specific date.
#
# Primary use is by Web UI to built the station graph display.
# Query results are cached. The cached results are cleared when related source
# data is changed or on demand.
#
# When a sip event invalidate the cache data, signal "schedule_updated" is published to indicate
# that new data can be queried.
#


from __future__ import annotations  # Enables Python 3.10+ syntax in Python 3.9

# standard library imports
import json
import math
from datetime import date, datetime, timedelta
from threading import RLock

# sip module imports
import gv
from blinker import signal
from helpers import prog_name, read_log, time_str_to_seconds

# local submodule imports
from .schedule_builder import prog_station_sched_date
from .time import dst_transition

#############################
# Local constants and variables
#

CACHE_MAX_SIZE = 15  # max number of cached dates and options

##############################
# Local helper functions
#
# TODO: Some functions could be moved to helpers.py for reusability.


def get_api_option_str(
    options: dict, parameter: str, default: str, values: list
) -> str:
    """
    Get API validated parameter value from a case insensitive option list.
    Return default value if invalid or not present
    """
    value = str(options.get(parameter, "")).lower()
    return value if value in values else default


def get_api_option_bool(
    options: dict, parameter: str, default: bool | None = None
) -> bool | None:
    """
    Get API validated parameter value from a case insensitive option boolean.
    - True equivalents are ["true", "1", "on"]
    - False equivalents are ["false", "0", "off"]

    Return default value if invalid or not present (default: None)
    """
    value = str(options.get(parameter, None)).lower()
    if value is None:
        return None
    if value in ["true", "1", "on"]:
        return True
    if value in ["false", "0", "off"]:
        return False
    return default


class uniqueStringTable:
    """Built a list of unique string with unique id"""

    def __init__(self, start_id: int = 0):
        self._to_id = {}
        self._next_id = start_id

    def add(self, text: str) -> int:
        clean = text.strip()
        item_id = self._to_id.get(clean)
        if item_id is None:
            item_id = self._next_id
            self._to_id[text] = item_id
            self._next_id += 1
        return item_id

    def export(self) -> list:
        return [[item_id, text] for text, item_id in self._to_id.items()]


##############################
# Local functions
#


def _fmt_dt(epoch_s: int, format: str) -> str | list | None:

    if math.isinf(epoch_s) or epoch_s == None:
        return None

    dt = datetime.fromtimestamp(epoch_s, tz=gv.tz_info)

    if format == "iso":
        return dt.isoformat()
    else:
        utc_offset = int((dt.utcoffset() or timedelta(0)).total_seconds())
        return [epoch_s, utc_offset]


class _schedule_cache:
    """
    Simple Station Schedule Cache for API Schedule
    Cache data for specific dates and options.
    The cache is cleared when the underlying schedule data sources change.
    Todays schedule is not cached if system is disabled or in manual mode
    """

    def __init__(self, size: int = CACHE_MAX_SIZE):
        self._cache = {}
        self._cache_lock = RLock()  # Lock to ensure thread-safe access to the cache
        self._size = size
        self._verbose = False

        self.schedule_updated = signal("schedule_updated")

        # Minimal set of signals invalidating the Web API schedule cache.
        self._monitored_signals_names = {
            "station_log_added": self._clear_today,
            "program_schedule_change": self._clear_today_onwards,
            "rain_changed": self._clear_today_onwards,
            "station_names": self._clear_today_onwards,
            "station_start": self._clear_today,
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

        gv.schedule_update = gv.now
        self.schedule_updated.send()

    def _clear_today_onwards(self, name):
        """
        Clear cached items starting from today
        """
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

        gv.schedule_update = gv.now
        self.schedule_updated.send()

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
                self._log(f"GET - RETRIEVE {cache_key}")
                return self._cache[cache_key]["data"]
            else:
                self._log(f"GET - MISSING {cache_key}")
                return None

    def get_cache_key(
        self, date_d: date, dtFormat: str, scope: str, pNames: bool | None
    ) -> str:
        """
        Return the cache key used based on the Web API date, scope, pName
        and dtFormat options.
        """
        pNames_str = "withPNames" if pNames else "noPNames"
        return f"{date_d.strftime('%Y-%m-%d')}_{scope}_{pNames_str}_{dtFormat}"

    def set(self, cache_key: str, data: str) -> None:
        """
        Store the data in the cache with the given cache_key.
        If the cache exceeds the maximum size, remove the item with the lowest hit count
        and oldest last access time.
        """
        self._cache_collector()

        if (
            gv.sd["en"] == 0
            and datetime.strptime(cache_key.split("_")[0], "%Y-%m-%d").date()
            == date.today()
        ):  # Don't cache data if system is disabled
            self._log(f"SET - NOT CACHED {cache_key}")
            return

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
                self._log(f"SET - REMOVE {oldest}")

            self._cache[cache_key] = {
                "data": data,
                "hit": 0,
                "last_access": datetime.now(),
            }
            self._log(f"SET - ADD {cache_key}")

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

        if val == self._verbose:
            return self._verbose

        if val:  # Change verbose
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


def schedule_report(options: dict) -> str:
    """
    Simple Station Schedule Query API to be used with wep.py
    Return past, active and upcoming scheduled stations for a specific date.

    Station schedule periods data sources:
       past:      logfile
       active:    gv.rs[]
       upcoming:  program station scheduler

    Query parameters:
    - clearCache: If present, clear schedule cache before responding.
        For testing purpose only.
    - date: YYYY-MM-DD (default: today)
    - dtFormat: Device time date and time format.
        Values: {epoch, iso}. Default: epoch.
    - pNames: add program names to the schedule.
        Values: {off, on}, Default: on
    - scope: control the data source included in the response
        Values: {active, active-upcoming, all, past, past-active, past-active-upcoming,
        upcoming, planned}.
        Default: past-active-upcoming.
    - verbose: print cache logs messages to terminal. For testing only.
        Values: {off, on}, Default: off

    Query parameters values definitions:
    - dtFormat:
        - epoch: List of integers containing
            [ UTC epoch seconds , ISO UTC offset seconds],
        - iso: ISO 8601 format with timezone offset string
    - scope:
        - active: currently running stations
        - active-upcoming: regroup the active and upcoming stations
        - all: all data sources schedules without filtering duplicate
        - past: use data from station events stored in the logfile
        - past-active: combine ended and active stations events
        - past-active-upcoming: combined the data sources from
            logfile (past / ended), running stations (present / active)
            and planned program station list (upcoming / future) avoiding duplicates
        - planned: use planned program station list only for that day.
        - upcoming: planned program station starting from now.

    Returns a JSON structure with the following sections:
        - schedule: list of schedule
            [ [start, stop, sid, pnum, cycle, adjustment, scope, pUID] ]
            - start: start date and time with specified format (epoch or iso).
            - stop: stop date and time with specified format (epoch or iso)
                is None for a continuous running schedule.
            - sid: station id (0 based)
            - pnum: program number (1 based)
            - cycle: cycle number for interval programs starting at 1, otherwise 0.
                Only valid for planned station schedule.
            - adjustment: ratio of the effective over planned duration in percents
            - scope: schedule origin :
                "E" = Ended (log entries),
                "A" = Active running stations,
                "P" = Planned program schedule.
            - pUID: unique ID for the program name (pName)
        - programNames: list of program names with unique ID
            [pUID, pName]
            - pName: program name string or "Manual Mode" or "Run-once Program"
                or "Node-red Program".            -
        - dstTransition: Daylight Saving Time transition information.
            [epoch, begin, end]
            - epoch: the UTC epoch second when the DST transition occurred in that day.
                Equal 0 if no DST transition
            - begin: UTC offset at the beginning of the transition
            - end: UTC offset at the end of the transition

    Notes:
    - The returned station schedule start and stop epoch may be outside
      the requested date if a program started before midnight or ended after
      midnight.

    Results are cached. Cache data are cleared on data source change.
    """
    # Verbose - enable/disable cache log messages to terminal
    verbose = get_api_option_bool(options, "verbose", None)
    _sched_cache.verbose(verbose)

    # Clear data cache
    if "clearCache" in options:
        _sched_cache.clear()

    # Date parameter
    today = date.today()
    date_d = today
    if "date" in options:
        date_str = options["date"]
        try:
            # %Y = 4-digit year, %m = 2-digit month, %d = 2-digit day
            date_d = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            return json.dumps({"error": "Invalid date format. Use YYYY-MM-DD."})

    # Schedule Scope option
    scope = get_api_option_str(
        options,
        "scope",
        "past-active-upcoming",
        [
            "active",
            "active-upcoming",
            "all",
            "past",
            "past-active",
            "past-active-upcoming",
            "planned",
            "upcoming",
        ],
    )

    # Program names option
    pNames = get_api_option_bool(options, "pNames", True)

    # Date and time format option
    dtFormat = get_api_option_str(options, "dtFormat", "epoch", ["epoch", "iso"])

    cache_key = _sched_cache.get_cache_key(date_d, dtFormat, scope, pNames)

    # Check if the schedule for this date is already cached
    if data := _sched_cache.get(cache_key):
        return data

    # Compose the station schedules for the specified date not in cache
    data = []
    prog_uname_list = uniqueStringTable()
    prog_name_uid = 0
    one_day = timedelta(days=1)
    yesterday = today - one_day
    tomorrow = today + one_day

    # Get **past** station schedules from log file
    if date_d <= today and scope in [
        "all",
        "past",
        "past-active",
        "past-active-upcoming",
    ]:
        records = read_log()
        before_date_d = date_d - one_day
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
                duration = time_str_to_seconds(event["duration"])
                stop_s = start_s + duration

                start_d = datetime.fromtimestamp(start_s, tz=gv.tz_info).date()
                stop_d = datetime.fromtimestamp(stop_s, tz=gv.tz_info).date()
                if (
                    start_d == before_date_d and stop_d != date_d
                ):  # skip previous day completed schedule
                    continue

                sid = event["station"]
                pnum = (
                    int(event.get("program_index", None))
                    if event.get("program_index", None) is not None
                    else -1
                )
                cycle = 0
                try:
                    adjustment = int(event.get("adjustment", -1))
                except (ValueError, TypeError):
                    adjustment = -1
                if pNames:
                    pName = event.get("program", "")
                    if pName == "" and pnum > 0:
                        pName = prog_name(pnum)
                    prog_name_uid = prog_uname_list.add(pName)
                else:
                    prog_name_uid = 0
                data.append(
                    [
                        _fmt_dt(start_s, dtFormat),
                        _fmt_dt(stop_s, dtFormat),
                        sid,
                        pnum,
                        cycle,
                        adjustment,
                        "E",
                        prog_name_uid,
                    ]
                )

    # Get **active** station schedule from gv.rs[]
    if (date_d in [today, yesterday, tomorrow]) and scope in [
        "active",
        "active-upcoming",
        "all",
        "past-active",
        "past-active-upcoming",
    ]:
        for sid, rs_entry in enumerate(gv.rs):
            start_s, stop_s, __, pnum = rs_entry
            if (
                start_s <= 0
                or math.isinf(start_s)
                or start_s is None
                or stop_s <= 0
                or pnum == 0
            ):  # Invalid station schedule
                continue
            if pNames:
                prog_name_uid = prog_uname_list.add(prog_name(pnum))
            else:
                prog_name_uid = 0
            data.append(
                [
                    _fmt_dt(start_s, dtFormat),
                    _fmt_dt(stop_s, dtFormat),
                    sid,
                    pnum,
                    0,
                    -1,
                    "A",
                    prog_name_uid,
                ]
            )

    # Get **upcoming / planned** station schedule for the specified date
    if date_d >= today and scope in [
        "active-upcoming",
        "all",
        "past-active-upcoming",
        "planned",
        "upcoming",
    ]:
        planned_sched = prog_station_sched_date(date_d)
        now_s = gv.now
        system_enabled = bool(gv.sd["en"])
        masid = gv.sd["mas"] - 1 if gv.sd["mas"] else None
        masid_is_on = gv.srvals[masid] if masid is not None else 0
        for s in planned_sched:
            start_s, stop_s, sid, pnum, cycle = s
            # Exclude schedule that started in the past, unless asked for it
            if scope != "planned":
                if stop_s <= now_s:
                    continue
                if system_enabled:
                    # keep schedules that would start immediately by adjusting the start time
                    start_s = max(start_s, now_s)
                elif sid == masid and masid_is_on and start_s < now_s:
                    # Master: Adjust start since it is dynamically scheduled
                    # by stations_start() via timing_loop()
                    start_s = now_s
                elif start_s < now_s:
                    continue
            if pNames:
                prog_name_uid = prog_uname_list.add(prog_name(pnum))
            else:
                prog_name_uid = 0
            data.append(
                [
                    _fmt_dt(start_s, dtFormat),
                    _fmt_dt(stop_s, dtFormat),
                    sid,
                    pnum,
                    cycle,
                    -1,
                    "P",
                    prog_name_uid,
                ]
            )

    # Assemble sections
    data_store = {}
    data_store["schedule"] = data
    if pNames:
        data_store["programNames"] = prog_uname_list.export()
    data_store["dstTransition"] = dst_transition(date_d)

    # Cache this date schedule
    cache_key = _sched_cache.get_cache_key(date_d, dtFormat, scope, pNames)
    json_data = json.dumps(data_store)
    _sched_cache.set(cache_key, json_data)

    return json_data
