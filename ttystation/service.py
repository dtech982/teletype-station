"""Unattended running: start the station when the computer starts, restart it
if it stops, and keep the computer awake.

    ttystation service install     # start at login/boot from now on
    ttystation service status
    ttystation service restart     # e.g. after `ttystation update`
    ttystation service uninstall

The computer's own service manager starts `ttystation service run`, a small
supervisor that runs the station and restarts it after a crash or a lost
connection (for example the USB cable pulled out and plugged back in), with a
growing pause between tries. It also keeps the computer from going to sleep
while the station runs.

macOS: a LaunchAgent (runs while the station's user is logged in; turn on
automatic login for a kiosk). Linux and Raspberry Pi: a systemd user service.
Windows: a Task Scheduler task at logon.
"""

from __future__ import annotations

import ctypes
import logging
import os
import plistlib
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

from .update import RESTART_CODE, SUPERVISED

LABEL = "com.teletype-station"
UNIT = "ttystation.service"
TASK = "TeletypeStation"
BACKOFF = [5, 10, 20, 40, 60]   # seconds before restart attempts; then every 60 s
STABLE_AFTER = 300              # a run this long resets the backoff

log = logging.getLogger(__name__)


def station_command(config_path: Path) -> list[str]:
    """How to run the station with this very Python, whatever installed it."""
    return [sys.executable, "-m", "ttystation", "station", "--config", str(config_path)]


def supervisor_command(config_path: Path) -> list[str]:
    return [sys.executable, "-m", "ttystation", "service", "run", "--config", str(config_path)]


# Supervisor --------------------------------------------------------------

class KeepAwake:
    """Stops the computer sleeping while the station runs."""

    def __init__(self):
        self._proc: subprocess.Popen | None = None

    def __enter__(self):
        try:
            if sys.platform == "darwin" and shutil.which("caffeinate"):
                # -i: no idle sleep; -s: no system sleep on mains power. Ends with us.
                self._proc = subprocess.Popen(["caffeinate", "-i", "-s", "-w", str(os.getpid())])
            elif sys.platform == "win32":
                ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
                ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
            elif shutil.which("systemd-inhibit"):
                self._proc = subprocess.Popen(
                    ["systemd-inhibit", "--what=idle:sleep", "--who=ttystation",
                     "--why=Teletype station is running", "sleep", "infinity"])
        except Exception as exc:  # staying awake is a nicety, not a requirement
            log.warning("could not keep the computer awake: %s", exc)
        return self

    def __exit__(self, *exc):
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
        if sys.platform == "win32":
            try:
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            except Exception:
                pass


def supervise(command: list[str], log_file: Path, sleep: Callable[[float], None] = time.sleep,
              clock: Callable[[], float] = time.monotonic, max_runs: int | None = None) -> int:
    """Run command, restarting it whenever it fails. A clean exit (code 0,
    e.g. the operator quit on purpose) ends supervision. Returns that code."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    failures = runs = 0
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, stop)
    except ValueError:
        pass  # not in the main thread (tests)

    with open(log_file, "a") as out:
        def note(message: str) -> None:
            out.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [service] {message}\n")
            out.flush()

        proc = None
        try:
            while True:
                runs += 1
                started = clock()
                note(f"starting: {' '.join(command)}")
                proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out,
                                        stderr=subprocess.STDOUT,
                                        env={**os.environ, SUPERVISED: "1"})
                code = proc.wait()
                proc = None
                if code == 0 or stopping:
                    note("the station quit normally; not restarting")
                    return code
                if code == RESTART_CODE:  # updated itself: start the new version now
                    note("the station was updated; starting the new version")
                    failures = 0
                    if max_runs is not None and runs >= max_runs:
                        return code
                    continue
                if clock() - started >= STABLE_AFTER:
                    failures = 0
                delay = BACKOFF[min(failures, len(BACKOFF) - 1)]
                failures += 1
                note(f"the station stopped (exit code {code}); restarting in {delay} s")
                if max_runs is not None and runs >= max_runs:
                    return code
                sleep(delay)
        except KeyboardInterrupt:  # Ctrl+C, or the service manager stopping us
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
            note("stopped by the service manager")
            return 0


# Service files -----------------------------------------------------------

def launchd_plist(config_path: Path, log_dir: Path) -> bytes:
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": supervisor_command(config_path),
        "WorkingDirectory": str(config_path.parent),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},  # if the supervisor itself dies, start it again
        "StandardOutPath": str(log_dir / "service.log"),
        "StandardErrorPath": str(log_dir / "service.log"),
        "ProcessType": "Interactive",  # not throttled like a background job
    })


def systemd_unit(config_path: Path) -> str:
    args = " ".join(f'"{a}"' if " " in a else a for a in supervisor_command(config_path))
    return f"""[Unit]
Description=Teletype station
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory={config_path.parent}
ExecStart={args}
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
"""


def schtasks_create(config_path: Path) -> list[str]:
    run = subprocess.list2cmdline(supervisor_command(config_path))
    return ["schtasks", "/Create", "/TN", TASK, "/TR", run, "/SC", "ONLOGON", "/RL", "LIMITED", "/F"]


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / UNIT


# Commands ----------------------------------------------------------------

def _run(cmd: list[str], check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def install(config: dict, config_path: Path, say: Callable[[str], None] = print,
            run: Callable = _run) -> int:
    if config["device"]["mode"] != "serial":
        say("The station is set to the simulator, which needs a terminal window to show on.\n"
            "Run ttystation setup with the Teletype connected first, then install the service.")
        return 1
    config_path = config_path.resolve()
    log_dir = Path(config["station"]["log_dir"])
    log_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        path = plist_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"])  # replace an older one
        path.write_bytes(launchd_plist(config_path, log_dir))
        result = run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)])
        if result.returncode != 0:
            say(f"Could not start the service: {result.stderr.strip()}")
            return 1
        say("Installed. The station now starts whenever you log in, and restarts if it stops.\n"
            "For a kiosk, turn on automatic login: System Settings > Users & Groups.")
    elif sys.platform.startswith("linux"):
        if not shutil.which("systemctl"):
            say("This Linux has no systemd. Start `ttystation service run` from your login scripts instead.")
            return 1
        path = unit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(systemd_unit(config_path))
        run(["systemctl", "--user", "daemon-reload"])
        result = run(["systemctl", "--user", "enable", "--now", UNIT])
        if result.returncode != 0:
            say(f"Could not start the service: {result.stderr.strip()}")
            return 1
        linger = run(["loginctl", "enable-linger", os.environ.get("USER", "")])
        boot = ("It also starts at boot, before anyone logs in." if linger.returncode == 0 else
                "To start it at boot without logging in, run: sudo loginctl enable-linger $USER")
        say(f"Installed. The station now runs in the background and restarts if it stops.\n{boot}")
    elif sys.platform == "win32":
        result = run(schtasks_create(config_path))
        if result.returncode != 0:
            say(f"Could not create the task: {result.stderr.strip() or result.stdout.strip()}")
            return 1
        run(["schtasks", "/Run", "/TN", TASK])
        say("Installed. The station now starts whenever you log in, and restarts if it stops.\n"
            "For a kiosk, set Windows to log in automatically (search: netplwiz).")
    else:
        say(f"Unattended running is not supported on {sys.platform}.")
        return 1
    say(f"Its messages go to {log_dir / 'service.log'}.\n"
        "Check on it: ttystation service status. Remove it: ttystation service uninstall.")
    return 0


def uninstall(say: Callable[[str], None] = print, run: Callable = _run) -> int:
    if sys.platform == "darwin":
        run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"])
        plist_path().unlink(missing_ok=True)
    elif sys.platform.startswith("linux"):
        run(["systemctl", "--user", "disable", "--now", UNIT])
        unit_path().unlink(missing_ok=True)
        run(["systemctl", "--user", "daemon-reload"])
    elif sys.platform == "win32":
        run(["schtasks", "/End", "/TN", TASK])
        run(["schtasks", "/Delete", "/TN", TASK, "/F"])
    say("Removed. The station no longer starts by itself.")
    return 0


def is_installed(run: Callable = _run) -> bool:
    if sys.platform == "darwin":
        return plist_path().is_file()
    if sys.platform.startswith("linux"):
        return unit_path().is_file()
    if sys.platform == "win32":
        return run(["schtasks", "/Query", "/TN", TASK]).returncode == 0
    return False


def restart(say: Callable[[str], None] = print, run: Callable = _run) -> int:
    """Stop the running station and start it again, e.g. after an update."""
    if not is_installed(run):
        say("Not installed. Install with: ttystation service install")
        return 1
    if sys.platform == "darwin":
        result = run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{LABEL}"])
    elif sys.platform.startswith("linux"):
        result = run(["systemctl", "--user", "restart", UNIT])
    else:
        run(["schtasks", "/End", "/TN", TASK])
        result = run(["schtasks", "/Run", "/TN", TASK])
    if result.returncode != 0:
        say(f"Could not restart: {(result.stderr or result.stdout).strip()}")
        return 1
    say("Restarted.")
    return 0


def status(say: Callable[[str], None] = print, run: Callable = _run) -> int:
    if sys.platform == "darwin":
        installed = plist_path().is_file()
        result = run(["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"])
        running = installed and result.returncode == 0 and "state = running" in result.stdout
    elif sys.platform.startswith("linux"):
        installed = unit_path().is_file()
        running = installed and run(["systemctl", "--user", "is-active", "--quiet", UNIT]).returncode == 0
    elif sys.platform == "win32":
        result = run(["schtasks", "/Query", "/TN", TASK, "/FO", "LIST"])
        installed = result.returncode == 0
        running = installed and "Running" in result.stdout
    else:
        installed = running = False
    if not installed:
        say("Not installed. Install with: ttystation service install")
        return 1
    say("Installed and running." if running else "Installed, but not running right now.")
    return 0 if running else 1
