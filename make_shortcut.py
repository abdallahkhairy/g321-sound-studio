"""Creates the desktop shortcut for G321 Sound Studio.

Install.bat runs this with the same Python that will run the app. The folder names are handed to
PowerShell through environment variables, never pasted into a command line, so a user name with an
apostrophe, an ampersand or non-English letters cannot break it.
"""
import os
import subprocess
import sys


def main():
    folder = os.path.dirname(os.path.abspath(__file__))
    app = os.path.join(folder, "g321_studio.pyw")
    if not os.path.isfile(app):
        print("      g321_studio.pyw is not in this folder.")
        return 1
    icon = os.path.join(folder, "g321_studio.ico")
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.isfile(pythonw):
        pythonw = sys.executable                 # works too, but a black console window stays open
    script = (
        "$quote = [char]34;"
        "$link = Join-Path ([Environment]::GetFolderPath('Desktop')) 'G321 Sound Studio.lnk';"
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($link);"
        "$s.TargetPath = $env:G321_PYTHONW;"
        "$s.Arguments = $quote + $env:G321_APP + $quote;"
        "$s.WorkingDirectory = $env:G321_FOLDER;"
        "$s.Description = 'G321 Sound Studio';"
        "if ($env:G321_ICON) { $s.IconLocation = $env:G321_ICON + ',0' };"
        "$s.Save();"
        "if (Test-Path -LiteralPath $link) { exit 0 } else { exit 1 }"
    )
    env = dict(os.environ, G321_PYTHONW=pythonw, G321_APP=app, G321_FOLDER=folder,
               G321_ICON=icon if os.path.isfile(icon) else "")
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32",
                              "WindowsPowerShell", "v1.0", "powershell.exe")
    try:
        return subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script], env=env).returncode
    except Exception as exc:
        print("      %s" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
