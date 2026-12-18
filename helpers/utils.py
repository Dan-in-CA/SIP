# SIP Utility helper functions

# standard library imports
import errno
import json
import math
import os
from functools import reduce

# sip module imports
import gv
from i18n import _

# local submodule imports

##############################
# Public Functions
#


def mkdir_p(path):
    try:
        os.makedirs(path)
    except OSError as exc:  # Python >2.5
        if exc.errno == errno.EEXIST and os.path.isdir(path):
            pass
        else:
            raise


def prog_name(pnum: int, default_to_num: bool = True) -> str:
    """
    Return the program name

    Args:
        pnum: program number
        default: when True, return pnum as string if no program name is set, else returns ""
            (default: True)
    """
    if pnum == 98:
        return _("Run-once")

    elif pnum == 99:
        return _("Manual")

    elif pnum == 100:
        return "Node-red"

    elif 0 < pnum <= len(gv.pd):
        name = gv.pd[pnum - 1]["name"].strip()
        if name:
            return name

    if default_to_num:
        return str(pnum)

    return ""


def timestr(t):
    """
    DEPRECATED: replaced by seconds_to_time_str()
    Convert duration in seconds to string in the form h:mm:ss.
    """
    m, s = divmod(t, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h:d}:{m:02d}:{s:02d}"
    else:
        return f"{m:02d}:{s:02d}"


def seconds_to_time_str(seconds: int) -> str:
    """
    Convert duration in seconds to string in the form h:mm:ss or mm:ss.
    """
    if seconds < 3600:
        m, s = divmod(seconds, 60)
        return f"{m:02d}:{s:02d}"
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def time_str_to_seconds(time_str: str) -> int:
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


def total_adjustment():
    """
    Sums irrigation time (water level) adjustments from multiple plugins.
    """
    duration_adjustments = [gv.sd[entry] for entry in gv.sd if entry.startswith("wl_")]
    result = float(gv.sd["wl"])
    for entry in duration_adjustments:
        result *= entry / 100.0
    return f"{result:.0f}"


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


def convert_temp(temp, from_unit="C", to_unit="F"):
    """
    Convert Temperature
    supported units :
    Celsius, Fahrenheit, Kelvin
    """
    try:
        temp = float(temp)
    except (ValueError, TypeError):
        return float("nan")

    from_unit = from_unit.upper()  # handle lower case input
    to_unit = to_unit.upper()

    if from_unit == to_unit:
        return round(temp, 2)
    if from_unit == "C":
        if to_unit == "F":
            temp = (1.8 * temp) + 32
        elif to_unit == "K":
            temp += 273.15
    elif from_unit == "F":
        c_temp = (temp - 32) * 5 / 9
        return convert_temp(c_temp, "C", to_unit)
    elif from_unit == "K":
        c_temp = temp - 273.15
        return convert_temp(c_temp, "C", to_unit)

    return round(temp, 2)


def temp_string(temp, unit):
    if math.isnan(temp):
        return "--"
    return str(temp) + "° " + unit


def jsave(data, fname):
    """
    Save data to a json file.
    """
    with open("./data/" + fname + ".json", "w") as f:
        json.dump(data, f, indent=4, sort_keys=True)
