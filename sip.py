#!/usr/bin/env python

# standard library imports
import ast
import json
import os
import sys
import time
from calendar import timegm
from datetime import date, datetime
from datetime import time as d_time
from threading import Thread

# Set here before loading local modules
sip_path = os.path.dirname(os.path.abspath(__file__))
os.chdir(sip_path)

# local module imports
import gv
import i18n
import web  # the Web.py module. See webpy.org (Enables the Python SIP web interface)
from core import (
    prog_station_sched_run,
    programs_running,
)
from gpio_pins import platform_init, set_output
from helpers import (
    check_rain,
    convert_temp,
    days_since_epoch,
    jsave,
    report_new_day,
    report_rain_delay_change,
    restart,
    stations_start,
    stations_stop,
    stations_stop_on_rain,
    temp_string,
)
from i18n import _
from ReverseProxied import ReverseProxied
from urls import urls  # Provides access to URLs for UI pages

sys.path.append("./plugins")
gv.restarted = 1
start_min_hold = 0

def timing_loop():
    """ **Main timing algorithm. Runs in a separate thread.** """
    print(_("Starting timing loop") + "\n")

    while True:  # infinite loop
        cur_ord = (date.today().toordinal())  # day of year
        if cur_ord > gv.day_ord:
            gv.day_ord = cur_ord    
            gv.dse = days_since_epoch()
            today = datetime.now().date()
            midnight = datetime.combine(today, d_time.min)
            gv.lm = int(midnight.timestamp())
            report_new_day()     
            
        gv.now = round(time.time()) # Current time as seconds since the epoch, in UTC. Updated once per second.
        gv.nowt = time.localtime(gv.now)  # Current time as time struct.
        gv.tz_offset = round(gv.now - timegm(gv.nowt)) # Update timezone offset

        prog_station_sched_run()  # check programs schedule for any station ready to run

        if gv.sd["bsy"]:
            nst = gv.sd["nst"]
            stop_list = []
            start_list = []
            pon_set = set()

            for sid in range(nst):  # Check each station once a second
                start_s, stop_s, __, pnum = gv.rs[sid]
                pon_set.add(pnum)
                if gv.srvals[sid]:  # if this station is on
                    if gv.now >= stop_s:  # if time is up
                        stop_list.append(sid)
                    if gv.ps[sid][1] > 0: # If station is on and time left
                        gv.ps[sid][1] -= 1 # decrement time remaining display
                else:  # if this station is not yet on
                    if (gv.now >= start_s
                        and gv.now < stop_s
                        and not gv.halted[sid]
                        ):
                        start_list.append(sid)


            stations_stop(stop_list)
            stations_start(start_list)

            program_is_running = programs_running(pon_set)

            if not program_is_running:
                stations_stop() # Safety stop for any remaining running stations
                gv.rovals = [0] * nst  # clear run once values
                gv.halted = [0] * nst  # clear gv.halted
                gv.sd["bsy"] = 0 # Set this loop to standby state

            if (gv.sd["urs"] 
                and gv.sd["rs"]  #  Stop stations if use rain sensor and rain detected.
            ):
                stations_stop_on_rain()  # Clear schedule for stations that do not ignore rain.
            # End of bsy loop

        if gv.sd["urs"]:
            check_rain()

        if gv.sd["rd"] and gv.now >= gv.sd["rdst"]:  # Check if rain delay time is up
            gv.sd["rd"] = 0
            gv.sd["rdst"] = 0  # Rain delay stop time
            jsave(gv.sd, "sd")
            report_rain_delay_change()

        time.sleep(1)
        #### End of timing loop ####


class SIPApp(web.application):
    """Allow program to select HTTP port."""

    def run(
        self, port=gv.sd["htp"], ip=gv.sd["htip"], *middleware
    ):  # get port number from options settings
        func = self.wsgifunc(*middleware)
        func = ReverseProxied(func)
        return web.httpserver.runsimple(func, (ip, port))


app = SIPApp(urls, globals())
web.config.debug = False  # Improves page load speed
store = None
if os.path.isdir("/run/OSPi/sessions"):
    store = web.session.DiskStore("/run/OSPi/sessions")
else:
    store = web.session.DiskStore("sessions")

web.config._session = web.session.Session(
    app, store, initializer={"user": "anonymous"}
)
template_globals = {
    "gv": gv,
    "str": str,
    "eval": eval,
    "convert_temp": convert_temp,
    "temp_string" : temp_string,
    "session": web.config._session,
    "json": json,
    "ast": ast,
    "_": _,
    "i18n": i18n,
    "app_path": lambda p: web.ctx.homepath + p,
    "web": web,
    "round": round,
    "time": time,
    # "timegm": timegm,
}

template_render = web.template.render(
    "templates", globals=template_globals, base="base"
)

if __name__ == "__main__":

    #########################################################
    #### Detect and initialize platform                  ####
    platform_init()

    #########################################################
    #### Code to import all webpages and plugin webpages ####

    import plugins

    try:
        print(_("plugins loaded:"))
    except Exception:
        pass

    for name in plugins.__all__:
        print(" - " + name)
    
    gv.plugin_menu.sort(key=lambda entry: entry[0])

    #  Keep plugin manager at top of menu
    try:
        for i, item in enumerate(gv.plugin_menu):
            if "/plugins" in item:
                gv.plugin_menu.pop(i)
    except Exception as e:
        print("Creating plugins menu", e)

    tl = Thread(target=timing_loop)
    tl.daemon = True
    tl.start()

    if gv.use_gpio_pins:
        set_output()

    app.notfound = lambda: web.seeother("/")

    ###########################
    #### For HTTPS (SSL):  ####

    if gv.sd["htp"] == 443:
        try:
            from cheroot.server import HTTPServer
            from cheroot.ssl.builtin import BuiltinSSLAdapter
            HTTPServer.ssl_adapter = BuiltinSSLAdapter(
                certificate='/usr/lib/ssl/certs/SIP.crt',
                private_key='/usr/lib/ssl/private/SIP.key'
            )
        except OSError as e:
            gv.sd["htp"] = 80
            jsave(gv.sd, "sd")
            print("SSL error", e)
            restart()

    app.run()

