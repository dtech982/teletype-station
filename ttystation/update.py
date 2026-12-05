"""Updating the station to the latest version on GitHub.

From the laptop: `ttystation update`. From the Teletype: type UPDATE at the
main menu (an operator command, not shown on the menu). Progress is printed as
it happens. The new version is started to check that it works before the
station restarts into it; if it does not start, the version that was running
is put back.

How the update is installed depends on how the station was installed:
  uv     the one-line installer (uv tool install), the usual case
  git    a developer's clone: git pull
  pip    anything else: pip install --upgrade
"""

from __future__ import annotations

import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Callable

from . import __version__
from .net import FetchError, fetch

REPO = "dtech982/teletype-station"
BRANCH = "main"
# Both can be overridden for testing an update end to end (as with the installer).
VERSION_URL = os.environ.get("TTYSTATION_VERSION_URL") or \
    f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/ttystation/__init__.py"
SOURCE = os.environ.get("TTYSTATION_SOURCE") or \
    f"ttystation[web] @ https://github.com/{REPO}/archive/refs/heads/{BRANCH}.zip"
RELEASE_SOURCE = "ttystation[web] @ https://github.com/" + REPO + "/archive/refs/tags/v{version}.zip"
RESTART_CODE = 75        # the station's exit code for "restart me": the supervisor does so at once
SUPERVISED = "TTYSTATION_SUPERVISED"  # set by `ttystation service run` for the station it runs
TICK_SECONDS = 5         # with no news from the installer for this long, print a dot

log = logging.getLogger(__name__)

_VERSION = re.compile(r"""__version__\s*=\s*["']([^"']+)["']""")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class RestartRequested(Exception):
    """Raised once an update is installed: the station must restart to run it."""


def version_key(version: str) -> tuple[int, ...]:
    """'0.10.2' -> (0, 10, 2), so versions compare as numbers."""
    return tuple(int(part) for part in re.findall(r"\d+", version)[:3])


def latest_version(timeout: float = 10, check: Callable[[], None] | None = None,
                   get: Callable = fetch) -> str:
    """The version on GitHub. Raises FetchError."""
    text = get(VERSION_URL, timeout, "ttystation-update", check=check).decode("utf-8", "replace")
    found = _VERSION.search(text)
    if not found:
        raise FetchError("no version number found")
    return found.group(1)


def install_kind(package_dir: Path = Path(__file__).resolve().parent,
                 prefix: str = sys.prefix) -> str:
    if (package_dir.parent / ".git").exists():
        return "git"
    parts = Path(prefix).resolve().parts
    if "uv" in parts and "tools" in parts:
        return "uv"
    return "pip"


def find_uv() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / ("uv.exe" if os.name == "nt" else "uv")
    return str(local) if local.exists() else None


def install_command(kind: str, source: str = SOURCE,
                    package_dir: Path = Path(__file__).resolve().parent) -> list[str] | None:
    if kind == "git":
        return ["git", "-C", str(package_dir.parent), "pull", "--ff-only"]
    if kind == "uv":
        uv = find_uv()
        if not uv:
            return None
        python = f"{sys.version_info.major}.{sys.version_info.minor}"
        return [uv, "tool", "install", "--force", "--python", python, source]
    return [sys.executable, "-m", "pip", "install", "--upgrade", source]


def run_command(command: list[str], show: Callable[[str], None], tick: Callable[[], None],
                tick_seconds: float = TICK_SECONDS) -> int:
    """Run command, passing each line it prints to show, and calling tick
    whenever it has been quiet for a while, so the paper shows it is alive."""
    log.info("running %s", command)
    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, text=True, errors="replace")
    except OSError as exc:
        show(f"could not run {Path(command[0]).name}: {exc}")
        return 127
    lines: queue.Queue[str | None] = queue.Queue()

    def pump():
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    quiet_since = time.monotonic()
    while True:
        try:
            line = lines.get(timeout=0.5)
        except queue.Empty:
            if time.monotonic() - quiet_since >= tick_seconds:
                tick()
                quiet_since = time.monotonic()
            continue
        if line is None:
            break
        line = _ANSI.sub("", line).strip()
        if line:
            log.info("  %s", line)
            show(line)
            quiet_since = time.monotonic()
    proc.stdout.close()
    return proc.wait()


_PROGRESS = re.compile(r"^(Resolved|Prepared|Installed \d+ packages?|Uninstalled|Downloading|"
                       r"Updating|Fast-forward|Already up to date|Successfully installed)\b")
_PACKAGE = re.compile(r"^[+~-] (ttystation)==(\S+)")
_BUILD = re.compile(r"^(Building|Built) (ttystation)\b")
_TIMING = re.compile(r" in [\d.]+m?s$")


def brief(line: str) -> str | None:
    """The installer's line as worth printing on paper, or None. The full
    output goes to the log; the paper gets the milestones."""
    line = line.strip()
    if found := _PACKAGE.match(line):
        return f"{'INSTALLED' if line[0] != '-' else 'REMOVED'} {found[1]} {found[2]}"
    if found := _BUILD.match(line):
        return f"{found[1]} {found[2]}"
    if _PROGRESS.match(line):
        return _TIMING.sub("", line)
    if re.match(r"^(error|ERROR|fatal|warning)\b", line):
        return line
    return None


def installed_version() -> str | None:
    """The version now installed, by starting it: also proves it starts."""
    try:
        result = subprocess.run([sys.executable, "-m", "ttystation", "--version"],
                                capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = re.search(r"\d+(\.\d+)+\S*", result.stdout)
    return found.group(0) if result.returncode == 0 and found else None


def update(say: Callable[[str], None], show: Callable[[str], None], tick: Callable[[], None],
           confirm: Callable[[str], bool] | None = None, check: Callable[[], None] | None = None,
           timeout: float = 10, get: Callable = fetch, run: Callable = run_command,
           kind: str | None = None, verify: Callable[[], str | None] = installed_version,
           installing: Callable[[], AbstractContextManager] = nullcontext) -> str:
    """Check for a new version and install it. Returns 'updated', 'current',
    'cancelled' or 'failed'. say: our own messages; show: the installer's
    output; tick: a sign of life during long quiet stretches. installing:
    a context in force while files are being replaced (no stopping then)."""
    current = __version__
    say(f"THIS STATION RUNS VERSION {current}.")
    say("CHECKING FOR A NEW VERSION...")
    try:
        latest = latest_version(timeout, check, get)
    except FetchError as exc:
        say(f"COULD NOT REACH THE UPDATE SERVER ({exc}).")
        return "failed"
    if version_key(latest) == version_key(current):
        say("ALREADY UP TO DATE: THIS IS THE LATEST VERSION.")
        return "current"
    if version_key(latest) < version_key(current):
        say(f"NOTHING TO DO: THE PUBLISHED VERSION IS {latest}, OLDER THAN THIS ONE.")
        return "current"
    say(f"VERSION {latest} IS AVAILABLE.")
    if confirm is not None and not confirm(f"INSTALL VERSION {latest}?"):
        say("UPDATE CANCELLED. NOTHING WAS CHANGED.")
        return "cancelled"

    kind = kind or install_kind()
    command = install_command(kind)
    if command is None:
        say("CANNOT UPDATE: THE UV PROGRAM WAS NOT FOUND. RUN THE INSTALLER AGAIN.")
        return "failed"
    log.info("updating from %s to %s (%s install)", current, latest, kind)
    say("DOWNLOADING AND INSTALLING. THIS TAKES A MINUTE OR TWO...")
    with installing():
        if run(command, show, tick) != 0:
            say(f"UPDATE FAILED. THIS STATION STILL RUNS VERSION {current}.")
            return "failed"
        say("CHECKING THAT THE NEW VERSION STARTS...")
        new = verify()
        if new is None:
            say("THE NEW VERSION DOES NOT START.")
            if kind != "git":
                say(f"PUTTING BACK VERSION {current}...")
                back = install_command(kind, RELEASE_SOURCE.format(version=current))
                if back and run(back, show, tick) == 0 and verify() == current:
                    say(f"VERSION {current} IS BACK IN PLACE.")
                    return "failed"
            say("COULD NOT PUT BACK THE OLD VERSION. ON THE COMPUTER, RUN THE INSTALLER AGAIN.")
            return "failed"
    say(f"UPDATE COMPLETE: VERSION {new} IS INSTALLED.")
    log.info("updated to %s", new)
    return "updated"


def restart(argv: list[str]) -> int:
    """Start the station again with the same arguments, now running the new
    version. Returns an exit code if this process should simply exit."""
    logging.shutdown()
    if os.environ.get(SUPERVISED):
        return RESTART_CODE  # `ttystation service run` starts it again at once
    if os.name == "posix":
        os.execv(sys.executable, [sys.executable, "-m", "ttystation", *argv])
    print("Updated. Start the station again to run the new version: ttystation", file=sys.stderr)
    return 0
