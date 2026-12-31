"""Optional 'start when I sign in' for the helper and the server programs. Nothing here is on unless the person ticks the box.
Windows: a per-user Run entry (no admin needed). Linux: a per-user autostart .desktop file. Only for the built programs, not for a script."""
import os, sys, pathlib

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

def supported():
    return bool(getattr(sys, "frozen", False)) and (os.name == "nt" or sys.platform.startswith("linux"))

def _desktop_file(name):
    base = os.environ.get("XDG_CONFIG_HOME") or str(pathlib.Path.home() / ".config")
    return pathlib.Path(base) / "autostart" / (name.lower().replace(" ", "-") + ".desktop")

def is_enabled(name):
    try:
        if os.name == "nt":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, name); return True
        return _desktop_file(name).exists()
    except OSError:
        return False

def set_enabled(name, on, args=""):
    """Turn start-at-sign-in on or off for the running program. Returns True if the setting now matches `on`."""
    exe = sys.executable
    try:
        if os.name == "nt":
            import winreg
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                if on: winreg.SetValueEx(k, name, 0, winreg.REG_SZ, f'"{exe}" {args}'.strip())
                else:
                    try: winreg.DeleteValue(k, name)
                    except FileNotFoundError: pass
        else:
            f = _desktop_file(name)
            if on:
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(f"[Desktop Entry]\nType=Application\nName={name}\nExec=\"{exe}\" {args}\nX-GNOME-Autostart-enabled=true\n")
            elif f.exists(): f.unlink()
    except OSError:
        return False
    return is_enabled(name) == bool(on)
