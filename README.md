# G321 Sound Studio

A sound and battery app for the **Logitech G321 LIGHTSPEED** wireless headset on Windows. The G321 isn't supported by Logitech G HUB, so this app adds sound modes, an equalizer, a battery level and microphone controls.

> Unofficial. Not made by, endorsed by or affiliated with Logitech. Logitech, G321 and LIGHTSPEED are trademarks of Logitech.

![Sound modes](screenshots/sound.png)

| Headset and battery | Charging |
|---|---|
| ![Headset page](screenshots/headset-page.png) | ![Charging](screenshots/headset-charging.png) |
| **Microphone** | **Devices** |
| ![Microphone page](screenshots/microphone.png) | ![Devices page](screenshots/devices.png) |

<details>
<summary>First start: sound modes stay off until you click "Turn on"</summary>

![First start](screenshots/sound-off.png)
</details>

*Screenshots were taken on a test machine with simulated devices and battery levels.*

## What it does

- **Sound modes:** Default (original sound), Gaming, Movies, Music, YouTube and Bass Boost, plus a 10-band equalizer. Your changes to each mode are remembered, and "Reset mode" restores the original tuning.
- **Never louder by accident:** each mode turns the overall level down by as much as it raises any frequency, so the equalizer alone never makes the sound louder. This is checked at all common sample rates from 44.1 to 192 kHz. The optional loudness boost (up to +12 dB) only works while sound modes are on and starts at 0 every time you turn them on. Sliders ignore the mouse wheel.
- **Closing:** Equalizer APO keeps applying your mode while the app is closed. When you close the app with a mode on, it asks whether to keep that sound or switch to the original sound until you open it again (your mode then comes back). You can make it remember the answer, and change it on the Devices page.
- **Battery:** the level, an estimate of the time left, and tray notifications when it's low or full. It's read from the USB receiver, or from Windows when the headset is connected by Bluetooth.
- **Microphone:** level and mute, and **Ctrl + Alt + M** mutes or unmutes from any game.
- **Devices:** switch between the headset and your speakers in one click.
- **Your settings are safe:** the first "Turn on" saves Equalizer APO's current settings, and "Turn off" puts them back.
- **Diagnostics:** one button writes a report of what the app can see, which is useful for troubleshooting.

## Install

1. Download this repository (**Code → Download ZIP**) and extract it somewhere it can stay, for example Documents.
2. Double-click **Install.bat**. It installs Python 3.14 with winget if no suitable Python is found, installs the tested component versions and makes a desktop shortcut.
3. Install **[Equalizer APO](https://sourceforge.net/projects/equalizerapo/)**. In its Device Selector tick **only** the G321 headset under *Playback devices*, then restart the PC.
4. Open **G321 Sound Studio** and click **Turn on**.

Full instructions, including a short first-run check, are in [READ ME FIRST.txt](READ%20ME%20FIRST.txt).

## How the battery reading works

The app sends one fixed, read-only question to the G321's own receiver (USB `046D:0B39`, HID collection `FF00:0212`): the feature report `24 2B 00`. The receiver answers `27 2B 00 0B …` with the battery percentage in byte 14. It sends nothing else and never talks to any other device.

This request was documented by the open-source project [G321 Studio](https://github.com/gleyssonsc/g321-studio) (MIT) and [BatteryHub](https://github.com/ferloom/Wireless-Device-Battery-Monitor/pull/107). It has been confirmed on a real G321.

## Known limitations

- **Charging:** the headset doesn't report whether it is charging. On a real G321 the reported level jumps about 30 points within a minute of the cable going in (19 % → 52 %), then climbs about 0.75 points a minute. The app treats a rise of 12+ points within three minutes as "cable in" and an equally sudden drop as "cable out", with a slower steady-climb check as a fallback. While charging, the reported number is higher than the real charge.
- **Auto shutoff:** the G321 switches itself off after 30 minutes without sound. The battery can't be read while it is off; the app shows the last reading.
- **Not supported:** sidetone and firmware updates. Quit the app before running any Logitech firmware tool.
- **The battery level is G321-only.** Sound modes, the equalizer, volume and microphone controls work with any headset or speakers that Equalizer APO is installed on.

## Licence

[MIT](LICENSE)
