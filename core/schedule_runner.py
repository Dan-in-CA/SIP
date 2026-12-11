# SIP core running schedule functions
#
# TODO move sip.py timing_loop() here ???

# standard library imports
# sip module imports
import gv
from helpers import (
    report_program_completed,
    report_running_program_change,
)

# local submodule imports

##############################
# Public Functions
#

def programs_running(pon_set: set) -> bool:
    """
    Update list of running programs and report state changes.

    Args:
        pon_set: unique program numbers list present in gv.rs[]

    Updates `gv.pon` and `gv.pon_dict`.
    Report program completed. Started program are detected when a station is scheduled.
    """
    pon_set.discard(0)  # Remove invalid pnum

    hold_over = max(gv.sd["sdt"], 0)
    program_changed = False

    # Add new programs
    for pnum in pon_set:
        if pnum not in gv.pon_dict:
            program_changed = True
        gv.pon_dict[pnum] = hold_over

    # Decrement hold-over for programs no longer in pon_set
    for pnum in list(gv.pon_dict):
        if pnum not in pon_set:
            if gv.pon_dict[pnum] <= 0:
                del gv.pon_dict[pnum]
                report_program_completed(pnum)
                program_changed = True
            else:
                gv.pon_dict[pnum] -= 1

    if program_changed:
        report_running_program_change()

    if gv.pon is None or gv.pon not in gv.pon_dict:  # keep oldest running program
        gv.pon = next(iter(gv.pon_dict), None)

    return bool(gv.pon_dict)
