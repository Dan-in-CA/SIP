# SIP System helper functions

# standard library imports
import subprocess
import time
from datetime import timedelta
from threading import Thread

# sip module imports
import gv
from gpio_pins import get_pin_rain_sense, gpio_cleanup
from i18n import _

# local submodule imports
from .signals import report_rain_changed, report_rebooted, report_restart
from .stations import stations_stop

##############################
#### Function Definitions ####


def reboot(wait=1, block=False):
    """
    Stop all stations and reboots the Raspberry Pi from a new thread.
    Set to True at start of thread (recursive).
    """
    if block:
        stations_stop()
        time.sleep(2)  # Required for log queue timeout expiration and writing to file
        report_rebooted()
        gpio_cleanup()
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
        stations_stop()  # Stop all stations
        time.sleep(2)  # Required for log queue timeout expiration and writing to file
        gpio_cleanup()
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
        stations_stop()
        time.sleep(2)  # Required for log queue timeout expiration and writing to file
        report_restart()
        gpio_cleanup()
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
        from RPi import GPIO  # pyright: ignore[reportMissingModuleSource]

        return GPIO.RPI_REVISION
    except ImportError:
        return 0


def check_rain():
    """
    Checks status of an installed rain sensor.
    Handles normally open and normally closed rain sensors
    Sets gv.sd["rs"] to 1 if rain is detected otherwise 0.
    """
    rain_sensor = gv.sd["rs"]
    try:
        if gv.sd["rst"] == 1:  # Rain sensor type normally open (default)
            if gv.use_pigpio:
                if not get_pin_rain_sense():  # Rain detected
                    rain_sensor = 1
                else:
                    rain_sensor = 0
            else:
                if (
                    get_pin_rain_sense() == rain_sensor
                ):  #  Rain sensor changed, reading and gv.sd["rs"] are inverse.
                    rain_sensor = 1 - rain_sensor  #  toggle
        elif gv.sd["rst"] == 0:  # Rain sensor type normally closed
            if gv.use_pigpio:
                if get_pin_rain_sense():  # Rain detected
                    rain_sensor = 1
                else:
                    rain_sensor = 0
            else:
                if get_pin_rain_sense() != rain_sensor:  # Rain sensor changed
                    rain_sensor = 1 - rain_sensor  #  toggle
    except NameError:
        pass

    except RuntimeError:
        pass

    if gv.sd["rs"] != rain_sensor:  # Update if rain sensor changed
        gv.sd["rs"] = rain_sensor
        report_rain_changed()


_CPU_TEMP_PATHS = {
    "bo": "/sys/class/hwmon/hwmon0/device/temp1_input",
    "pi": "/sys/class/thermal/thermal_zone0/temp",
}


def get_cpu_temp(unit: str = "C") -> str:
    """
    Reads and returns the CPU temperature formatted to one decimal place.
    Returns Fahrenheit when unit is "F" (case-insensitive), otherwise Celsius.
    Returns an empty string if unavailable.
    """
    path = _CPU_TEMP_PATHS.get(gv.platform)
    if not path:
        return ""

    try:
        with open(path, encoding="ascii") as f:
            temp_c = int(f.read().strip()) / 1000.0
    except (OSError, ValueError):
        return ""

    if unit.upper() == "F":
        temp = temp_c * 9.0 / 5.0 + 32.0
    else:
        temp = temp_c

    return f"{temp:.1f}"
