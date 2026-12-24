// Global vars

/** Timezone adjusted browser date and time */
var displayScheduleDate = new Date(Date.now() + tzDiff);

// Local constants

/** Web schedule API schedule field index definition */
const scheduleField = Object.freeze({
    START: 0,
    STOP: 1,
    SID: 2,
	PNUM: 3,
	CYCLE: 4,  
	ADJUSTMENT: 5,
	SCOPE: 6,
	PNAME_UID: 7
});

/** Web schedule API schedule start and stop epoch field index definition */
const scheduleEpochField = Object.freeze({
    EPOCH: 0,
    UTC_OFFSET: 1
});

/** Web schedule API scope definition */
const scheduleScopeField = Object.freeze({
    "E": "past",
    "A": "active",
	"S": "scheduled",
	"P": "planned"
});


/** Web schedule API progNamesUID field index definition */
const progNamesUIDField = Object.freeze({
    UID: 0,
    PNAME: 1
});

/** Web schedule API dstTransition field index definition */
const dstTransitionField = Object.freeze({
    EPOCH: 0,
    BEGIN_UTC_OFFSET: 1,
	END_UTC_OFFSET: 2
});

/** Display schedule time marker update interval */
const DISPLAY_SCHEDULE_TIME_UPDATE_INTERVAL = 60000;

/** Periodic refresh interval for schedule data  */
const UPDATE_SCHEDULE_PERIODIC_INTERVAL = 120000;


// Local variables

var previousSystemStatus = null;
var previousScheduleLastUpdate = null;
var scheduleTimerId = null;

/** Schedule data cache used between display now marker refresh */
var scheduleData = [];


// Helper functions


/** Return ISO-8601 formatted date string */
function toXSDate(d) {
	var r = d.getFullYear() + "-" +
			(d.getMonth() < 9 ? "0" : "") + (d.getMonth()+1) + "-" +
			(d.getDate() < 10 ? "0" : "") + d.getDate();
	return r;
}


/** Compose default program name for display */
function programName(p) {
	if(typeof p === 'string' || p instanceof String) { // it's a string
		if (p == "Manual" || p == "Run-once" || p == "Node-red") {
			return p + " Program";
		}	
		else if(!isNaN(p)) { // If p contains a number
			return "Program " + p
		}
		else {
			return p;
		}
	}
}


/**  From seconds to clock string (HH:MM:SS) */
function toClockHMS(totalSeconds, dropLeadingZeroHours = false) {
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);
    const seconds = Math.floor(totalSeconds % 60);

    const paddedMinutes = String(minutes).padStart(2, '0');
    const paddedSeconds = String(seconds).padStart(2, '0');

    // If dropLeadingZeroHours is true and hours are 0, omit the hours segment entirely
    if (dropLeadingZeroHours && hours === 0) {
        return `${paddedMinutes}:${paddedSeconds}`;
    }

    const paddedHours = String(hours).padStart(2, '0');
    return `${paddedHours}:${paddedMinutes}:${paddedSeconds}`;
}


/** Return Epoch UTC seconds from date string in ISO format (YYYY-MM-DD) */
function dateToEpochMidnightUTC(dateString) {
    const [year, month, day] = dateString.split("-");

    // Calculate midnight UTC in milliseconds (subtracting 1 from month for 0-indexing)
    const milliseconds = Date.UTC(
        parseInt(year, 10),
        parseInt(month, 10) - 1,
        parseInt(day, 10),
        0, 0, 0, 0
    );
    return Math.floor(milliseconds / 1000);
}

// Schedule functions

/** Update sequencer of UI schedule graph  - To be called from updateStatus */
function updateScheduleSequencer() {
	if ( systemStatus == 0 ){ // System off - periodic interval data update
		if (previousSystemStatus != systemStatus ) {
				startScheduleTimer();
				updateSchedule();
		}
	} else { // System on - event based data update
		if (previousSystemStatus != systemStatus ) {
				stopScheduleTimer();
		}
		if ( previousScheduleLastUpdate != scheduleLastUpdate) {
			previousScheduleLastUpdate = scheduleLastUpdate;
			updateSchedule();
		}
	}
	previousSystemStatus = systemStatus;
}


/** Start periodic update of display schedule */
function startScheduleTimer(intervalMs = UPDATE_SCHEDULE_PERIODIC_INTERVAL) {
	if (systemStatus == 1 || scheduleTimerId !== null) {
		return;
	}
	scheduleTimerId = setInterval(() => {
		if (systemStatus == 1 ) {
			stopScheduleTimer();
			return;
		}
		updateSchedule();
	}, intervalMs);
}

/** Stop periodic update of display schedule */
function stopScheduleTimer() {
	if (scheduleTimerId !== null) {
		clearInterval(scheduleTimerId);
		scheduleTimerId = null;
	}
}


function displayScheduleTimer() {
	displaySchedule();
}


/** Show timeline on home page */
function displaySchedule() {
	const schedule = scheduleData;
	var now = new Date(Date.now() + tzDiff);
	var nowMark = now.getHours()*60 + now.getMinutes();
	var isToday = toXSDate(displayScheduleDate) == toXSDate(now);
	var programsUsed = new Object();
	jQuery(".stationSchedule .scheduleTick").each(function() {
		jQuery(this).empty();
		var sid = jQuery(this).parent().attr("data");
		var slice = parseInt(jQuery(this).attr("data"))*60;
		var boxes = jQuery("<div class='scheduleMarkerContainer'></div>");
		for (var s in schedule) {
			if (schedule[s].station == sid) {
				var relativeStart = schedule[s].start/60 - slice;
				var relativeEnd = schedule[s].start/60 + schedule[s].duration/60 - slice;
				if (0 <= relativeStart && relativeStart < 60 ||
					0.05 < relativeEnd && relativeEnd <= 60 ||
					relativeStart < 0 && relativeEnd >= 60) {
					var barStart = Math.max(0,relativeStart)/60;
					var barWidth = Math.max(0.05,Math.min(relativeEnd, 60)/60 - barStart);
					var programClass;
					var idx;						
					if (schedule[s].program_number == 99 || schedule[s].program_number == 98) {
						programClass = "programManual";						
					} else {
						programClass = "program" + (parseInt(schedule[s].program_number))%10;
					}
					programsUsed[schedule[s].program] = programClass;
					var markerClass = (schedule[s].state == "past" ? "history": "schedule");
					boxes.append("<div class='scheduleMarker " + programClass + " " + markerClass + "' style='left:" + barStart*100 + "%;width:" + barWidth*100 + "%' title='" + programName(schedule[s].program) + " | " + schedule[s].label + "'></div>");
				}
			}
		}
		if (isToday && slice <= nowMark && nowMark < slice+60) {
			var stationOn = jQuery(this).parent().children(".stationStatus").hasClass("station_on");
			boxes.append("<div class='nowMarker" + (stationOn?" on":"")+ "' style='width:2px;left:"+ Math.round((nowMark-slice)/60*(this.clientWidth-2)) + "px;'>");
		}
		if (boxes.children().length > 0) {
			jQuery(this).append(boxes);
		}
	});
	jQuery("#legend").empty();
	for (var p in programsUsed) {
		jQuery("#legend").append("<span class='" + programsUsed[p] + "'>" + programName(p) + "</span>");
	}
	
	jQuery("#displayScheduleDate").text(dateString(displayScheduleDate) + (displayScheduleDate.getFullYear() == now.getFullYear() ? "" : ", " + displayScheduleDate.getFullYear()));

	setTimeout(displayScheduleTimer,DISPLAY_SCHEDULE_TIME_UPDATE_INTERVAL);	// Redraw to keep the vertical time marker in sync
}


// Public functions


/**
Collect and process schedule event data for home page irrigation timeline
using web api "api/schedule"
**/
function updateSchedule() { 
	const displayDate = toXSDate(displayScheduleDate);
	var schedule = [];

	jQuery.getJSON("/api/schedule?date=" + displayDate, function(apiSchedule) {
		const scheduleList = apiSchedule["schedule"]
		const progNamesUIDList = apiSchedule["programNames"]
		//const dstTransition = apiSchedule["dstTransition"]

		for (const s of scheduleList) {
			
			// Convert to the format used by displaySchedule()
			const startField = s[scheduleField.START];
			const stopField = s[scheduleField.STOP];

			const startEpoch = startField ? startField[scheduleEpochField.EPOCH] : null;
			const startUTCOffset = startField ? -startField[scheduleEpochField.UTC_OFFSET] : 0;
			const stopEpoch = stopField ? stopField[scheduleEpochField.EPOCH] : null;
			const stopUTCOffset = stopField ? -stopField[scheduleEpochField.UTC_OFFSET] : 0;

			// Skip entries without a valid start time
			if (startEpoch === null) {
				continue;
			}

			const isContinuous = (stopEpoch === null);

			// From epoch to local device time at midnight on display date
			const midnightUTCdDateEpoch = dateToEpochMidnightUTC(displayDate);
			const startDateSec = (startEpoch - (midnightUTCdDateEpoch + startUTCOffset));
			const stopDateSec = isContinuous
				? 24 * 60 * 60
				: (stopEpoch - (midnightUTCdDateEpoch + stopUTCOffset));

			// Display bar - clip to start and end of day
			const startBarDateSec = Math.max(startDateSec, 0);
			const stopBarDateSec = Math.min(stopDateSec, 24 * 60 * 60);
			const durationBarDateSec = Math.max(stopBarDateSec - startBarDateSec, 0);

			// Label - Add recurrent program cycle number
			let label = "";
			const cycle = s[scheduleField.CYCLE];
			if (cycle > 0) {
				label += "cycle " + cycle + ", ";
			}

			// Label - Normalize start for time display
			let startDisplaySec = startDateSec;
			let yesterday = "";
			if (startDateSec < 0) {
				startDisplaySec = startDateSec + 24 * 60 * 60;
				yesterday = " D-1";
			}
			const durationText = isContinuous ? "continuous" : toClockHMS(stopEpoch - startEpoch, true);
			label += "at " + toClockHMS(startDisplaySec) + yesterday + " for " + durationText;

			// Label - Add Adjustment
			const adjustment =  s[scheduleField.ADJUSTMENT];
			if 	(adjustment > 0)  {
				label += ", adjusted " + adjustment + "%";
			}

			// Program names
			const pUID = s[scheduleField.PNAME_UID];
			const progUID = progNamesUIDList ? progNamesUIDList[pUID][progNamesUIDField.UID] : null;
			let pName = null;
			if ( pUID === progUID ) {
				pName = progNamesUIDList ? progNamesUIDList[pUID][progNamesUIDField.PNAME] : null;
			}

			// Station schedule state
			const scope = s[scheduleField.SCOPE];
			const state = scheduleScopeField[scope];

			schedule.push({ // data for creating home page program display
				state: state,
				program : pName, // program name
				program_number : s[scheduleField.PNUM], //program number
				station : s[scheduleField.SID], // station index
				start : startBarDateSec, // start time, seconds since midnight
				duration : durationBarDateSec, // duration in seconds
				label : label // additional info as string
			});
		}
		scheduleData = schedule;
		displaySchedule();
	})
}

//jQuery(document).ready(updateSchedule);
