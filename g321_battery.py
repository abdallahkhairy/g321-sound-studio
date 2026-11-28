"""
Battery support for G321 Sound Studio.

How the level is read
---------------------
1. LIGHTSPEED receiver (USB ID 046D:0B39). The receiver has a vendor HID
   collection (usage page FF00, usage 0212). The app sends it one fixed
   feature report, "24 2B 00" followed by zeros, and the receiver answers with
   an input report "27 2B 00 0B ..." that holds the headset's address, a
   version and, at byte 14, the battery percentage.
   This request comes from the open-source G321 Studio project
   (gleyssonsc/g321-studio, MIT) and a contribution to BatteryHub
   (ferloom/Wireless-Device-Battery-Monitor, pull request 107), whose authors
   ran it on their own headsets. Nobody has published what else the command
   does, so "it only reads" is a well-founded assumption, not a documented
   fact. This file never sends anything else, and never to another device.
2. Bluetooth. If the headset is connected to the PC over Bluetooth, Windows
   itself knows the battery level and we ask Windows for it.

The headset does not report whether it is charging. Charging is therefore
inferred from the level rising steadily, and all times are estimates.
"""
import os
import subprocess
import sys
import threading
import time

IS_WIN = sys.platform == "win32"

LOGITECH_VID = 0x046D
G321_RECEIVER_PID = 0x0B39
USAGE_PAGE, USAGE = 0xFF00, 0x0212
FEATURE_REPORT_LENGTH = 67                 # bytes, including the report number
REQUEST = (0x24, 0x2B, 0x00)               # the one and only thing this app ever sends
REPLY_ID, REPLY_COMMAND, REPLY_PAYLOAD = 0x27, 0x2B, 0x0B
REPLY_PERCENT_INDEX = 14
REPLY_TIMEOUT = 0.8                        # seconds; no reply means the headset is off

_HID_LOCK = threading.Lock()

BLUETOOTH_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$key = '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2'
Get-PnpDevice -PresentOnly | Where-Object { $_.FriendlyName -like '*G321*' } | ForEach-Object {
  $p = Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName $key
  if ($p -and $p.Type -ne 'Empty' -and $null -ne $p.Data) {
    Write-Output ('BATTERY|{0}|{1}' -f $p.Data, $_.FriendlyName)
  }
}
"""


def _hex(data, hide=()):
    return " ".join("XX" if i in hide else "%02X" % b for i, b in enumerate(data))


def _load_hid():
    """Return (module, problem). The module is the 'hidapi' package, imported as hid."""
    try:
        import hid
    except Exception as exc:
        return None, "hidapi is not installed (%s)" % exc.__class__.__name__
    if not hasattr(hid, "enumerate") or not hasattr(hid, "device"):
        return None, "a different, incompatible 'hid' package is installed"
    return hid, None


def parse_reply(data):
    """Return the battery percentage from a receiver reply, or None if it is not exactly that reply."""
    if len(data) <= REPLY_PERCENT_INDEX:
        return None
    if data[0] != REPLY_ID or data[1] != REPLY_COMMAND or data[2] != 0x00 or data[3] != REPLY_PAYLOAD:
        return None
    percent = data[REPLY_PERCENT_INDEX]
    return percent if 0 <= percent <= 100 else None


class BatteryReader:
    """Reads the level once. Returns a dict: status, percent, source, detail."""

    def __init__(self):
        self.last_raw = None                   # last reply seen from the receiver (for diagnostics)
        self._path = None                      # the receiver found last time, so we need not search again
        self._known_off = False                # did the previous reading already find the headset off?
        self._bluetooth_checked = 0.0
        self._bluetooth_value = None

    # -- LIGHTSPEED receiver ----------------------------------------------
    @staticmethod
    def find_receivers(hid):
        """The G321 receiver's HID collection that takes the battery request. Nothing else qualifies."""
        return [d for d in hid.enumerate(LOGITECH_VID, G321_RECEIVER_PID)
                if d.get("vendor_id") == LOGITECH_VID and d.get("product_id") == G321_RECEIVER_PID
                and d.get("usage_page") == USAGE_PAGE and d.get("usage") == USAGE]

    def _ask(self, hid, path):
        device = hid.device()
        try:
            device.open_path(path)
        except Exception as exc:
            return {"status": "error", "detail": "Could not open the receiver (%s)." % exc}
        try:
            device.set_nonblocking(1)          # throw away anything left over from earlier
            for _ in range(16):
                if not device.read(64):
                    break
            device.set_nonblocking(0)
            request = list(REQUEST) + [0] * (FEATURE_REPORT_LENGTH - len(REQUEST))
            if device.send_feature_report(request) < 0:
                return {"status": "error", "refused": True,
                        "detail": "The receiver refused the request (%s)." % (device.error() or "no details")}
            deadline = time.monotonic() + REPLY_TIMEOUT
            while True:
                left = int((deadline - time.monotonic()) * 1000)
                if left <= 0:
                    break
                data = device.read(64, left)
                if not data:
                    break
                self.last_raw = list(data)
                percent = parse_reply(data)
                if percent is not None:
                    return {"status": "ok", "percent": percent, "source": "LIGHTSPEED receiver"}
            return {"status": "off", "detail": "The receiver is plugged in but the headset did not answer."}
        except Exception as exc:
            return {"status": "error", "refused": True, "detail": "Reading the receiver failed (%s)." % exc}
        finally:
            try:
                device.close()
            except Exception:
                pass

    def _ask_twice(self, hid, path):
        """One missed answer is retried before showing "off" - unless the headset was already off.

        So while it stays off the receiver gets just one request per reading.
        """
        result = self._ask(hid, path)
        if result["status"] == "off" and not self._known_off:
            time.sleep(0.3)
            result = self._ask(hid, path)
        self._known_off = result["status"] == "off"
        return result

    def read_lightspeed(self):
        hid, problem = _load_hid()
        if hid is None:
            return {"status": "no_lib", "detail": problem}
        with _HID_LOCK:
            earlier, refused_path = None, None
            if self._path is not None:
                earlier = self._ask_twice(hid, self._path)
                if earlier["status"] in ("ok", "off"):
                    return earlier
                if earlier.get("refused"):     # it opened but would not answer properly: do not ask it again now
                    refused_path = self._path
                self._path = None              # unplugged or moved to another USB port: search again
            try:
                receivers = self.find_receivers(hid)
            except Exception as exc:
                return {"status": "error", "detail": "Could not list USB devices (%s)." % exc}
            if not receivers:
                return {"status": "no_receiver", "detail": "No G321 LIGHTSPEED receiver is plugged in."}
            result = earlier
            for info in receivers:
                if info["path"] == refused_path:
                    continue
                result = self._ask_twice(hid, info["path"])
                if result["status"] in ("ok", "off"):
                    self._path = info["path"]
                    break
            return result

    # -- Bluetooth (Windows knows the level) -------------------------------
    @staticmethod
    def _run_powershell(script, timeout=25):
        if not IS_WIN:
            return None
        try:
            exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32",
                               "WindowsPowerShell", "v1.0", "powershell.exe")
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            done = subprocess.run(
                [exe, "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, errors="replace", timeout=timeout, startupinfo=startup,
                creationflags=0x08000000)       # CREATE_NO_WINDOW
            return done.stdout or ""
        except Exception:
            return None

    def read_bluetooth(self):
        output = self._run_powershell(BLUETOOTH_SCRIPT)
        if not output:
            return None
        for line in output.splitlines():
            parts = line.strip().split("|")
            if len(parts) >= 2 and parts[0] == "BATTERY":
                try:
                    value = int(float(parts[1]))
                except ValueError:
                    continue
                if 0 <= value <= 100:
                    return value
        return None

    # -- combined ----------------------------------------------------------
    def read(self, force=False):
        """One full reading. force=True (the Refresh button) asks Windows about Bluetooth right away."""
        result = self.read_lightspeed()
        if result.get("status") == "ok":
            return result
        # Asking Windows about Bluetooth starts a helper program, so it is only done now and then.
        now = time.monotonic()
        if self._bluetooth_value is not None:
            wait = 120
        else:
            wait = 600 if result.get("status") == "off" else 300
        fresh = force or self._bluetooth_checked == 0.0 or now - self._bluetooth_checked >= wait
        if fresh:
            self._bluetooth_checked = now
            self._bluetooth_value = self.read_bluetooth()
        if self._bluetooth_value is not None:
            # "repeat" marks the remembered value: it is shown, but it is not a new measurement,
            # so it must not count as a second reading when deciding whether the level is rising.
            return {"status": "ok", "percent": self._bluetooth_value, "source": "Bluetooth",
                    "repeat": not fresh}
        return result

    # -- diagnostics -------------------------------------------------------
    def diagnostics(self):
        lines = ["G321 Sound Studio - battery diagnostics",
                 time.strftime("%Y-%m-%d %H:%M:%S"),
                 "Python %s on %s" % (sys.version.split()[0], sys.platform), ""]
        hid, problem = _load_hid()
        if hid is None:
            lines.append("HID library: NOT AVAILABLE - %s" % problem)
            lines.append("Fix: run Install.bat again.")
        else:
            lines.append("HID library: ok (%s)" % getattr(hid, "__version__", "unknown version"))
            try:
                with _HID_LOCK:                # Logitech devices only; nothing is sent to them here
                    devices = list(hid.enumerate(LOGITECH_VID, 0))
            except Exception as exc:
                devices = []
                lines.append("Listing devices failed: %s" % exc)
            lines.append("Logitech HID collections found: %d" % len(devices))
            for d in devices:
                lines.append("  %04X:%04X  interface %s  usage %04X:%04X  %s" % (
                    d.get("vendor_id") or 0, d.get("product_id") or 0, d.get("interface_number"),
                    d.get("usage_page") or 0, d.get("usage") or 0, d.get("product_string") or ""))
            lines.append("")
            self.last_raw = None
            result = self.read_lightspeed()
            lines.append("LIGHTSPEED result: %s" % result)
            raw = self.last_raw
            if raw is None:
                lines.append("Last reply: none")
            elif parse_reply(raw) is not None:  # bytes 4-9 are the headset's address; keep them private
                lines.append("Last reply: %s" % _hex(raw, hide=range(4, 10)))
            else:                               # unknown layout: show only the header, it may hold an address
                lines.append("Last reply: not the expected battery reply (%d bytes, starts %s)"
                             % (len(raw), _hex(raw[:4])))
        lines.append("")
        if IS_WIN:
            output = self._run_powershell(BLUETOOTH_SCRIPT)
            lines.append("Bluetooth query: %s" % ("failed to run" if output is None
                                                  else (output.strip() or "no G321 Bluetooth battery value")))
        else:
            lines.append("Bluetooth query: only available on Windows")
        return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# Turning readings into "charging / time left"
# --------------------------------------------------------------------------
class BatteryTracker:
    """Keeps recent readings and decides whether the headset is charging.

    The G321 never says so itself. Two signs are used:
    1. The cable going in. On a real G321 the reported level jumps by about 30 points within a
       minute when the charging cable is connected (19 % -> 52 %), then climbs about 0.75 points a
       minute. Real charging adds about 3 points in three minutes, never 12, so a jump of 12 or more
       within three minutes means "cable in", and an equally sudden drop means "cable out".
       (Receiver readings only: a Bluetooth value comes from Windows and can be an old one.)
    2. A steady climb, for when the app was started with the cable already in (or a headset that
       does not jump): the two newest readings are BOTH at least two points above everything seen
       a few minutes earlier, reached in at least three separate steps (or in one big step, which is
       how coarse Bluetooth gauges report). That takes about four minutes.
    A gauge also wobbles by a point or two (for example when sound starts and loads the battery),
    so small dips never end "Charging" on their own.
    """
    FULL_CHARGE_MINUTES = 120.0    # Logitech: two hours from empty to full
    RATED_HOURS = 20.0             # Logitech's rated battery life
    COMPARE = ((3 * 60, 10 * 60),  # quick check: against readings 3 to 10 minutes old
               (8 * 60, 20 * 60))  # slow check (end of a charge): against readings 8 to 20 minutes old
    MIN_STEPS = 3                  # separate rises needed before "Charging" shows
    BIG_STEP = 5                   # ...or one rise of at least this many points (coarse gauges)
    JUMP = 12                      # the level moving this much within JUMP_WINDOW: cable in, or cable out
    JUMP_WINDOW = 3 * 60           # (a jump can be spread over two or three readings)
    PLUG_FALL = 5                  # after a cable-in jump, the level must fall this far before "Charging" ends
    GAP_RESET = 5 * 60             # readings further apart than this start a fresh history
    KEEP = 45 * 60

    def __init__(self):
        self.reset()

    def reset(self):
        self.samples = []          # (time, percent), newest last
        self.percent = None
        self.source = None
        self.charging = False
        self.full = False
        self._run_start = None     # (time, percent) where the current charge began
        self._run_high = None      # highest level seen during this charge
        self._last_high = None     # when that high was reached
        self._step = 1             # size of the last step up (Bluetooth reports in coarse steps)
        self._since = None         # only readings after this moment count as "earlier" evidence
        self._stalled = None       # (time, level) of a charge that stopped rising just short of full
        self._plugged = False      # this charge was recognised from the cable-in jump
        self._charge_began = None  # when this charge began

    def _begin(self, now, start, level, plugged):
        self.charging = True
        self._stalled = None
        self._plugged = plugged
        self._charge_began = start
        self._run_start = (start, level)
        self._run_high, self._last_high = self.percent, now

    def _stop_charging(self, now, stalled=False):
        self._stalled = (now, self._run_high) if stalled and (self._run_high or 0) >= 95 else None
        self.charging = False
        self.full = False
        self._run_start = self._run_high = self._last_high = None
        self._step = 1
        self._plugged = False
        self._charge_began = None
        self._since = now          # a new charge needs fresh evidence, not the climb that just ended

    def _patience(self, percent):
        """How long the level may stay flat before "Charging" is given up."""
        if percent >= 90:
            return 30 * 60                                  # the last part of a charge is slow
        per_point = 72.0                                    # a two-hour charge: 72 seconds per point
        if self._run_start is not None and self._run_high > self._run_start[1]:
            per_point = max(per_point, (self._last_high - self._run_start[0])
                            / float(self._run_high - self._run_start[1]))
        return min(15 * 60, max(8 * 60, 3 * per_point, self._step * 3 * 60))

    def add(self, now, percent, source=None, repeat=False):
        """Record one reading. Returns False if it was ignored.

        repeat=True marks a remembered value (Windows' Bluetooth level between two queries): it is not a
        new measurement, so it must never count as a second reading of the same level.
        """
        if repeat and self.samples and source == self.source:
            return False
        percent = max(0, min(100, int(percent)))
        if self.samples and (now - self.samples[-1][0] > self.GAP_RESET or source != self.source):
            self.reset()               # long pause, or the value now comes from somewhere else
        self.source = source
        previous = self.samples[-1][1] if self.samples else None
        self.samples.append((now, percent))
        self.samples = [s for s in self.samples if now - s[0] <= self.KEEP]
        self.percent = percent
        # how far the level moved from the lowest and from the highest reading of the last few minutes
        recent = [p for t, p in self.samples[:-1] if now - t <= self.JUMP_WINDOW]
        rise = percent - min(recent) if recent else 0
        fall = max(recent) - percent if recent else 0

        if self.charging:
            last_two = max(p for _, p in self.samples[-2:])
            if self.full and percent < 100:
                self._stop_charging(now)                   # it was full and is being used again
            elif fall >= self.JUMP:
                self._stop_charging(now)                   # dropped as suddenly as it jumped: cable out
            elif percent > self._run_high:
                self._step = percent - self._run_high
                self._run_high, self._last_high = percent, now
            elif last_two <= self._run_high - (self.PLUG_FALL if self._plugged else 2):
                self._stop_charging(now)                   # two readings well below the top: unplugged, in use
            elif percent < 100 and now - self._last_high > self._patience(percent):
                self._stop_charging(now, stalled=True)     # stopped rising: unplugged
        else:
            if self._stalled is not None and now - self._stalled[0] > 90 * 60:
                self._stalled = None
            if rise >= self.JUMP and source != "Bluetooth":
                # The level leapt up within a few minutes: the charging cable has just gone in.
                self._begin(now, now, percent, plugged=True)
                self._step = 1
            elif self._stalled is not None and percent >= 100 and previous is not None and previous < 100:
                # It stopped rising just short of full and has now reached 100 %: it was on the cable.
                stalled = self._stalled
                self._begin(now, stalled[0], stalled[1], plugged=False)
                self._step = 1
            elif len(self.samples) >= 2:
                newest = min(self.samples[-1][1], self.samples[-2][1])
                for youngest, oldest in self.COMPARE:
                    earlier = [(t, p) for t, p in self.samples[:-2] if youngest <= now - t <= oldest
                               and (self._since is None or t >= self._since)]
                    if not earlier:
                        continue
                    reference = max(p for _, p in earlier)
                    if newest - reference < 2:
                        continue
                    start = max(t for t, p in earlier if p == reference)
                    steps, top = 0, reference
                    for t, p in self.samples:
                        if t > start and p > top:
                            steps, top = steps + 1, p
                    if steps >= self.MIN_STEPS or newest - reference >= self.BIG_STEP:
                        self._begin(now, start, reference, plugged=False)
                        self._step = max(1, percent - reference)   # big jump = coarse gauge = longer pauses
                        break
        self.full = self.charging and percent >= 100
        return True

    def _recent_climb(self):
        """How fast the level has been rising lately: (points, minutes) between the first and the last
        step up within the last ten minutes of this charge, and the minutes since that last step.
        The first three minutes after a cable-in jump are left out: the jump itself is not charging.
        None if there is too little to go on."""
        if self._charge_began is None or len(self.samples) < 2:
            return None
        now = self.samples[-1][0]
        begin = max(self._charge_began + (self.JUMP_WINDOW if self._plugged else 0), now - 600)
        steps = [(t, p) for (_, before), (t, p) in zip(self.samples, self.samples[1:])
                 if p > before and t >= begin]
        if len(steps) < 2:
            return None
        (first_t, first_p), (last_t, last_p) = steps[0], steps[-1]
        minutes, gained = (last_t - first_t) / 60.0, last_p - first_p
        if minutes < 3 or gained < 2:
            return None
        return gained, minutes, (now - last_t) / 60.0

    def minutes_to_full(self):
        """Minutes until the headset reports 100 %, from how fast it has been climbing lately."""
        if not self.charging or self.percent is None or self.percent >= 100:
            return None
        remaining = 100 - self.percent
        nominal = remaining * self.FULL_CHARGE_MINUTES / 100.0
        estimate = nominal
        climb = self._recent_climb()
        if climb is not None:
            gained, minutes, since = climb
            per_point = minutes / gained
            # count down smoothly between two steps up, but never below one step's worth less
            observed = max((remaining - 1) * per_point, remaining * per_point - since)
            observed = max(0.4 * nominal, min(2.5 * nominal, observed))
            weight = min(1.0, gained / 5.0)            # little climb seen yet: lean on the rated time
            estimate = weight * observed + (1 - weight) * nominal
        return max(1, int(round(estimate)))

    def hours_left(self):
        if self.percent is None or self.charging:
            return None
        return self.percent / 100.0 * self.RATED_HOURS


def format_minutes(minutes):
    minutes = int(minutes)
    if minutes < 10:
        return "%d min" % max(1, minutes)
    minutes = int(round(minutes / 5.0) * 5)
    if minutes < 60:
        return "%d min" % minutes
    hours, rest = divmod(minutes, 60)
    return "%d h" % hours if rest == 0 else "%d h %d min" % (hours, rest)


def describe(reading, tracker):
    """Turn the latest reading into the words and numbers the screen shows."""
    view = {"known": False, "percent": None, "charging": False, "full": False,
            "headline": "--", "short": "", "long": "", "source": ""}
    status = (reading or {}).get("status")
    if reading is None:
        view["short"] = view["long"] = "Checking battery..."
    elif status == "ok" and tracker.percent is not None:
        percent = tracker.percent
        view.update(known=True, percent=percent, charging=tracker.charging, full=tracker.full,
                    headline="%d%%" % percent, source=reading.get("source", ""))
        if tracker.full:
            view["short"] = view["long"] = "Fully charged"
        elif tracker.charging:
            left = format_minutes(tracker.minutes_to_full() or 1)
            view["short"] = "Charging\nabout %s to full" % left
            view["long"] = "Charging - about %s until full" % left
        else:
            hours = tracker.hours_left() or 0.0
            left = "%d h" % round(hours) if hours >= 1 else format_minutes(hours * 60)
            view["short"] = "About %s left" % left
            view["long"] = "About %s of listening left" % left
    elif status == "off":
        view["short"] = "Headset is off"
        view["long"] = "The headset is off or out of range. Switch it on to see the battery."
    elif status == "no_receiver":
        view["short"] = "Headset not found"
        view["long"] = ("No G321 receiver found. Plug in the USB receiver, or connect the headset "
                        "to this PC by Bluetooth.")
    elif status == "no_lib":
        view["short"] = "Battery add-on missing"
        view["long"] = ("Battery support is not installed. Run Install.bat again. If that does not help, "
                        "install Python 3.14 (see READ ME FIRST) and run Install.bat once more.")
    else:
        view["short"] = "Battery not readable"
        view["long"] = (reading or {}).get("detail") or "The battery level could not be read."
    return view


# --------------------------------------------------------------------------
# Background polling
# --------------------------------------------------------------------------
class BatteryMonitor(threading.Thread):
    """Asks once a minute. For ten minutes after the level went up it asks every 30 seconds,
    so that a charge shows sooner; while the headset is silent it also asks every 30 seconds,
    so that switching it on is noticed quickly."""
    NORMAL, QUICK = 60, 30

    def __init__(self, on_reading, reader=None):
        super().__init__(daemon=True)
        self.on_reading = on_reading           # called from this thread with the reading dict
        self.reader = reader or BatteryReader()
        self._wake = threading.Event()
        self._stopping = False
        self._force = False
        self._last_percent = None
        self._quick_until = 0.0
        self._silent_since = None

    def refresh(self):
        self._force = True
        self._wake.set()

    def stop(self):
        self._stopping = True
        self._wake.set()

    def interval(self, reading, now):
        status = reading.get("status")
        if status == "ok":
            self._silent_since = None
            percent = reading.get("percent")
            if self._last_percent is not None and percent is not None and percent > self._last_percent:
                self._quick_until = now + 10 * 60
            self._last_percent = percent
            return self.QUICK if now < self._quick_until else self.NORMAL
        self._last_percent = None
        if status in ("off", "error"):
            if self._silent_since is None:
                self._silent_since = now
            if now - self._silent_since < 10 * 60:      # after ten silent minutes, stop hurrying
                return self.QUICK
        return self.NORMAL

    def run(self):
        while not self._stopping:
            force, self._force = self._force, False
            try:
                reading = self.reader.read(force=force)
            except Exception as exc:
                reading = {"status": "error", "detail": "Unexpected error: %s" % exc}
            if self._stopping:
                break
            try:
                self.on_reading(reading)
            except Exception:
                pass
            self._wake.wait(self.interval(reading, time.monotonic()))
            self._wake.clear()


# --------------------------------------------------------------------------
# Icon
# --------------------------------------------------------------------------
def battery_icon(percent, charging=False, width=96, height=48):
    """Draw a battery: fill follows the level, colour follows how low it is, bolt when charging."""
    from PIL import Image, ImageDraw
    k = 3
    w, h = width * k, height * k
    image = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    known = percent is not None
    edge = (242, 244, 247, 255) if known else (92, 98, 110, 255)
    stroke = max(2, int(round(h * 0.085)))
    nub = int(w * 0.075)
    body = (stroke // 2, stroke // 2, w - nub - stroke, h - stroke // 2 - 1)
    draw.rounded_rectangle(body, radius=int(h * 0.24), outline=edge, width=stroke)
    draw.rounded_rectangle((w - nub - stroke // 2, int(h * 0.32), w - 1, int(h * 0.68)),
                           radius=int(nub * 0.45), fill=edge)
    if known:
        if charging or percent > 30:
            colour = (61, 220, 132, 255)
        elif percent > 15:
            colour = (255, 176, 32, 255)
        else:
            colour = (255, 92, 92, 255)
        gap = int(stroke * 2.0)
        left, top, right, bottom = body[0] + gap, body[1] + gap, body[2] - gap, body[3] - gap
        span = (right - left) * max(0, min(100, percent)) / 100.0
        if percent > 0:
            span = max(span, (bottom - top) * 0.28)
            draw.rounded_rectangle((left, top, left + span, bottom), radius=int(h * 0.10), fill=colour)
        if charging:
            cx, cy, size = (body[0] + body[2]) / 2.0, h / 2.0, h * 0.80
            shape = ((0.16, -0.5), (-0.30, 0.08), (-0.03, 0.08), (-0.16, 0.5), (0.30, -0.08), (0.03, -0.08))
            for grow, fill in ((1.32, (14, 15, 18, 255)), (1.0, (255, 255, 255, 255))):
                draw.polygon([(cx + x * size * grow, cy + y * size * grow) for x, y in shape], fill=fill)
    return image.resize((width, height), Image.LANCZOS)
