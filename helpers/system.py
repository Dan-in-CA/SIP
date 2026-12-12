# SIP System helper functions


# standard library imports
import subprocess
import time
from datetime import timedelta
from threading import Thread

# sip module imports
import gv
from i18n import _

# local submodule imports
from .signals import report_rain_changed, report_rebooted, report_restart
from .stations import stations_stop

try:
    from gpio_pins import GPIO, pin_rain_sense

    if gv.use_pigpio:
        import pigpio

        pi = pigpio.pi()
except ImportError:
    print("error importing GPIO pins into helpers")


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
        stations_stop()  # Stop all stations
        time.sleep(2)  # Required for log queue timeout expiration and writing to file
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
        stations_stop()
        time.sleep(2)  # Required for log queue timeout expiration and writing to file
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
