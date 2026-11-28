"""
G321 Sound Studio
An unofficial sound control panel for the Logitech G321 LIGHTSPEED headset
(works with any Windows audio device). Not affiliated with Logitech.

Sound modes and the equalizer are applied through Equalizer APO
(https://sourceforge.net/projects/equalizerapo/), which must be installed once.

Files: g321_studio.pyw (this window), g321_battery.py (battery level),
headset.png (the headset picture). Keep them together in one folder.
"""
import json
import math
import os
import queue
import shutil
import sys
import threading
import time
import traceback
import webbrowser


def message_box(text, title="G321 Sound Studio"):
    """A plain Windows message box. The app has no console window, so this is how it reports a failed start."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
        except Exception:
            pass


try:
    import customtkinter as ctk
except Exception as _missing:
    message_box("G321 Sound Studio needs a few components that are not installed yet.\n\n"
                "Double-click Install.bat in the app's folder, wait until it says \"Done\", "
                "then start the app again.\n\n(%s)" % _missing)
    raise SystemExit(1)

# The battery code lives in its own file. The app still starts if it is missing.
try:
    import g321_battery as battery
except Exception:
    battery = None

APP_NAME = "G321 Sound Studio"
IS_WIN = sys.platform == "win32"
APO_URL = "https://sourceforge.net/projects/equalizerapo/"
PRODUCT_URL = "https://www.logitechg.com/en-eu/shop/p/g321.981-001563"
ICON_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "g321_studio.ico")

# Facts from Logitech's G321 product page
SPECS = [
    ("Model", "G321 LIGHTSPEED Wireless Gaming Headset"),
    ("Weight", "210 g"),
    ("Drivers", "40 mm"),
    ("Battery", "20+ hours, rechargeable over USB-C"),
    ("Wireless", "2.4 GHz LIGHTSPEED and Bluetooth 5.2\n(switch with the button on the headset)"),
    ("Microphone", "Flip-to-mute boom, 16 kHz"),
    ("Works with", "PC, PS5, Nintendo Switch / Switch 2"),
]
PICTURE_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")

BANDS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
BAND_LABELS = ["31", "62", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"]
GAIN_RANGE = 12          # sliders go from -12 dB to +12 dB
EQ_Q = 1.41              # width of each band (one octave)
MAX_BOOST = 12           # extra loudness, dB

# What closing the app does to the sound: setting value -> words on the Devices page
CLOSE_CHOICES = {"ask": "Ask me", "keep": "Keep the sound", "original": "Original sound"}

MODES = {
    "Default":    {"desc": "Original sound",               "gains": [0] * 10},
    "Gaming":     {"desc": "Footsteps", "gains": [-2, -1, 0, -1, 0, 1, 3, 5, 3, 1]},
    "Movies":     {"desc": "Cinema",   "gains": [5, 4, 3, 0, -1, 0, 2, 3, 2, 2]},
    "Music":      {"desc": "Warm, bright",      "gains": [4, 3, 2, 0, -1, 0, 1, 2, 3, 3]},
    "YouTube":    {"desc": "Clear voices",               "gains": [-3, -2, 0, 1, 2, 3, 3, 2, 1, 0]},
    "Bass Boost": {"desc": "Deep bass",               "gains": [7, 6, 4, 2, 0, 0, 0, 0, 0, 0]},
}

# Colours
BG = "#0e0f12"
PANEL = "#17191e"
PANEL_2 = "#1f2229"
ACCENT = "#00b8fc"
ACCENT_DARK = "#0090c8"
TEXT = "#f2f4f7"
MUTED = "#8a919e"
WARN = "#ffb020"
GOOD = "#3ddc84"


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
def settings_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    path = os.path.join(base, "G321Studio")
    os.makedirs(path, exist_ok=True)
    return path


def error_log_path():
    return os.path.join(settings_dir(), "error.log")


def log_error(text):
    """Append a problem report to error.log (the app has no console to print to)."""
    try:
        path = error_log_path()
        mode = "w" if os.path.exists(path) and os.path.getsize(path) > 200000 else "a"
        with open(path, mode, encoding="utf-8") as handle:
            handle.write("%s\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except Exception:
        pass


def _number(value, default, low, high):
    """A value read from the settings file, forced to be a sane number inside its allowed range."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        number = float(value)                      # a 400-digit number raises OverflowError here
    except (OverflowError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return max(low, min(high, number))


class Settings:
    def __init__(self):
        self.path = os.path.join(settings_dir(), "settings.json")
        self.data = {
            "mode": "Default",
            "eq_enabled": True,
            "boost": 0.0,
            "battery_notify": True,
            "on_close": "ask",     # closing the app with a mode on: "ask", "keep" or "original"
            "custom": {},          # mode name -> list of 10 gains edited by the user
        }
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                self.data.update(loaded)
        except Exception:
            pass
        self._clean()

    def _clean(self):
        """A damaged or hand-edited file must never stop the app or push the loudness past its limit."""
        data = self.data
        if data.get("mode") not in MODES:
            data["mode"] = "Default"
        data["eq_enabled"] = bool(data.get("eq_enabled", True))
        data["battery_notify"] = bool(data.get("battery_notify", True))
        if data.get("on_close") not in CLOSE_CHOICES:
            data["on_close"] = "ask"
        data["boost"] = _number(data.get("boost"), 0.0, 0.0, float(MAX_BOOST))
        custom = {}
        if isinstance(data.get("custom"), dict):
            for name, gains in data["custom"].items():
                if name in MODES and isinstance(gains, list) and len(gains) == len(BANDS):
                    cleaned = [_number(g, None, -float(GAIN_RANGE), float(GAIN_RANGE)) for g in gains]
                    if None not in cleaned:        # one bad value: forget this tuning, the mode's own is used
                        custom[name] = cleaned
        data["custom"] = custom

    def save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
        except Exception:
            pass

    def gains_for(self, mode):
        g = self.data["custom"].get(mode)
        if isinstance(g, list) and len(g) == len(BANDS):
            return [float(x) for x in g]
        return [float(x) for x in MODES[mode]["gains"]]


# --------------------------------------------------------------------------
# Equalizer APO
# --------------------------------------------------------------------------
class EqualizerAPO:
    PRESET_FILE = "g321_studio.txt"
    INCLUDE_LINE = "Include: g321_studio.txt"
    BACKUP_FILE = "config.before_g321_studio.txt"

    def __init__(self, config_dir=None):
        self.config_dir = config_dir or self._find()

    @staticmethod
    def _find():
        if not IS_WIN:
            return None
        try:
            import winreg
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\EqualizerAPO",
                                        0, winreg.KEY_READ | view) as key:
                        path, _ = winreg.QueryValueEx(key, "ConfigPath")
                        if path and os.path.isdir(path):
                            return path
                except OSError:
                    continue
        except Exception:
            pass
        for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"), r"C:\Program Files"):
            if root:
                path = os.path.join(root, "EqualizerAPO", "config")
                if os.path.isdir(path):
                    return path
        return None

    @property
    def installed(self):
        return bool(self.config_dir and os.path.isdir(self.config_dir))

    # The preset only works at music sample rates. Bluetooth call audio (8 to 32 kHz) gets no filters
    # and no boost at all: there the top bands would sit above the highest frequency the audio can hold.
    MIN_SAMPLE_RATE = 44100
    SAMPLE_RATES = (44100.0, 48000.0, 88200.0, 96000.0, 176400.0, 192000.0)

    @staticmethod
    def _response_db(filters, freq, sample_rate):
        w = 2 * math.pi * freq / sample_rate
        z1 = complex(math.cos(w), -math.sin(w))
        z2 = z1 * z1
        total = 0.0
        for b0, b1, b2, a0, a1, a2 in filters:
            total += 20 * math.log10(abs((b0 + b1 * z1 + b2 * z2) / (a0 + a1 * z1 + a2 * z2)))
        return total

    @classmethod
    def combined_peak_db(cls, gains):
        """The largest boost, in dB, of all the filters together.

        Neighbouring bands overlap and add up, so this is more than the highest slider:
        all ten sliders at +12 dB boost the middle of the range by about 18 dB. The exact
        shape of the top bands depends on the sound card's sample rate, so every rate the
        preset can run at is checked and the highest result is used.
        """
        steps, top = 360, 20000.0
        ratio = (top / 10.0) ** (1.0 / steps)
        peak = 0.0
        for sample_rate in cls.SAMPLE_RATES:
            filters = []
            for freq, gain in zip(BANDS, gains):
                if abs(gain) < 0.05:
                    continue
                a = 10 ** (gain / 40.0)
                w0 = 2 * math.pi * freq / sample_rate
                alpha = math.sin(w0) / (2 * EQ_Q)
                c = -2 * math.cos(w0)
                filters.append((1 + alpha * a, c, 1 - alpha * a, 1 + alpha / a, c, 1 - alpha / a))
            if not filters:
                continue
            values = [cls._response_db(filters, 10.0 * ratio ** i, sample_rate) for i in range(steps + 1)]
            best = max(values)
            # A narrow peak can fall between two grid points, so look closer around every hump.
            for i in range(steps + 1):
                if values[i] >= values[max(i - 1, 0)] and values[i] >= values[min(i + 1, steps)]:
                    low_f, high_f = 10.0 * ratio ** max(i - 1, 0), 10.0 * ratio ** min(i + 1, steps)
                    for k in range(1, 24):
                        freq = low_f * (high_f / low_f) ** (k / 24.0)
                        best = max(best, cls._response_db(filters, freq, sample_rate))
            peak = max(peak, best)
        return peak

    @classmethod
    def build(cls, gains, eq_enabled, boost):
        """Return the Equalizer APO preset text for the given settings."""
        gains = [_number(g, 0.0, -float(GAIN_RANGE), float(GAIN_RANGE)) for g in list(gains)[:len(BANDS)]]
        gains = [float("%.1f" % g) for g in gains]        # exactly the values written below
        boost = _number(boost, 0.0, 0.0, float(MAX_BOOST))
        headroom = 0.0
        if eq_enabled and any(abs(g) >= 0.05 for g in gains):
            # Turn the whole signal down by as much as the filters can turn it up (+0.1 dB spare),
            # so that with the boost at 0 the equalizer alone does not make anything louder.
            headroom = math.ceil((cls.combined_peak_db(gains) + 0.1) * 10 - 1e-9) / 10.0
        lines = ["# Generated by G321 Sound Studio - edits here are overwritten",
                 "Stage: post-mix",                        # playback only: never applied to a microphone
                 "If: sampleRate >= %d" % cls.MIN_SAMPLE_RATE,
                 "Preamp: %.1f dB" % (boost - headroom)]
        if eq_enabled:
            for i, (freq, gain) in enumerate(zip(BANDS, gains), start=1):
                if abs(gain) >= 0.05:
                    lines.append("Filter %d: ON PK Fc %d Hz Gain %.1f dB Q %.2f" % (i, freq, gain, EQ_Q))
        lines.append("EndIf:")
        return "\n".join(lines) + "\n"

    # -- files ---------------------------------------------------------------
    PREVIOUS_FILE = "config.before_g321_studio.previous.txt"

    def _config(self):
        return os.path.join(self.config_dir, "config.txt")

    def _backup(self):
        return os.path.join(self.config_dir, self.BACKUP_FILE)

    @staticmethod
    def _read_bytes(path):
        """The file's bytes, or None if it does not exist."""
        try:
            with open(path, "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None

    @staticmethod
    def _write_bytes(path, data):
        """Write a whole file so that it is never seen half-written: write a temporary file, then swap.

        A file marked read-only is left alone (the swap would otherwise replace it on some systems).
        """
        if os.path.exists(path) and not os.access(path, os.W_OK):
            raise PermissionError(13, "The file is read-only", path)
        temporary = path + ".g321tmp"
        try:
            with open(temporary, "wb") as f:
                f.write(data)
            os.replace(temporary, path)
        except OSError:
            try:
                os.remove(temporary)
            except OSError:
                pass
            with open(path, "wb") as f:              # the swap was refused (file in use): plain write
                f.write(data)

    @staticmethod
    def _utf16(data):
        return bool(data) and data[:2] in (b"\xff\xfe", b"\xfe\xff")

    @classmethod
    def _text_lines(cls, data):
        """The file's lines as text, to recognise the app's line. Handles UTF-8, ANSI and UTF-16 files."""
        if not data:
            return []
        if cls._utf16(data):
            return data.decode("utf-16", errors="ignore").splitlines()
        return [line.decode("utf-8", errors="ignore") for line in data.split(b"\n")]

    @classmethod
    def _is_preset_line(cls, text):
        squeeze = lambda value: "".join(value.replace("\ufeff", "").split()).lower()
        return squeeze(text) == squeeze(cls.INCLUDE_LINE)

    @classmethod
    def _uses_preset(cls, data):
        """True if this config content includes the app's preset (on its own or among other lines)."""
        return any(cls._is_preset_line(text) for text in cls._text_lines(data))

    @classmethod
    def _only_preset(cls, data):
        """True if this config content does nothing except include the app's preset."""
        meaningful = [text.replace("\ufeff", "").strip() for text in cls._text_lines(data)]
        meaningful = [text for text in meaningful if text and not text.startswith("#")]
        return bool(meaningful) and all(cls._is_preset_line(text) for text in meaningful)

    @classmethod
    def _without_preset(cls, data):
        """The same file with the app's Include line taken out. Everything else stays exactly as it was."""
        if cls._utf16(data):
            little = data[:2] == b"\xff\xfe"
            try:
                text = data[2:].decode("utf-16-le" if little else "utf-16-be")
            except UnicodeDecodeError:
                return data                            # cannot be edited safely: leave it as it is
            kept = "".join(line for line in text.splitlines(True) if not cls._is_preset_line(line))
            return data[:2] + kept.encode("utf-16-le" if little else "utf-16-be")
        return b"\n".join(line for line in data.split(b"\n")
                           if not cls._is_preset_line(line.decode("utf-8", errors="ignore")))

    @property
    def active(self):
        """True when Equalizer APO is set to use this app's preset. Only turn_on() makes it so."""
        if not self.installed:
            return False
        try:
            return self._uses_preset(self._read_bytes(self._config()))
        except OSError:
            return False

    def write_preset(self, gains, eq_enabled, boost):
        """Write the app's own preset file. Equalizer APO only uses it while 'active'. Returns (ok, message)."""
        if not self.installed:
            return False, "Equalizer APO is not installed"
        try:
            text = self.build(gains, eq_enabled, boost).replace("\n", "\r\n")
            self._write_bytes(os.path.join(self.config_dir, self.PRESET_FILE), text.encode("utf-8"))
            return True, "Applied"
        except PermissionError:
            return False, "No permission to write the Equalizer APO config folder."
        except Exception as exc:
            return False, "Could not write the preset (%s)." % exc

    def _save_backup(self, data):
        """Keep what config.txt held before "Turn on". The backup before that is kept one step back."""
        backup = self._backup()
        old = self._read_bytes(backup)
        if old == data:
            return
        if old is not None:
            self._write_bytes(os.path.join(self.config_dir, self.PREVIOUS_FILE), old)
        self._write_bytes(backup, data)

    def turn_on(self):
        """Make Equalizer APO use this app's preset. Whatever config.txt held before is kept as a backup.

        This is the only place config.txt is replaced, and it only runs when the user clicks Turn on.
        """
        config = self._config()
        current = self._read_bytes(config)
        if self._uses_preset(current):
            return                                     # already on
        self._save_backup(current or b"")              # byte for byte, whatever its encoding (even empty)
        self._write_bytes(config, ("# G321 Sound Studio is in control. Use \"Turn off\" in the app to get "
                                   "your own settings back.\r\n" + self.INCLUDE_LINE + "\r\n").encode("utf-8"))

    def turn_off(self):
        """Give config.txt back.

        - If config.txt holds only the app's line, the backup made at "Turn on" is restored.
        - If the user added their own lines next to it, only the app's line is taken out.
        - If config.txt does not use the app's preset at all, it is left exactly as it is.
        """
        config = self._config()
        current = self._read_bytes(config)
        if not self._uses_preset(current):
            return
        if not self._only_preset(current):
            self._write_bytes(config, self._without_preset(current))
            return
        backup = self._read_bytes(self._backup())
        if backup is None:
            backup = b"# Equalizer APO: no filters (G321 Sound Studio was turned off)\r\n"
        self._write_bytes(config, self._without_preset(backup))


# --------------------------------------------------------------------------
# Windows audio (volume, microphone, default device)
# --------------------------------------------------------------------------
class AudioBackend:
    """Thin wrapper around the Windows Core Audio API. Every call fails soft."""

    def __init__(self):
        self.available = False
        if not IS_WIN:
            return
        try:
            import comtypes  # noqa: F401
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume  # noqa: F401
            self.available = True
        except Exception:
            self.available = False

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _endpoint(dev):
        ev = getattr(dev, "EndpointVolume", None)
        if ev is not None:
            return ev
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import IAudioEndpointVolume
        iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return iface.QueryInterface(IAudioEndpointVolume)

    @staticmethod
    def _dev_id(dev):
        dev_id = getattr(dev, "id", None)
        return dev_id if dev_id else dev.GetId()

    def _speakers(self):
        from pycaw.pycaw import AudioUtilities
        return AudioUtilities.GetSpeakers()

    def _microphone(self):
        from pycaw.pycaw import AudioUtilities
        return AudioUtilities.GetMicrophone()

    def _microphones(self):
        """Windows' default recording device, plus the one chat apps use when that is a different one."""
        devices = []
        try:
            devices.append(self._microphone())
        except Exception:
            pass
        try:
            from pycaw.pycaw import AudioUtilities
            chat = AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(1, 2)   # capture, communications
            if chat is not None and all(self._dev_id(chat) != self._dev_id(d) for d in devices):
                devices.append(chat)
        except Exception:
            pass
        return devices

    # -- output volume -----------------------------------------------------
    def get_volume(self):
        if not self.available:
            return None
        try:
            return float(self._endpoint(self._speakers()).GetMasterVolumeLevelScalar())
        except Exception:
            return None

    def set_volume(self, value):
        if not self.available:
            return
        try:
            self._endpoint(self._speakers()).SetMasterVolumeLevelScalar(max(0.0, min(1.0, value)), None)
        except Exception:
            pass

    # -- microphone --------------------------------------------------------
    def get_mic_volume(self):
        if not self.available:
            return None
        try:
            return float(self._endpoint(self._microphone()).GetMasterVolumeLevelScalar())
        except Exception:
            return None

    def set_mic_volume(self, value):
        if not self.available:
            return
        try:
            self._endpoint(self._microphone()).SetMasterVolumeLevelScalar(max(0.0, min(1.0, value)), None)
        except Exception:
            pass

    def get_mic_mute(self):
        if not self.available:
            return None
        try:
            return bool(self._endpoint(self._microphone()).GetMute())
        except Exception:
            return None

    def set_mic_mute(self, muted):
        if not self.available:
            return
        for device in self._microphones():
            try:
                self._endpoint(device).SetMute(1 if muted else 0, None)
            except Exception:
                pass

    # -- devices -----------------------------------------------------------
    def list_outputs(self):
        """Return [(device_id, name, is_default)] for active playback devices."""
        if not self.available:
            return []
        try:
            from pycaw.pycaw import AudioUtilities
            try:
                default_id = self._dev_id(self._speakers())
            except Exception:
                default_id = None
            result = []
            for dev in AudioUtilities.GetAllDevices():
                dev_id = getattr(dev, "id", None)
                name = getattr(dev, "FriendlyName", None)
                if not dev_id or not name or not dev_id.startswith("{0.0.0."):
                    continue                      # {0.0.0.} = playback, {0.0.1.} = recording
                state = getattr(dev, "state", None)
                state_val = getattr(state, "value", state)
                state_name = str(getattr(state, "name", state))
                if not (state_val == 1 or "Active" in state_name):
                    continue
                result.append((dev_id, name, dev_id == default_id))
            return result
        except Exception:
            return []

    def set_default_output(self, dev_id):
        if not self.available:
            return False
        try:
            import comtypes
            from ctypes import HRESULT, c_int, c_uint, c_wchar_p
            from comtypes import GUID, IUnknown, STDMETHOD

            class IPolicyConfig(IUnknown):
                _iid_ = GUID("{f8679f50-850a-41cf-9c72-430f290290c8}")
                _methods_ = [STDMETHOD(HRESULT, name) for name in (
                    "GetMixFormat", "GetDeviceFormat", "ResetDeviceFormat", "SetDeviceFormat",
                    "GetProcessingPeriod", "SetProcessingPeriod", "GetShareMode", "SetShareMode",
                    "GetPropertyValue", "SetPropertyValue")] + [
                    STDMETHOD(HRESULT, "SetDefaultEndpoint", [c_wchar_p, c_uint]),
                    STDMETHOD(HRESULT, "SetEndpointVisibility", [c_wchar_p, c_int]),
                ]

            policy = comtypes.CoCreateInstance(
                GUID("{870af99c-171d-4f9e-af0d-e63df40c2bc9}"), IPolicyConfig, comtypes.CLSCTX_ALL)
            for role in (0, 1, 2):                # console, multimedia, communications
                policy.SetDefaultEndpoint(dev_id, role)
            return True
        except Exception:
            return False


# --------------------------------------------------------------------------
# Global hotkey (Ctrl+Alt+M toggles the microphone)
# --------------------------------------------------------------------------
def start_hotkey_thread(events):
    if not IS_WIN:
        return

    def worker():
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, WM_HOTKEY = 0x0001, 0x0002, 0x4000, 0x0312
            if not user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x4D):
                events.put(("shortcut_taken", None))   # another program already owns Ctrl+Alt+M
                return
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    events.put(("toggle_mic", "shortcut"))
        except Exception:
            pass

    threading.Thread(target=worker, daemon=True).start()


# --------------------------------------------------------------------------
# One copy at a time
# --------------------------------------------------------------------------
_KEEP_HANDLES = []


def claim_single_instance(events):
    """Return False if the app is already running; that copy is then asked to show its window.

    Closing the window only hides the app in the tray, so starting it "again" is an easy mistake.
    Two copies would both poll the receiver and could fight over the sound settings.
    """
    if not IS_WIN:
        return True
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateEventW.restype = wintypes.HANDLE
        kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.SetEvent.argtypes = [wintypes.HANDLE]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        mutex = kernel32.CreateMutexW(None, False, "G321SoundStudio.Running")
        error = ctypes.get_last_error()
        # 183 = ERROR_ALREADY_EXISTS. 5 = ERROR_ACCESS_DENIED: the first copy runs as administrator.
        already_running = error == 183 or (not mutex and error == 5)
        event = kernel32.CreateEventW(None, False, False, "G321SoundStudio.ShowWindow")
        if already_running:
            try:
                user32 = ctypes.WinDLL("user32")
                user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
                user32.AllowSetForegroundWindow(0xFFFFFFFF)       # ASFW_ANY: let the first copy come forward
            except Exception:
                pass
            if event:
                kernel32.SetEvent(event)
            else:
                message_box("G321 Sound Studio is already running.\n\n"
                            "Look for its icon next to the clock (it may be under the small arrow).")
            return False
        _KEEP_HANDLES.extend([mutex, event])                      # held until the app exits
        if event:
            def wait_for_second_start():
                while kernel32.WaitForSingleObject(event, 0xFFFFFFFF) == 0:
                    events.put(("show", None))
            threading.Thread(target=wait_for_second_start, daemon=True).start()
        return True
    except Exception:
        return True


def no_wheel(slider):
    """Stop the mouse wheel and touchpad scrolling from moving a slider.

    customtkinter 6 moves sliders with the wheel. Over the volume or boost slider that would
    make the sound louder by accident, so sliders here only move when they are dragged or clicked.
    """
    try:
        slider._mouse_scroll_event = lambda event=None: None    # also covers the library re-binding later
    except Exception:
        pass
    try:
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            slider._canvas.bind(sequence, lambda event: "break")
    except Exception:
        pass
    return slider


def headset_picture(size=150):
    """Draw a simple headset illustration (generic artwork, not a product photo)."""
    from PIL import Image, ImageDraw
    k = 4                                        # draw large, then shrink for smooth edges
    s = size * k
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    u = s / 100.0
    box = lambda x0, y0, x1, y1: (x0 * u, y0 * u, x1 * u, y1 * u)
    white, shade, blue, dark = (236, 239, 244, 255), (198, 204, 214, 255), (0, 184, 252, 255), (40, 44, 52, 255)
    d.arc(box(17, 8, 83, 92), 180, 360, fill=white, width=int(7 * u))            # headband
    d.arc(box(24, 15, 76, 85), 200, 340, fill=blue, width=int(2.2 * u))          # inner strap
    d.rounded_rectangle(box(16, 44, 23, 62), int(3 * u), fill=shade)             # left yoke
    d.rounded_rectangle(box(77, 44, 84, 62), int(3 * u), fill=shade)             # right yoke
    d.rounded_rectangle(box(8, 50, 30, 88), int(10 * u), fill=white)             # left cup
    d.rounded_rectangle(box(70, 50, 92, 88), int(10 * u), fill=white)            # right cup
    d.rounded_rectangle(box(24, 54, 34, 84), int(5 * u), fill=dark)              # left cushion
    d.rounded_rectangle(box(66, 54, 76, 84), int(5 * u), fill=dark)              # right cushion
    d.ellipse(box(13, 63, 21, 71), fill=blue)                                    # accent dot
    d.ellipse(box(79, 63, 87, 71), fill=blue)
    d.line([(14 * u, 82 * u), (20 * u, 94 * u), (40 * u, 96 * u)], fill=dark, width=int(2.6 * u), joint="curve")
    d.rounded_rectangle(box(38, 93, 48, 99), int(3 * u), fill=dark)              # microphone tip
    return img.resize((size, size), Image.LANCZOS)


def user_picture_path():
    """A picture the user picked in the app, otherwise headset.png (or .jpg ...) next to the app."""
    here = os.path.dirname(os.path.abspath(__file__))
    for folder, stem in ((settings_dir(), "headset_picture"), (here, "headset")):
        for ext in PICTURE_TYPES:
            path = os.path.join(folder, stem + ext)
            if os.path.isfile(path):
                return path
    return None


def soft_glow(size, colour=(0, 184, 252), strength=0.50):
    """A soft round light. It lets a dark headset stand out from the dark panel behind it."""
    from PIL import Image
    small = 48
    mask = Image.new("L", (small, small), 0)
    pixels = mask.load()
    centre = (small - 1) / 2.0
    for y in range(small):
        for x in range(small):
            r = math.hypot(x - centre, y - centre) / (small * 0.48)
            if r < 1.0:
                pixels[x, y] = int(255 * strength * (1.0 - r * r) ** 2)
    glow = Image.new("RGBA", (size, size), colour + (0,))
    glow.putalpha(mask.resize((size, size), Image.BICUBIC))
    return glow


def load_headset_image(size):
    """The headset picture (background already removed) on a soft glow, drawn at double size."""
    from PIL import Image
    big = size * 2
    canvas = soft_glow(big)
    picture = None
    path = user_picture_path()
    if path:
        try:
            picture = Image.open(path).convert("RGBA")
        except Exception:
            picture = None
    if picture is None:
        picture = headset_picture(big)             # simple built-in drawing as a last resort
    room = int(big * 0.88)
    picture.thumbnail((room, room), Image.LANCZOS)
    canvas.alpha_composite(picture, ((big - picture.width) // 2, (big - picture.height) // 2))
    return canvas


# --------------------------------------------------------------------------
# User interface
# --------------------------------------------------------------------------
class App(ctk.CTk):
    def __init__(self, apo=None, audio=None, battery_monitor=True, events=None):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title(APP_NAME)
        if IS_WIN and os.path.isfile(ICON_FILE):   # the app's own icon in the title bar and taskbar
            try:
                self.iconbitmap(default=ICON_FILE)
            except Exception:
                pass
        self.geometry("1020x660")
        self.minsize(980, 640)
        self.configure(fg_color=BG)

        self.settings = Settings()
        self.apo = apo or EqualizerAPO()
        self.audio = audio or AudioBackend()
        self.events = events if events is not None else queue.Queue()
        self.tray = None
        self.banner = None
        self._apply_job = None
        self._loading = False
        self._closing = False
        self._original_while_closed = False    # the headset's own sound until the window opens again
        self._asked_this_close = False         # answered the closing question since the window was shown
        self._close_dialog = None

        self.tracker = battery.BatteryTracker() if battery is not None else None
        self.monitor = None
        self.last_reading = None
        self._battery_time = ""
        self._battery_stamp = 0.0
        self._batt_icon_key = object()
        self._notified_low = self._notified_full = False

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._build_sidebar()
        self.pages = {}
        container = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        container.grid(row=0, column=1, sticky="nsew", padx=(0, 18), pady=18)
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(0, weight=1)
        for name, builder in (("Sound", self._build_sound_page),
                              ("Microphone", self._build_mic_page),
                              ("Devices", self._build_devices_page),
                              ("Headset", self._build_headset_page)):
            page = ctk.CTkFrame(container, fg_color=BG, corner_radius=0)
            page.grid(row=0, column=0, sticky="nsew")
            builder(page)
            self.pages[name] = page

        if float(self.settings.data.get("boost", 0)) > 0 and not self.apo.active:
            self._set_boost(0.0)                   # the boost only exists while sound modes are on
            self.settings.save()
        self.refresh_pictures()
        self.show_page("Sound")
        self.select_mode(self.settings.data["mode"], save=False)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._start_tray()
        self._render_battery()
        if battery is not None and battery_monitor:
            self.monitor = battery.BatteryMonitor(lambda reading: self.events.put(("battery", reading)))
            self.monitor.start()
        start_hotkey_thread(self.events)
        self.after(200, self._poll)
        self.after(400, self._refresh_system_state)

    # -- sidebar -----------------------------------------------------------
    def _build_sidebar(self):
        side = ctk.CTkFrame(self, width=210, fg_color=PANEL, corner_radius=0)
        side.grid(row=0, column=0, sticky="nsw", padx=(0, 18))
        side.grid_propagate(False)
        side.grid_rowconfigure(10, weight=1)

        ctk.CTkLabel(side, text="G321", font=ctk.CTkFont(size=30, weight="bold"),
                     text_color=ACCENT).grid(row=0, column=0, sticky="w", padx=22, pady=(20, 0))
        ctk.CTkLabel(side, text="SOUND STUDIO", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=MUTED).grid(row=1, column=0, sticky="w", padx=24, pady=(0, 14))

        self.nav_buttons = {}
        for i, name in enumerate(("Sound", "Microphone", "Devices", "Headset")):
            btn = ctk.CTkButton(side, text=name, anchor="w", height=38, corner_radius=8,
                                font=ctk.CTkFont(size=14), fg_color="transparent",
                                hover_color=PANEL_2, text_color=TEXT,
                                command=lambda n=name: self.show_page(n))
            btn.grid(row=2 + i, column=0, sticky="ew", padx=14, pady=2)
            self.nav_buttons[name] = btn
        side.grid_columnconfigure(0, weight=1)

        # headset picture
        self.side_pic = ctk.CTkLabel(side, text="")
        self.side_pic.grid(row=6, column=0, pady=(6, 0))
        ctk.CTkLabel(side, text="G321 LIGHTSPEED", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=MUTED).grid(row=7, column=0, pady=(0, 0))
        self.big_pic = None

        # battery, right under the headset
        level = ctk.CTkFrame(side, fg_color="transparent")
        level.grid(row=8, column=0, pady=(6, 0))
        self.side_batt_icon = ctk.CTkLabel(level, text="")
        self.side_batt_icon.grid(row=0, column=0, padx=(0, 8))
        self.side_batt_pct = ctk.CTkLabel(level, text="--", font=ctk.CTkFont(size=17, weight="bold"),
                                          text_color=MUTED)
        self.side_batt_pct.grid(row=0, column=1)
        self.side_batt_text = ctk.CTkLabel(side, text="", font=ctk.CTkFont(size=11), text_color=MUTED,
                                           wraplength=180, justify="center")
        self.side_batt_text.grid(row=9, column=0, sticky="n")

        self.status_box = ctk.CTkFrame(side, fg_color=PANEL_2, corner_radius=10)
        self.status_box.grid(row=11, column=0, sticky="ew", padx=14, pady=12)
        self.status_title = ctk.CTkLabel(self.status_box, text="", font=ctk.CTkFont(size=12, weight="bold"))
        self.status_title.pack(anchor="w", padx=12, pady=(10, 0))
        self.status_text = ctk.CTkLabel(self.status_box, text="", font=ctk.CTkFont(size=11),
                                        text_color=MUTED, wraplength=160, justify="left")
        self.status_text.pack(anchor="w", padx=12, pady=(2, 8))
        self.status_button = ctk.CTkButton(self.status_box, text="", height=28)
        self._update_engine_status()

    def _update_engine_status(self, error=None):
        """Show whether the sound modes are in effect, and offer the one fitting action."""
        if not self.apo.installed:
            state = "missing"
        elif self.apo.active:
            state = "on"
        else:
            state = "off"
        title, colour, text, label, command = {
            "missing": ("Sound engine missing", WARN, "Install Equalizer APO once so modes and EQ can take effect.",
                        "Get Equalizer APO", lambda: webbrowser.open(APO_URL)),
            "off": ("Sound modes are off", WARN,
                    "Lets this app control Equalizer APO. Your current settings there are saved first.",
                    "Turn on", self.turn_on_sound),
            "on": ("Sound engine on", GOOD, "Changes apply instantly.", "Turn off", self.turn_off_sound),
        }[state]
        if error:
            title, colour, text = "Sound engine error", WARN, error
            if len(text) > 140:
                text = text[:137].rstrip() + "..."
        self._engine_state = state
        slider = getattr(self, "boost_slider", None)
        if slider is not None:                     # the boost only exists while sound modes are on
            if state == "on":
                slider.configure(state="normal", progress_color=WARN, button_color=WARN)
            else:
                slider.configure(state="disabled", progress_color="#3a3f4a", button_color="#5a606c")
                if float(self.settings.data.get("boost", 0)) > 0:
                    self._set_boost(0.0)           # no boost while sound modes are off
            self._update_boost_label()
        strong = state != "on"
        self.status_title.configure(text=title, text_color=colour)
        self.status_text.configure(text=text)
        self.status_button.configure(text=label, command=command,
                                     fg_color=ACCENT if strong else "#2a2e37",
                                     hover_color=ACCENT_DARK if strong else "#343946",
                                     text_color="#00121a" if strong else TEXT)
        self.status_button.pack(anchor="w", padx=12, pady=(0, 12))
        if self.banner is not None:                # the same message, where it cannot be missed
            if state == "on" and not error:
                self.banner.pack_forget()
            else:
                self.banner_text.configure(text="Sound engine problem: see bottom left." if error else {
                    "missing": "No effect yet: Equalizer APO is not installed.",
                    "off": "Sound modes are off.", "on": ""}[state])
                self.banner_button.configure(text=label, command=command)
                self.banner.pack(side="right")

    def _set_boost(self, value):
        self.settings.data["boost"] = float(value)
        self.boost_slider.set(value)
        self._update_boost_label()

    def turn_on_sound(self):
        """The user asked for it: let Equalizer APO use this app's preset (their config is backed up).

        The boost is set to 0 first and the preset written BEFORE Equalizer APO is pointed at it,
        so turning on can never make the sound jump louder.
        """
        self._set_boost(0.0)
        self.apply_now()
        error = None
        try:
            self.apo.turn_on()
        except PermissionError:
            error = "No permission to change Equalizer APO's settings."
        except Exception as exc:
            error = "Could not turn on (%s)." % exc
        self._update_engine_status(error)

    def turn_off_sound(self):
        """Hand Equalizer APO back: the user's earlier config is restored. The boost goes back to 0."""
        error = None
        try:
            self.apo.turn_off()
        except PermissionError:
            error = "No permission to change Equalizer APO's settings."
        except Exception as exc:
            error = "Could not turn off (%s)." % exc
        self._set_boost(0.0)
        self.apply_now()
        if error:
            self._update_engine_status(error)

    def show_page(self, name):
        self.pages[name].tkraise()
        for key, btn in self.nav_buttons.items():
            btn.configure(fg_color=PANEL_2 if key == name else "transparent",
                          text_color=ACCENT if key == name else TEXT)
        if name == "Devices":
            self.refresh_devices()

    # -- sound page --------------------------------------------------------
    def _build_sound_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(page, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(4, 10))
        ctk.CTkLabel(head, text="Sound modes", font=ctk.CTkFont(size=22, weight="bold"),
                     text_color=TEXT).pack(side="left")
        self.banner = ctk.CTkFrame(head, fg_color=PANEL_2, corner_radius=10)   # shown only when modes have no effect
        self.banner_button = ctk.CTkButton(self.banner, text="", height=26, width=132, fg_color=ACCENT,
                                           hover_color=ACCENT_DARK, text_color="#00121a")
        self.banner_button.pack(side="right", padx=(10, 6), pady=3)
        self.banner_text = ctk.CTkLabel(self.banner, text="", font=ctk.CTkFont(size=12, weight="bold"),
                                        text_color=WARN)
        self.banner_text.pack(side="right", padx=(12, 0))

        cards = ctk.CTkFrame(page, fg_color="transparent")
        cards.grid(row=1, column=0, sticky="ew")
        self.mode_cards = {}
        for i, (name, info) in enumerate(MODES.items()):
            cards.grid_columnconfigure(i, weight=1, uniform="modes")
            card = ctk.CTkButton(cards, text="%s\n%s" % (name, info["desc"]), height=74,
                                 corner_radius=12, font=ctk.CTkFont(size=13, weight="bold"),
                                 fg_color=PANEL, hover_color=PANEL_2, text_color=TEXT,
                                 border_width=2, border_color=PANEL,
                                 command=lambda n=name: self.select_mode(n))
            card._text_label.configure(justify="center")
            card.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 8, 0))
            self.mode_cards[name] = card

        eq = ctk.CTkFrame(page, fg_color=PANEL, corner_radius=14)
        eq.grid(row=2, column=0, sticky="nsew", pady=(14, 0))
        eq.grid_columnconfigure(0, weight=1)
        eq.grid_rowconfigure(1, weight=1)

        head = ctk.CTkFrame(eq, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 0))
        self.eq_title = ctk.CTkLabel(head, text="Equalizer", font=ctk.CTkFont(size=16, weight="bold"))
        self.eq_title.pack(side="left")
        ctk.CTkButton(head, text="Reset mode", width=96, height=28, fg_color=PANEL_2,
                      hover_color="#2a2e37", command=self.reset_mode).pack(side="right")
        self.eq_switch = ctk.CTkSwitch(head, text="Enabled", progress_color=ACCENT,
                                       command=self.on_eq_toggle)
        self.eq_switch.pack(side="right", padx=16)
        if self.settings.data["eq_enabled"]:
            self.eq_switch.select()

        bands = ctk.CTkFrame(eq, fg_color="transparent")
        bands.grid(row=1, column=0, sticky="nsew", padx=12, pady=6)
        bands.grid_rowconfigure(1, weight=1)
        self.sliders, self.gain_labels = [], []
        for i, label in enumerate(BAND_LABELS):
            bands.grid_columnconfigure(i, weight=1, uniform="bands")
            gain_label = ctk.CTkLabel(bands, text="0", font=ctk.CTkFont(size=11), text_color=ACCENT)
            gain_label.grid(row=0, column=i)
            slider = ctk.CTkSlider(bands, from_=-GAIN_RANGE, to=GAIN_RANGE, number_of_steps=GAIN_RANGE * 4,
                                   orientation="vertical", progress_color=ACCENT, button_color=ACCENT,
                                   button_hover_color=ACCENT_DARK,
                                   command=lambda value, idx=i: self.on_band(idx, value))
            slider.grid(row=1, column=i, sticky="ns", pady=4)
            no_wheel(slider)
            ctk.CTkLabel(bands, text=label, font=ctk.CTkFont(size=11),
                         text_color=MUTED).grid(row=2, column=i)
            self.sliders.append(slider)
            self.gain_labels.append(gain_label)

        bottom = ctk.CTkFrame(page, fg_color="transparent")
        bottom.grid(row=3, column=0, sticky="ew", pady=(14, 0))
        bottom.grid_columnconfigure((0, 1), weight=1, uniform="bottom")

        vol = ctk.CTkFrame(bottom, fg_color=PANEL, corner_radius=14)
        vol.grid(row=0, column=0, sticky="ew", padx=(0, 7))
        self.vol_label = ctk.CTkLabel(vol, text="Volume", font=ctk.CTkFont(size=13, weight="bold"))
        self.vol_label.pack(anchor="w", padx=16, pady=(12, 0))
        self.vol_slider = ctk.CTkSlider(vol, from_=0, to=100, progress_color=ACCENT, button_color=ACCENT,
                                        button_hover_color=ACCENT_DARK, command=self.on_volume)
        self.vol_slider.pack(fill="x", padx=16, pady=(8, 16))
        no_wheel(self.vol_slider)

        boost = ctk.CTkFrame(bottom, fg_color=PANEL, corner_radius=14)
        boost.grid(row=0, column=1, sticky="ew", padx=(7, 0))
        self.boost_label = ctk.CTkLabel(boost, text="Loudness boost", font=ctk.CTkFont(size=13, weight="bold"),
                                        anchor="w", justify="left", wraplength=320)
        self.boost_label.pack(anchor="w", padx=16, pady=(12, 0))
        self.boost_slider = ctk.CTkSlider(boost, from_=0, to=MAX_BOOST, number_of_steps=MAX_BOOST * 2,
                                          progress_color=WARN, button_color=WARN,
                                          button_hover_color="#d99000", command=self.on_boost)
        self.boost_slider.set(float(self.settings.data.get("boost", 0)))
        self.boost_slider.pack(fill="x", padx=16, pady=(8, 16))
        no_wheel(self.boost_slider)
        self._update_boost_label()

    def select_mode(self, name, save=True):
        self.settings.data["mode"] = name
        for key, card in self.mode_cards.items():
            active = key == name
            card.configure(border_color=ACCENT if active else PANEL,
                           fg_color=PANEL_2 if active else PANEL,
                           text_color=ACCENT if active else TEXT)
        self.eq_title.configure(text="Equalizer  -  %s" % name)
        self._loading = True
        for slider, label, gain in zip(self.sliders, self.gain_labels, self.settings.gains_for(name)):
            slider.set(gain)
            label.configure(text=self._fmt(gain))
        self._loading = False
        self._refresh_tray_menu()
        self.schedule_apply(save=save)

    @staticmethod
    def _fmt(gain):
        text = "%+.1f" % gain
        return "0" if text in ("+0.0", "-0.0") else text

    def current_gains(self):
        return [round(s.get() * 4) / 4 for s in self.sliders]

    def on_band(self, idx, value):
        if self._loading:
            return
        self.gain_labels[idx].configure(text=self._fmt(round(value * 4) / 4))
        self.settings.data["custom"][self.settings.data["mode"]] = self.current_gains()
        self.schedule_apply()

    def reset_mode(self):
        mode = self.settings.data["mode"]
        self.settings.data["custom"].pop(mode, None)
        self.select_mode(mode)

    def on_eq_toggle(self):
        self.settings.data["eq_enabled"] = bool(self.eq_switch.get())
        self.schedule_apply()

    def on_volume(self, value):
        self.vol_label.configure(text="Volume  %d%%" % round(value))
        self.audio.set_volume(value / 100.0)

    def on_boost(self, value):
        self.settings.data["boost"] = round(value * 2) / 2
        self._update_boost_label()
        self.schedule_apply()

    def _update_boost_label(self):
        boost = float(self.settings.data.get("boost", 0))
        if getattr(self, "_engine_state", "off") != "on":
            text = "Loudness boost  (needs sound modes on)"
        elif boost <= 0:
            text = "Loudness boost  off"
        else:                                      # any boost pushes loud passages past full scale
            text = "Loudness boost  +%.1f dB  (may distort)" % boost
        self.boost_label.configure(text=text)

    def schedule_apply(self, save=True):
        if self._apply_job is not None:
            self.after_cancel(self._apply_job)
        self._apply_job = self.after(150, lambda: self.apply_now(save))

    def apply_now(self, save=True):
        self._apply_job = None
        self._original_while_closed = False        # the chosen sound is written again
        if save:
            self.settings.save()
        error = None
        if self.apo.installed:                     # writes this app's own preset file, never config.txt
            ok, message = self.apo.write_preset(self.current_gains(), self.settings.data["eq_enabled"],
                                                self.settings.data.get("boost", 0))
            error = None if ok else message
        self._update_engine_status(error)

    # -- microphone page ---------------------------------------------------
    def _build_mic_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(page, text="Microphone", font=ctk.CTkFont(size=22, weight="bold"),
                     text_color=TEXT).grid(row=0, column=0, sticky="w", pady=(4, 10))

        box = ctk.CTkFrame(page, fg_color=PANEL, corner_radius=14)
        box.grid(row=1, column=0, sticky="ew")
        self.mic_label = ctk.CTkLabel(box, text="Microphone level", font=ctk.CTkFont(size=13, weight="bold"))
        self.mic_label.pack(anchor="w", padx=18, pady=(16, 0))
        self.mic_slider = ctk.CTkSlider(box, from_=0, to=100, progress_color=ACCENT, button_color=ACCENT,
                                        button_hover_color=ACCENT_DARK, command=self.on_mic_volume)
        self.mic_slider.pack(fill="x", padx=18, pady=(8, 18))
        no_wheel(self.mic_slider)

        mute_box = ctk.CTkFrame(page, fg_color=PANEL, corner_radius=14)
        mute_box.grid(row=2, column=0, sticky="ew", pady=(14, 0))
        self.mic_switch = ctk.CTkSwitch(mute_box, text="Mute microphone", progress_color="#ff5c5c",
                                        font=ctk.CTkFont(size=13, weight="bold"),
                                        command=self.on_mic_mute)
        self.mic_switch.pack(anchor="w", padx=18, pady=(16, 4))
        self.mic_hint = ctk.CTkLabel(
            mute_box, text="Shortcut: Ctrl + Alt + M mutes or unmutes from any game or app, "
                           "and a notification confirms it.\n"
                           "It acts on Windows' default recording device and on the one chat apps use.",
            font=ctk.CTkFont(size=12), text_color=MUTED, justify="left")
        self.mic_hint.pack(anchor="w", padx=18, pady=(0, 16))

    def on_mic_volume(self, value):
        self.mic_label.configure(text="Microphone level  %d%%" % round(value))
        self.audio.set_mic_volume(value / 100.0)

    def on_mic_mute(self):
        self.audio.set_mic_mute(bool(self.mic_switch.get()))

    def toggle_mic(self, announce=False):
        muted = self.audio.get_mic_mute()
        if muted is None:
            return
        self.audio.set_mic_mute(not muted)
        self._refresh_system_state(reschedule=False)
        if announce and self.tray is not None:     # the window may be hidden: say what really happened
            now = self.audio.get_mic_mute()
            if now is None or now == muted:
                message = "Could not change the microphone."
            else:
                message = "Microphone muted" if now else "Microphone is on"
            try:
                self.tray.notify(message, APP_NAME)
            except Exception:
                pass

    # -- devices page ------------------------------------------------------
    def _build_devices_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(page, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(4, 10))
        ctk.CTkLabel(head, text="Output devices", font=ctk.CTkFont(size=22, weight="bold"),
                     text_color=TEXT).pack(side="left")
        ctk.CTkButton(head, text="Refresh", width=86, height=28, fg_color=PANEL_2,
                      hover_color="#2a2e37", command=self.refresh_devices).pack(side="right")
        self.device_list = ctk.CTkScrollableFrame(page, fg_color=PANEL, corner_radius=14)
        self.device_list.grid(row=1, column=0, sticky="nsew")
        self.device_list.grid_columnconfigure(0, weight=1)

        closing = ctk.CTkFrame(page, fg_color=PANEL, corner_radius=14)
        closing.grid(row=2, column=0, sticky="ew", pady=(14, 0))
        closing.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(closing, text="When you close the app with a mode on",
                     font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT,
                     anchor="w").grid(row=0, column=0, sticky="w", padx=18, pady=(14, 0))
        self.close_choice = ctk.CTkSegmentedButton(
            closing, values=list(CLOSE_CHOICES.values()), command=self.on_close_choice,
            selected_color=ACCENT, selected_hover_color=ACCENT_DARK, unselected_color=PANEL_2,
            text_color=TEXT, height=30)
        self.close_choice.grid(row=1, column=0, sticky="w", padx=18, pady=(8, 4))
        ctk.CTkLabel(closing, text="Original sound: the headset sounds as it came while the app is closed, "
                                   "and your mode comes back when you open it.",
                     font=ctk.CTkFont(size=11), text_color=MUTED, anchor="w", justify="left",
                     wraplength=520).grid(row=2, column=0, sticky="w", padx=18, pady=(2, 14))
        self._show_close_choice()

    def _show_close_choice(self):
        self.close_choice.set(CLOSE_CHOICES[self.settings.data.get("on_close", "ask")])

    def on_close_choice(self, label):
        for value, words in CLOSE_CHOICES.items():
            if words == label:
                self.settings.data["on_close"] = value
                self.settings.save()

    def refresh_devices(self):
        for child in self.device_list.winfo_children():
            child.destroy()
        devices = self.audio.list_outputs()
        if not devices:
            ctk.CTkLabel(self.device_list, text="No playback devices found.",
                         text_color=MUTED).grid(row=0, column=0, sticky="w", padx=14, pady=14)
            return
        for row, (dev_id, name, is_default) in enumerate(devices):
            line = ctk.CTkFrame(self.device_list, fg_color=PANEL_2, corner_radius=10)
            line.grid(row=row, column=0, sticky="ew", padx=8, pady=5)
            line.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(line, text=name, font=ctk.CTkFont(size=13, weight="bold"),
                         text_color=ACCENT if is_default else TEXT,
                         anchor="w").grid(row=0, column=0, sticky="w", padx=14, pady=12)
            if is_default:
                ctk.CTkLabel(line, text="In use", text_color=GOOD,
                             font=ctk.CTkFont(size=12, weight="bold")).grid(row=0, column=1, padx=16)
            else:
                ctk.CTkButton(line, text="Use this", width=86, height=28, fg_color=ACCENT,
                              hover_color=ACCENT_DARK, text_color="#00121a",
                              command=lambda d=dev_id: self.use_device(d)).grid(row=0, column=1, padx=12)

    def use_device(self, dev_id):
        self.audio.set_default_output(dev_id)
        self.after(300, self.refresh_devices)
        self.after(300, lambda: self._refresh_system_state(reschedule=False))

    # -- headset page ------------------------------------------------------
    def _build_headset_page(self, page):
        page.grid_columnconfigure(1, weight=1)
        page.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(page, text="Headset", font=ctk.CTkFont(size=22, weight="bold"),
                     text_color=TEXT).grid(row=0, column=0, columnspan=2, sticky="w", pady=(4, 10))

        # left: the headset picture
        left = ctk.CTkFrame(page, fg_color=PANEL, corner_radius=14)
        left.grid(row=1, column=0, sticky="ns", padx=(0, 14))
        self.big_pic = ctk.CTkLabel(left, text="")
        self.big_pic.pack(padx=20, pady=(18, 6))
        ctk.CTkButton(left, text="Choose another picture...", height=32, fg_color=ACCENT,
                      hover_color=ACCENT_DARK, text_color="#00121a",
                      command=self.choose_picture).pack(fill="x", padx=24, pady=(4, 6))
        ctk.CTkButton(left, text="Back to the original picture", height=32, fg_color=PANEL_2,
                      hover_color="#2a2e37", command=self.clear_picture).pack(fill="x", padx=24, pady=(0, 12))

        # what the light on the headset means (from Logitech's support page), handy when the app
        # cannot read the level because the headset is off
        legend = ctk.CTkFrame(left, fg_color=PANEL_2, corner_radius=10)
        legend.pack(fill="x", padx=24, pady=(0, 18))
        ctk.CTkLabel(legend, text="Light on the headset at switch-on",
                     font=ctk.CTkFont(size=12, weight="bold")).pack(anchor="w", padx=12, pady=(8, 2))
        for colour, meaning in (("#f2f4f7", "White: battery above 30%"),
                                ("#ff5c5c", "Red: 16 to 30%"),
                                ("#ff5c5c", "Blinking red: 15% or less")):
            line = ctk.CTkFrame(legend, fg_color="transparent")
            line.pack(anchor="w", padx=12, pady=0)
            ctk.CTkFrame(line, width=10, height=10, corner_radius=5, fg_color=colour).pack(side="left", padx=(0, 8))
            ctk.CTkLabel(line, text=meaning, font=ctk.CTkFont(size=11), text_color=MUTED,
                         height=20).pack(side="left")
        ctk.CTkFrame(legend, fg_color="transparent", height=6).pack()

        right = ctk.CTkFrame(page, fg_color="transparent")
        right.grid(row=1, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)

        # right, top: battery
        card = ctk.CTkFrame(right, fg_color=PANEL, corner_radius=14)
        card.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        card.grid_columnconfigure(2, weight=1)
        ctk.CTkLabel(card, text="Battery", font=ctk.CTkFont(size=16, weight="bold")
                     ).grid(row=0, column=0, columnspan=2, sticky="w", padx=20, pady=(14, 4))
        self.batt_diag = ctk.CTkButton(card, text="Diagnostics", width=96, height=28, fg_color=PANEL_2,
                                       hover_color="#2a2e37", command=self.save_battery_diagnostics)
        self.batt_diag.grid(row=0, column=2, sticky="e", pady=(14, 4))
        ctk.CTkButton(card, text="Refresh", width=80, height=28, fg_color=PANEL_2, hover_color="#2a2e37",
                      command=self.refresh_battery).grid(row=0, column=3, sticky="e", padx=(8, 16), pady=(14, 4))
        self.big_batt_icon = ctk.CTkLabel(card, text="")
        self.big_batt_icon.grid(row=1, column=0, padx=(20, 12), pady=(4, 2))
        self.big_batt_pct = ctk.CTkLabel(card, text="--", font=ctk.CTkFont(size=30, weight="bold"),
                                         text_color=MUTED)
        self.big_batt_pct.grid(row=1, column=1, sticky="w", padx=(0, 16))
        self.big_batt_text = ctk.CTkLabel(card, text="", font=ctk.CTkFont(size=13, weight="bold"),
                                          text_color=TEXT, anchor="w", justify="left", wraplength=250)
        self.big_batt_text.grid(row=1, column=2, columnspan=2, sticky="w", padx=(0, 16))
        self.big_batt_source = ctk.CTkLabel(card, text="", font=ctk.CTkFont(size=11), text_color=MUTED,
                                            anchor="w", justify="left", wraplength=380)
        self.big_batt_source.grid(row=2, column=0, columnspan=4, sticky="w", padx=20, pady=(2, 0))
        self.batt_notify = ctk.CTkSwitch(card, text="Tell me when the battery is low or fully charged",
                                         progress_color=ACCENT, font=ctk.CTkFont(size=12),
                                         command=self.on_battery_notify)
        self.batt_notify.grid(row=3, column=0, columnspan=4, sticky="w", padx=20, pady=(6, 2))
        if self.settings.data.get("battery_notify", True):
            self.batt_notify.select()
        ctk.CTkLabel(card, text="The headset does not say when it is charging. The app spots it from the jump in "
                                "the level when the cable goes in, or from a steady climb. While charging, the "
                                "headset's number reads higher than the battery really is. Times are estimates.",
                     font=ctk.CTkFont(size=11), text_color=MUTED, justify="left", anchor="w",
                     wraplength=380).grid(row=4, column=0, columnspan=4, sticky="w", padx=20, pady=(2, 14))

        # right, bottom: specifications
        specs = ctk.CTkFrame(right, fg_color=PANEL, corner_radius=14)
        specs.grid(row=1, column=0, sticky="nsew")
        specs.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(specs, text="Specifications", font=ctk.CTkFont(size=16, weight="bold")
                     ).grid(row=0, column=0, sticky="w", padx=20, pady=(14, 4))
        ctk.CTkButton(specs, text="Logitech product page", height=28, width=170, fg_color=PANEL_2,
                      hover_color="#2a2e37", command=lambda: webbrowser.open(PRODUCT_URL)
                      ).grid(row=0, column=1, sticky="e", padx=16, pady=(14, 4))
        for row, (key, value) in enumerate(SPECS, start=1):
            ctk.CTkLabel(specs, text=key, font=ctk.CTkFont(size=13), text_color=MUTED,
                         anchor="nw").grid(row=row, column=0, sticky="nw", padx=(20, 24), pady=3)
            ctk.CTkLabel(specs, text=value, font=ctk.CTkFont(size=13, weight="bold"), text_color=TEXT,
                         anchor="w", justify="left").grid(row=row, column=1, sticky="w", pady=3)

    def refresh_pictures(self):
        """Show the headset picture in the left panel and on the Headset page."""
        try:
            self._side_img = ctk.CTkImage(load_headset_image(128), size=(128, 128))
            self.side_pic.configure(image=self._side_img)
            if self.big_pic is not None:
                self._big_img = ctk.CTkImage(load_headset_image(250), size=(250, 250))
                self.big_pic.configure(image=self._big_img)
        except Exception:
            pass

    def _remove_chosen_picture(self):
        for ext in PICTURE_TYPES:
            path = os.path.join(settings_dir(), "headset_picture" + ext)
            if os.path.isfile(path):
                try:
                    os.remove(path)
                except OSError:
                    pass

    def choose_picture(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="Choose a headset picture",
            filetypes=[("Pictures", " ".join("*" + e for e in PICTURE_TYPES)), ("All files", "*.*")])
        if path:
            self.set_picture(path)

    def set_picture(self, path):
        ext = os.path.splitext(path)[1].lower()
        if ext not in PICTURE_TYPES:
            return
        self._remove_chosen_picture()
        try:
            shutil.copyfile(path, os.path.join(settings_dir(), "headset_picture" + ext))
        except Exception:
            return
        self.refresh_pictures()

    def clear_picture(self):
        self._remove_chosen_picture()
        self.refresh_pictures()

    # -- battery -----------------------------------------------------------
    @staticmethod
    def battery_log_path():
        return os.path.join(settings_dir(), "battery_log.csv")

    def _log_battery(self, reading):
        """Keep a short history of readings. It shows how the headset reports its level while charging."""
        try:
            path = self.battery_log_path()
            if os.path.exists(path) and os.path.getsize(path) > 300000:     # about a week: keep the newer half
                with open(path, "r", encoding="utf-8", errors="replace") as handle:
                    rows = handle.readlines()
                with open(path, "w", encoding="utf-8") as handle:
                    handle.writelines(rows[:1] + rows[len(rows) // 2:])      # keep the header line
            fresh = not os.path.exists(path)
            with open(path, "a", encoding="utf-8") as handle:
                if fresh:
                    handle.write("time,status,percent,source,app shows\n")
                shows = "full" if self.tracker.full else ("charging" if self.tracker.charging else "")
                handle.write("%s,%s,%s,%s,%s\n" % (
                    time.strftime("%Y-%m-%d %H:%M:%S"), reading.get("status", ""),
                    "" if reading.get("percent") is None else reading.get("percent"),
                    (reading.get("source") or "") + (" (remembered)" if reading.get("repeat") else ""),
                    shows if reading.get("status") == "ok" else ""))
        except Exception:
            pass

    def on_battery(self, reading):
        """A new reading arrived from the background battery checker."""
        if self.tracker is None:
            return
        self.last_reading = reading
        if reading.get("status") == "ok" and reading.get("percent") is not None:
            # A remembered Bluetooth value ("repeat") is shown, but the tracker does not count it again.
            if self.tracker.add(time.monotonic(), reading["percent"], reading.get("source"),
                                repeat=bool(reading.get("repeat"))):
                self._battery_time = time.strftime("%H:%M")
                self._battery_stamp = time.time()
            self._log_battery(reading)
            self._render_battery()
            self._battery_notifications()
        else:
            # Keep the history: one missed answer must not make the app forget that it is charging.
            # (The tracker starts afresh by itself after five minutes without a reading.)
            self._log_battery(reading)
            self._render_battery()

    def _render_battery(self):
        if battery is None or self.tracker is None:
            self.side_batt_text.configure(text="Battery file missing")
            self.big_batt_text.configure(text="g321_battery.py is missing from the app folder.")
            return
        view = battery.describe(self.last_reading, self.tracker)
        key = (view["percent"], view["charging"])
        if key != self._batt_icon_key:
            self._batt_icon_key = key
            try:
                self._batt_small = ctk.CTkImage(
                    battery.battery_icon(view["percent"], view["charging"], 88, 44), size=(40, 20))
                self._batt_big = ctk.CTkImage(
                    battery.battery_icon(view["percent"], view["charging"], 176, 88), size=(80, 40))
                self.side_batt_icon.configure(image=self._batt_small)
                self.big_batt_icon.configure(image=self._batt_big)
            except Exception:
                pass
        colour = TEXT if view["known"] else MUTED
        self.side_batt_pct.configure(text=view["headline"], text_color=colour)
        self.side_batt_text.configure(text=view["short"])
        self.big_batt_pct.configure(text=view["headline"], text_color=colour)
        self.big_batt_text.configure(text=view["long"])
        note = ""
        if view["known"]:
            note = "Read through the %s  -  updated %s" % (view["source"], self._battery_time)
        elif (self.last_reading or {}).get("status") == "off":
            # Logitech's setup guide: the G321 switches itself off after 30 minutes without sound.
            note = "The G321 turns itself off after 30 minutes without sound."
            if self.tracker.percent is not None and self._battery_stamp:
                when = time.strftime("%H:%M" if time.time() - self._battery_stamp < 12 * 3600
                                     else "%d %b %H:%M", time.localtime(self._battery_stamp))
                note = "Last reading %d%% at %s  -  it turns itself off after 30 min without sound" % (
                    self.tracker.percent, when)
        self.big_batt_source.configure(text=note)
        if self.tray is not None:
            try:
                self.tray.title = ("%s - battery %s" % (APP_NAME, view["headline"])
                                   if view["known"] else APP_NAME)
            except Exception:
                pass

    def _battery_notifications(self):
        tracker = self.tracker
        if tracker is None or tracker.percent is None:
            return
        if tracker.percent >= 25:
            self._notified_low = False
        if not tracker.full:
            self._notified_full = False
        if self.tray is None or not self.settings.data.get("battery_notify", True):
            return
        try:
            if tracker.full and not self._notified_full:
                self._notified_full = True
                self.tray.notify("Your G321 is fully charged.", APP_NAME)
            elif not tracker.charging and tracker.percent <= 15 and not self._notified_low:
                self._notified_low = True
                self.tray.notify("G321 battery is low (%d%%). Time to charge." % tracker.percent, APP_NAME)
        except Exception:
            pass

    def on_battery_notify(self):
        self.settings.data["battery_notify"] = bool(self.batt_notify.get())
        self.settings.save()

    def refresh_battery(self):
        if self.monitor is not None:
            self.monitor.refresh()

    def _diagnostic_summary(self):
        """Quick, read-only facts about this PC for the test report. Runs on the main thread,
        because Windows' audio interface may only be used from the thread that set it up."""
        lines = ["", "--- Program ---",
                 "App file: %s" % os.path.abspath(__file__),
                 "Python %s at %s" % (sys.version.split()[0], sys.executable)]
        try:
            from importlib import metadata
            for name in ("customtkinter", "pycaw", "comtypes", "pystray", "pillow", "hidapi"):
                try:
                    lines.append("  %-14s %s" % (name, metadata.version(name)))
                except Exception:
                    lines.append("  %-14s not installed" % name)
        except Exception:
            pass
        lines += ["", "--- Sound devices ---",
                  "Windows audio control: %s" % ("ok" if self.audio.available else "NOT AVAILABLE")]
        outputs = self.audio.list_outputs()
        for _dev_id, name, is_default in outputs:
            lines.append("  %s %s" % ("[in use]" if is_default else "        ", name))
        if not outputs:
            lines.append("  (no playback devices could be listed)")
        volume, muted = self.audio.get_volume(), self.audio.get_mic_mute()
        lines.append("Volume %s | microphone muted: %s" % (
            "unknown" if volume is None else "%d%%" % round(volume * 100), "unknown" if muted is None else muted))
        lines += ["", "--- Equalizer APO ---", "Config folder: %s" % (self.apo.config_dir or "not found"),
                  "Sound modes on: %s" % self.apo.active]
        if self.apo.installed:
            try:
                config = self.apo._read_bytes(self.apo._config())
                lines.append("config.txt: %s" % ("missing" if config is None else "%d bytes, only the app's line: %s"
                                                  % (len(config), self.apo._only_preset(config))))
                lines.append("Backup of your own settings kept: %s" % os.path.isfile(self.apo._backup()))
                preset = self.apo._read_bytes(os.path.join(self.apo.config_dir, self.apo.PRESET_FILE))
                lines.append("The app's preset file:")
                lines += ["  " + line for line in (preset or b"(missing)").decode("utf-8", "replace").splitlines()]
            except Exception as exc:
                lines.append("Could not read the config folder: %s" % exc)
        data = self.settings.data
        lines += ["", "--- App settings ---", "Mode %s, equalizer %s, boost %+.1f dB, edited modes: %s" % (
            data.get("mode"), "on" if data.get("eq_enabled") else "off", float(data.get("boost", 0)),
            ", ".join(sorted(data.get("custom", {}))) or "none"),
            "On closing: %s" % CLOSE_CHOICES.get(data.get("on_close"), "Ask me")]
        try:
            with open(self.battery_log_path(), "r", encoding="utf-8", errors="replace") as handle:
                rows = handle.read().splitlines()
            header, rows = rows[:1], rows[1:]
            lines += ["", "--- Battery readings, newest last (up to the last 240) ---"] + header + rows[-240:]
        except FileNotFoundError:
            lines += ["", "Battery readings: none recorded yet"]
        except Exception:
            pass
        try:
            with open(error_log_path(), "r", encoding="utf-8", errors="replace") as handle:
                tail = handle.read().splitlines()[-40:]
            lines += ["", "--- Last lines of error.log ---"] + tail
        except FileNotFoundError:
            lines += ["", "error.log: none (no errors recorded)"]
        except Exception:
            pass
        return "\n".join(lines) + "\n"

    def save_battery_diagnostics(self):
        """Write a test report (battery, sound devices, Equalizer APO, errors) and open it.

        A copy goes next to the app as "G321 diagnostics.txt", where it is easy to find and send.
        """
        if battery is None:
            return
        self.batt_diag.configure(state="disabled", text="Working...")
        try:
            extra = self._diagnostic_summary()
        except Exception:
            extra = "\n(Could not collect the program details)\n" + traceback.format_exc()

        def work():
            try:
                text = battery.BatteryReader().diagnostics() + extra
            except Exception:
                text = "Battery check failed:\n" + traceback.format_exc() + extra
            written = []
            for path in (os.path.join(settings_dir(), "battery_diagnostics.txt"),
                         os.path.join(os.path.dirname(os.path.abspath(__file__)), "G321 diagnostics.txt")):
                try:
                    with open(path, "w", encoding="utf-8") as handle:
                        handle.write(text)
                    written.append(path)
                except Exception:
                    pass
            self.events.put(("diagnostics", written[-1] if written else None))

        threading.Thread(target=work, daemon=True).start()

    # -- system state / tray / events --------------------------------------
    def _refresh_system_state(self, reschedule=True):
        volume = self.audio.get_volume()
        if volume is not None:
            self.vol_slider.set(volume * 100)
            self.vol_label.configure(text="Volume  %d%%" % round(volume * 100))
        mic = self.audio.get_mic_volume()
        if mic is not None:
            self.mic_slider.set(mic * 100)
            self.mic_label.configure(text="Microphone level  %d%%" % round(mic * 100))
        muted = self.audio.get_mic_mute()
        if muted is not None:
            (self.mic_switch.select if muted else self.mic_switch.deselect)()
        if reschedule:
            self.after(3000, self._refresh_system_state)

    def report_callback_exception(self, exc, val, tb):
        """Tk calls this for any error inside a button or timer. Keep a record; the app has no console."""
        log_error("".join(traceback.format_exception(exc, val, tb)))

    def _handle_event(self, kind, value):
        if kind == "toggle_mic":
            self.toggle_mic(announce=bool(value))
        elif kind == "mode":
            self._asked_this_close = False
            self.select_mode(value)
        elif kind == "shortcut_taken":
            self.mic_hint.configure(text="The Ctrl + Alt + M shortcut is not available: another program is "
                                         "already using it.\nThe switch above still works. It acts on Windows' "
                                         "default recording device and on the one chat apps use.")
        elif kind == "battery":
            self.on_battery(value)
        elif kind == "diagnostics":
            self.batt_diag.configure(state="normal", text="Diagnostics")
            if value:
                try:
                    os.startfile(value)
                except Exception:
                    pass
        elif kind == "show":
            self.show_window()
        elif kind == "quit":
            self.request_quit()

    def _poll(self):
        """Handle messages from the tray, the shortcut and the battery reader. One bad message must not stop it."""
        try:
            for _ in range(50):
                try:
                    kind, value = self.events.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle_event(kind, value)
                except Exception:
                    log_error(traceback.format_exc())
                if self._closing:
                    return
        finally:
            if not self._closing:
                try:
                    self.after(200, self._poll)
                except Exception:
                    pass

    def _tray_menu(self):
        import pystray
        items = [pystray.MenuItem("Open " + APP_NAME, lambda: self.events.put(("show", None)), default=True),
                 pystray.Menu.SEPARATOR]
        for name in MODES:
            items.append(pystray.MenuItem(
                name, (lambda n: lambda: self.events.put(("mode", n)))(name),
                checked=(lambda n: lambda item: self.settings.data["mode"] == n)(name), radio=True))
        items += [pystray.Menu.SEPARATOR,
                  pystray.MenuItem("Mute / unmute microphone", lambda: self.events.put(("toggle_mic", "tray"))),
                  pystray.MenuItem("Quit", lambda: self.events.put(("quit", None)))]
        return pystray.Menu(*items)

    def _start_tray(self):
        if not IS_WIN:
            return
        try:
            import pystray
            from PIL import Image, ImageDraw
            try:
                image = Image.open(ICON_FILE).convert("RGBA").resize((64, 64), Image.LANCZOS)
            except Exception:                      # icon file missing: a simple drawn one instead
                image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
                draw = ImageDraw.Draw(image)
                draw.ellipse((2, 2, 62, 62), fill=(14, 15, 18, 255), outline=(0, 184, 252, 255), width=4)
                draw.arc((16, 14, 48, 50), 180, 360, fill=(0, 184, 252, 255), width=5)
                draw.rounded_rectangle((12, 30, 22, 48), 3, fill=(0, 184, 252, 255))
                draw.rounded_rectangle((42, 30, 52, 48), 3, fill=(0, 184, 252, 255))
            self.tray = pystray.Icon("g321studio", image, APP_NAME, self._tray_menu())
            self.tray.run_detached()
        except Exception:
            self.tray = None

    def _refresh_tray_menu(self):
        if self.tray is not None:
            try:
                self.tray.update_menu()
            except Exception:
                pass

    def show_window(self):
        self._asked_this_close = False
        if self._original_while_closed:            # it was closed with "Original sound": bring the mode back
            self.apply_now()
        self.deiconify()
        self.lift()
        self.focus_force()

    def on_close(self):
        """The window's X button or Alt+F4: the app keeps running in the tray (or quits if there is no tray)."""
        self._ask_about_sound(self.withdraw if self.tray is not None else self.quit_app)

    def request_quit(self):
        """Quit from the tray menu."""
        self._ask_about_sound(self.quit_app)

    def _sound_is_changed(self):
        """True while the app's preset changes the sound: a mode, edited sliders or the loudness boost."""
        if self._original_while_closed or not (self.apo.installed and self.apo.active):
            return False
        if float(self.settings.data.get("boost", 0)) > 0:
            return True
        return bool(self.settings.data["eq_enabled"]) and any(abs(g) > 1e-9 for g in self.current_gains())

    def _ask_about_sound(self, then):
        """Before closing: keep the mode's sound, or give the headset its original sound until the app opens again."""
        if self._close_dialog is not None:
            try:
                self._close_dialog.lift()
                return
            except Exception:
                self._close_dialog = None
        if self._asked_this_close or not self._sound_is_changed():
            then()
            return
        choice = self.settings.data.get("on_close", "ask")
        if choice == "keep":
            then()
        elif choice == "original":
            self._original_sound_while_closed()
            then()
        else:
            self._show_close_dialog(then)

    def _original_sound_while_closed(self):
        """Flat preset (no filters, no boost): Equalizer APO passes the sound through unchanged.
        The mode itself stays chosen and is written again when the window is opened."""
        if self._apply_job is not None:
            self.after_cancel(self._apply_job)
            self._apply_job = None
        if float(self.settings.data.get("boost", 0)) > 0:
            self._set_boost(0.0)                   # never comes back louder than it went
        self.settings.save()
        ok, message = self.apo.write_preset([0.0] * len(BANDS), True, 0.0)
        if ok:
            self._original_while_closed = True
        else:
            log_error("Could not switch to the original sound: %s" % message)

    def _show_close_dialog(self, then):
        mode = self.settings.data["mode"]
        what = "the loudness boost" if mode == "Default" else "the %s sound" % mode
        dialog = ctk.CTkToplevel(self)
        self._close_dialog = dialog
        dialog.title(APP_NAME)
        dialog.configure(fg_color=PANEL)
        dialog.resizable(False, False)
        if self.winfo_viewable():
            dialog.transient(self)
        dialog.attributes("-topmost", True)
        remember = ctk.BooleanVar(value=False)
        done = {"answered": False}

        def answer(value):
            if done["answered"]:
                return
            done["answered"] = True
            try:
                dialog.grab_release()
            except Exception:
                pass
            dialog.destroy()
            self._close_dialog = None
            if value is None:                      # closed the question: stay open, change nothing
                return
            if remember.get():
                self.settings.data["on_close"] = value
                self.settings.save()
                self._show_close_choice()
            if value == "original":
                self._original_sound_while_closed()
            self._asked_this_close = True
            then()

        ctk.CTkLabel(dialog, text="Keep %s after closing?" % what, font=ctk.CTkFont(size=16, weight="bold"),
                     text_color=TEXT, anchor="w").pack(fill="x", padx=22, pady=(20, 6))
        ctk.CTkLabel(dialog, text="Equalizer APO keeps changing the sound while this app is closed.\n"
                                  "Original sound: the headset sounds as it came. Your %s mode comes back "
                                  "when you open the app again." % mode,
                     font=ctk.CTkFont(size=12), text_color=MUTED, justify="left", anchor="w",
                     wraplength=380).pack(fill="x", padx=22)
        ctk.CTkCheckBox(dialog, text="Don't ask again (you can change it on the Devices page)",
                        variable=remember, font=ctk.CTkFont(size=12), checkbox_width=18, checkbox_height=18,
                        fg_color=ACCENT, hover_color=ACCENT_DARK).pack(anchor="w", padx=22, pady=(14, 4))
        row = ctk.CTkFrame(dialog, fg_color="transparent")
        row.pack(fill="x", padx=22, pady=(10, 20))
        ctk.CTkButton(row, text="Keep %s" % ("boost" if mode == "Default" else mode), width=150, height=34,
                      fg_color=ACCENT, hover_color=ACCENT_DARK, text_color="#00121a",
                      command=lambda: answer("keep")).pack(side="right")
        ctk.CTkButton(row, text="Original sound", width=150, height=34, fg_color=PANEL_2,
                      hover_color="#2a2e37", command=lambda: answer("original")).pack(side="right", padx=(0, 10))
        dialog.protocol("WM_DELETE_WINDOW", lambda: answer(None))
        dialog.bind("<Escape>", lambda _e: answer(None))
        dialog.after(120 * 1000, lambda: answer("keep"))   # nobody there (Windows shutting down): change nothing
        dialog.update_idletasks()
        width, height = dialog.winfo_reqwidth(), dialog.winfo_reqheight()
        if self.winfo_viewable():
            x = self.winfo_rootx() + (self.winfo_width() - width) // 2
            y = self.winfo_rooty() + (self.winfo_height() - height) // 3
        else:
            x = (dialog.winfo_screenwidth() - width) // 2
            y = (dialog.winfo_screenheight() - height) // 3
        dialog.geometry("+%d+%d" % (max(0, x), max(0, y)))
        dialog.lift()
        try:
            dialog.focus_force()
            dialog.grab_set()
        except Exception:
            pass

    def quit_app(self):
        self._closing = True
        self.settings.save()
        if self.monitor is not None:
            self.monitor.stop()
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.destroy()


def main():
    events = queue.Queue()
    if not claim_single_instance(events):
        return                                     # already running: that copy shows its window instead
    if IS_WIN:
        try:                                       # own taskbar entry, so it shows the app's icon, not Python's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("G321SoundStudio.App")
        except Exception:
            pass
    try:
        app = App(events=events)
    except Exception:
        log_error(traceback.format_exc())
        message_box("G321 Sound Studio could not start.\n\nThe details were saved in:\n%s" % error_log_path())
        os._exit(1)                                # make sure no half-started helper keeps the program alive
    app.mainloop()


if __name__ == "__main__":
    main()
