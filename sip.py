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
from gpio_pins import set_output
from helpers import (
    check_rain,
    convert_temp,
    days_since_epoch,
    jsave,
    report_new_day,
    report_program_stop,
    report_rain_delay_change,
    report_running_program_change,
    restart,
    run_schedule_completed,
    stop_onrain,
    temp_string,
)
from i18n import _
from ReverseProxied import ReverseProxied
from scheduler import (
    prog_station_sched_run,
)
from urls import urls  # Provides access to URLs for UI pages

sys.path.append("./plugins")
gv.restarted = 1
start_min_hold = 0

def timing_loop():
    """ ***** Main timing algorithm. Runs in a separate thread.***** """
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
            if gv.sd["mas"]: #  If master is defined
                masid = gv.sd["mas"] -1 # master station index
            else:
                masid = None

            for b in range(gv.sd["nbrd"]):  # Check each station once a second
                for s in range(8):
                    sid = b * 8 + s  # station index
                    if gv.srvals[sid]:  # if this station is on
                        if gv.now >= gv.rs[sid][1]:  # if time is up
                            gv.srvals[sid] = 0  # set station off
                            set_output()
                            gv.sbits[b] &= ~(1 << s)
                            if sid != masid:  # if not master, fill out log
                                run_schedule_completed(sid, gv.rs[sid][0], gv.now, gv.rs[sid][3])
                            else:
                                gv.rs[sid] = [0, 0, 0, 0]
                    else:  # if this station is not yet on
                        if (gv.now >= gv.rs[sid][0]
                            and gv.now < gv.rs[sid][1]
                            and not gv.halted[sid]
                           ):
                            if sid != masid: # if not master
                                if (masid is not None # master is defined
                                    and gv.sd["mo"][b] & (1 << s) # station activates master
                                    and gv.sd["mton"] < 0 # master has a negative delay
                                    and not gv.srvals[masid] # master is not on
                                    ):
                                    # advance remaining stations start and stop times by master negative delay
                                    # TODO Fix needed, next loop affect non master related stations and will miss yet to be scheduled master stations delays
                                    for stn in range(sid, len(gv.rs)):
                                        if gv.rs[stn][1]:  # If station is scheduled
                                            gv.rs[stn][0] += abs(gv.sd["mton"])
                                            gv.rs[stn][1] += abs(gv.sd["mton"])                                      
                                    brd = masid // 8
                                    gv.sbits[brd] |= 1 << (masid - (brd * 8))  # start master
                                    gv.srvals[masid] = 1
                                    set_output()                                
                                else: # no master condition applies
                                    gv.sbits[b] |= 1 << s  # set display to on
                                    gv.srvals[sid] = 1  # station is turned on
                                    set_output()
                                    duration = gv.rs[sid][1] - gv.rs[sid][0]
                                    pnum = gv.rs[sid][3]
                                    gv.ps[sid] = [ pnum, duration ]
                                if (masid is not None # Master is defined
                                    and gv.sd["mo"][b] & (1 << s) # this station activates master.
                                    ):  # Master settings
                                    # this is where master is scheduled
                                    if gv.sd["mton"] > 0:
                                        gv.rs[masid][0] = gv.rs[sid][0] + gv.sd["mton"]
                                    gv.rs[masid][1] = gv.rs[sid][1] + gv.sd["mtoff"]
                                    gv.rs[masid][3] = gv.rs[sid][3]
                            elif sid == masid: # if this is master
                                gv.sbits[b] |= 1 << s
                                gv.srvals[sid] = 1  # this is where master is turned on
                                set_output()

            # Get unique list of running pnum
            pon_list = sorted({gv.rs[sid][3] for sid in range(gv.sd["nst"]) if gv.rs[sid][1] > 0})
            program_running = bool(len(pon_list))

            # Report newly stopped programs in this loop or elsewhere
            p_stopped = [x for x in gv.pon_list if x not in pon_list]
            for pnum in p_stopped:
                report_program_stop(pnum)

            gv.pon_list = pon_list # Update list of running programs

            if (gv.pon not in pon_list): # Update single pon variable
                gv.pon = pon_list[0] if program_running else None
                report_running_program_change()

            if program_running:
                if (gv.sd["urs"] 
                    and gv.sd["rs"]  #  Stop stations if use rain sensor and rain detected.
                ):
                    stop_onrain()  # Clear schedule for stations that do not ignore rain.
                for sid in range(len(gv.rs)):  # loop through program schedule (gv.ps)
                    if gv.srvals[sid] and gv.ps[sid][1] > 0: # If station is on and time left
                        gv.ps[sid][1] -= 1 # decrement time remaining display

            if not program_running: #TODO refactor into stop_stations()
                gv.srvals = [0] * (gv.sd["nst"])
                set_output()
                gv.rovals = [0] * gv.sd["nst"]
                gv.sbits = [0] * (gv.sd["nbrd"] + 1)
                for i in range(gv.sd["nst"]):
                    gv.ps.append([0, 0])
                gv.halted = [0] * gv.sd["nst"]  # clear gv.halted
                gv.sd["bsy"] = 0

            if (gv.sd["mas"] #  master is defined
                and (gv.sd["mm"] or not gv.sd["seq"]) #  manual or concurrent mode.
            ):
                for b in range(gv.sd["nbrd"]):  # set stop time for master
                    for s in range(8):
                        sid = b * 8 + s
                        if (
                            gv.sd["mas"] != sid + 1  # if not master
                            and gv.srvals[sid]  #  station is on
                            and gv.rs[sid][1]
                            >= gv.now  #  station has a stop time >= now
                            and gv.sd["mo"][b] & (1 << s)  #  station activates master
                        ):
                            gv.rs[gv.sd["mas"] - 1][1] = (
                                gv.rs[sid][1] + gv.sd["mtoff"]
                            )  # set to future...
                            break  # first found will do
        else:  # Not busy
            if gv.pon != None:
                gv.pon = None
                report_running_program_change()

            if len(gv.pon_list):
                for pnum in gv.pon_list:
                    report_program_stop(pnum)   
                gv.pon_list = [] 

        if gv.sd["urs"]:
            check_rain()  # in helpers.py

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
    #### Code to import all webpages and plugin webpages ####

    import plugins

    print(_("plugins loaded:"))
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

