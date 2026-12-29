"""User-scope launcher and reversible installer for Codex Leap."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PYTHON = "/usr/bin/python3"
UNIT = "codex-leap.service"
LEGACY = "codex-side-reader.service"
APP = Path("/usr/lib/chatgpt/ChatGPT")
VERSION = "0.1.0"
SUPPORT = "https://github.com/JMtomorro/codex-leap#compatibility"


class Refuse(RuntimeError):
    """An operation would be inappropriate for this session or installation."""


def ctl(*args):
    result = subprocess.run(
        ["/usr/bin/systemctl", "--user", *args],
        text=True,
        stdout=subprocess.PIPE,
        timeout=20,
        check=True,
    )
    return result.stdout.strip()


def unit_info(name):
    result = ctl(
        "show", name, "--property=LoadState,ActiveState,UnitFileState,FragmentPath"
    )
    info = dict(line.split("=", 1) for line in result.splitlines() if "=" in line)
    if not info.get("ActiveState") or not info.get("LoadState"):
        raise Refuse("Could not query the systemd user manager.")
    return info


def running(info):
    return info["ActiveState"] not in ("inactive", "failed")


def check_desktop():
    """Check prerequisites without starting a watcher or changing settings."""
    errors = []
    if sys.version_info < (3, 11):
        errors.append("Use the system Python 3.11 or newer.")
    if not APP.is_file() or not os.access(APP, os.X_OK):
        errors.append(f"Unsupported installation. Expected {APP}.")
    if not os.environ.get("XDG_RUNTIME_DIR") or not os.environ.get(
        "DBUS_SESSION_BUS_ADDRESS"
    ):
        errors.append("Run in a local graphical user session with D-Bus.")
    if not os.environ.get("DISPLAY"):
        errors.append("No X display. The desktop app needs XWayland or X11.")
    try:
        import cairo  # noqa: F401
        import dbus
        from Xlib import display, error
    except ImportError as exc:
        errors.append(
            f"Missing Python dependency ({exc.name}). See the package list in README."
        )
    else:
        if os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            try:
                bus = dbus.SessionBus()
                for name in ("org.gnome.ScreenSaver", "org.a11y.Bus"):
                    if not bus.name_has_owner(name):
                        errors.append(f"Session service unavailable: {name}")
            except dbus.DBusException:
                errors.append("Could not reach the D-Bus session.")
        if os.environ.get("DISPLAY"):
            try:
                conn = display.Display()
                try:
                    if not conn.has_extension("SHAPE"):
                        errors.append("The X display does not support SHAPE.")
                finally:
                    conn.close()
            except (
                OSError,
                ValueError,
                error.XError,
                error.DisplayError,
                error.ConnectionClosedError,
                error.XauthError,
                error.XNoAuthError,
            ) as exc:
                errors.append(f"Cannot open the X display ({type(exc).__name__}).")
    if errors:
        raise Refuse("\n".join(errors) + "\n" + SUPPORT)
    print("Desktop prerequisites OK. Focus Codex and use 'probe' to check the UI.")


def payload():
    return {
        "reader.py": (HERE / "reader.py").read_bytes(),
        "side_arrow.py": (HERE / "side_arrow.py").read_bytes(),
        UNIT: (HERE.parent / "assets" / UNIT).read_bytes(),
    }


def receipt(files):
    return (
        json.dumps(
            {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
            sort_keys=True,
        ).encode()
        + b"\n"
    )


def write_atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


class Install:
    def __init__(self):
        home = Path.home()
        config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        if not config.is_absolute() or not home.is_absolute():
            raise Refuse("Use absolute HOME and XDG_CONFIG_HOME paths.")
        self.root = home / ".local/lib/codex-leap"
        self.unit = config / "systemd/user" / UNIT
        self.record = self.root / "installed.json"
        self.files = {
            "reader.py": self.root / "reader.py",
            "side_arrow.py": self.root / "side_arrow.py",
            UNIT: self.unit,
        }

    def inspect(self, info):
        if self.root.is_symlink() or self.unit.is_symlink():
            raise Refuse("Refusing to manage a symlinked installation.")
        if (
            info.get("FragmentPath")
            and Path(info["FragmentPath"]).resolve() != self.unit.resolve()
        ):
            raise Refuse("Another service already owns this unit name.")
        if not self.root.exists() and not self.unit.exists():
            if info["LoadState"] != "not-found" or running(info):
                raise Refuse(
                    "Unexpected unit state. Check systemctl --user status " + UNIT
                )
            return None
        for path in (*self.files.values(), self.record):
            if (
                path.is_symlink()
                or not path.is_file()
                or path.stat().st_uid != os.getuid()
            ):
                raise Refuse("Unmanaged or incomplete installation. No files changed.")
        current = {name: path.read_bytes() for name, path in self.files.items()}
        if receipt(current) != self.record.read_bytes():
            raise Refuse(
                "Installed files were edited. Save and reconcile those changes first."
            )
        return current

    def write(self, files):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.unit.parent.mkdir(parents=True, exist_ok=True)
        for name, path in self.files.items():
            write_atomic(path, files[name])
        write_atomic(self.record, receipt(files))

    def remove_files(self):
        for path in (*self.files.values(), self.record):
            path.unlink(missing_ok=True)
        if self.root.exists() and not any(self.root.iterdir()):
            self.root.rmdir()
        elif self.root.exists():
            print("Kept unrelated files in the installation directory.")

    def install(self):
        check_desktop()
        legacy = unit_info(LEGACY)
        if running(legacy) or legacy.get("UnitFileState", "").startswith("enabled"):
            raise Refuse(f"Existing {LEGACY} is active or enabled. Left untouched.")
        info = unit_info(UNIT)
        previous = self.inspect(info)
        files = payload()
        enabled = info.get("UnitFileState") == "enabled"
        active = running(info)
        if previous == files and enabled and active:
            print("Codex Leap is already installed and running.")
            return
        try:
            self.write(files)
            ctl("daemon-reload")
            ctl("enable", UNIT)
            ctl("restart", UNIT)
            ctl("is-active", "--quiet", UNIT)
        except (OSError, subprocess.SubprocessError):
            print("Install failed. Restoring the previous state.", file=sys.stderr)
            # Restore the previous login and running states independently.
            for action, changed in (("stop", not active), ("disable", not enabled)):
                if changed:
                    try:
                        ctl(action, UNIT)
                    except (OSError, subprocess.SubprocessError):
                        print(
                            f"Could not {action} {UNIT}. Check user service status.",
                            file=sys.stderr,
                        )
            if previous is None:
                self.remove_files()
            else:
                self.write(previous)
            ctl("daemon-reload")
            if active:
                ctl("restart", UNIT)
            raise
        print(f"Codex Leap {VERSION} is active and enabled for this user.")

    def uninstall(self):
        if self.inspect(unit_info(UNIT)) is None:
            print("Codex Leap is not installed.")
            return
        ctl("disable", "--now", UNIT)
        self.remove_files()
        ctl("daemon-reload")
        print("Removed Codex Leap from this user account.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version="Codex Leap " + VERSION)
    parser.add_argument(
        "command", choices=("check", "probe", "run", "status", "install", "uninstall")
    )
    args = parser.parse_args()
    if os.geteuid() == 0:
        raise Refuse("Run as your desktop user, without sudo.")
    if args.command == "check":
        check_desktop()
    elif args.command == "status":
        for unit in (UNIT, LEGACY):
            info = unit_info(unit)
            print(
                unit,
                info["ActiveState"],
                info.get("UnitFileState") or info["LoadState"],
            )
    elif args.command in ("probe", "run"):
        check_desktop()
        if args.command == "run":
            for name in (LEGACY, UNIT):
                if running(unit_info(name)):
                    raise Refuse(f"{name} already running. No second reader started.")
        flag = "--apply" if args.command == "run" else "--probe"
        os.execv(PYTHON, [PYTHON, "-IBu", str(HERE / "reader.py"), flag])
    elif args.command == "install":
        Install().install()
    else:
        Install().uninstall()


if __name__ == "__main__":
    try:
        main()
    except (Refuse, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Codex Leap: {exc}")
