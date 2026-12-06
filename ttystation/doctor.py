"""ttystation doctor: one command that checks everything the station needs,
in plain language, with the fix for anything wrong.

    ttystation doctor
    ttystation doctor --offline   # skip the internet checks

The same checks run from the Teletype when DOCTOR is typed at the main menu
(see Station.doctor); there the running station stands in for the checks that
would need the port or the photo page to themselves.
"""

from __future__ import annotations

import importlib.util
import socket
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

OK, INFO, WARN, FAIL = "OK", "INFO", "WARN", "FAIL"


@dataclass
class Result:
    status: str
    what: str
    fix: str = ""


def check_python() -> list[Result]:
    from . import __version__
    v = sys.version_info
    found = f"Teletype Station {__version__} on Python {v.major}.{v.minor}.{v.micro}"
    if v < (3, 11):
        return [Result(FAIL, f"{found} is too old", "Install Python 3.11 or newer (see the README).")]
    return [Result(OK, found)]


def check_packages(config: dict) -> list[Result]:
    out = []
    if importlib.util.find_spec("serial") is None:
        out.append(Result(FAIL, "pyserial is missing (needed to talk to the Teletype)",
                          'Run: pip install -e .'))
    else:
        out.append(Result(OK, "pyserial installed"))
    if "photo" in config["station"]["programs"] and config["web"]["enabled"]:
        if importlib.util.find_spec("fastapi") is None or importlib.util.find_spec("uvicorn") is None:
            out.append(Result(WARN, "Photo printing needs the web extra",
                              'Run: pip install -e ".[web]"'))
        else:
            out.append(Result(OK, "Photo page software installed"))
    return out


def check_config(config: dict, path: Path | None) -> list[Result]:
    if path is None:
        out = [Result(WARN, "No config.toml: using built-in settings", "Run: ttystation setup")]
    else:
        out = [Result(OK, f"Settings read from {path}")]
    for problem in config.get("problems", []):
        out.append(Result(WARN, str(problem), "Fix the spelling in the file named."))
    return out


def check_machine(config: dict, ports: Callable[[], dict], open_port: Callable[[str, float], str | None]) -> list[Result]:
    dev = config["device"]
    if dev["mode"] != "serial":
        return [Result(INFO, "Simulator mode: the Teletype is not used",
                       'To use the machine, run: ttystation setup')]
    port = dev["port"]
    if not port:
        return [Result(FAIL, "No serial port set", "Run: ttystation setup  (it finds the port for you)")]
    out = []
    available = ports()
    if "://" not in port and port not in available:
        listed = ", ".join(available) or "none"
        out.append(Result(FAIL, f"Port {port} is not present (ports now: {listed})",
                          "Plug the interface in. If it shows up under a new name, run: ttystation setup"))
        return out
    problem = open_port(port, dev["baud"])
    if problem:
        out.append(Result(FAIL, problem))
    else:
        out.append(Result(OK, f"Port {port} opens"))
    return out + check_calibration(config)


def check_running_machine(config: dict) -> list[Result]:
    """From inside the station: the machine printing this is the proof."""
    if config["device"]["mode"] != "serial":
        return [Result(INFO, "Simulator mode: the Teletype is not used",
                       "To use the machine, run: ttystation setup")]
    return [Result(OK, f"Teletype connected on {config['device']['port']}")] + check_calibration(config)


def check_calibration(config: dict) -> list[Result]:
    out = []
    port = config["device"]["port"]
    meta = config.get("calibration") or {}
    if not meta:
        out.append(Result(WARN, "The machine has not been calibrated", "Run: ttystation calibrate"))
    elif meta.get("port") and meta["port"] != port:
        out.append(Result(WARN, f"Calibrated on {meta['port']}, but the port is now {port}",
                          "If this is a different machine, run: ttystation calibrate"))
    else:
        out.append(Result(OK, f"Calibrated {meta.get('date', '')}".strip()))
    return out


def check_folders(config: dict) -> list[Result]:
    out = []
    for key, purpose in (("log_dir", "logs"), ("cache_dir", "saved news")):
        folder = Path(config["station"].get(key) or key)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / ".write-test"
            probe.write_text("ok")
            probe.unlink()
            out.append(Result(OK, f"Folder for {purpose} is writable ({folder})"))
        except OSError as exc:
            out.append(Result(FAIL, f"Cannot write {purpose} to {folder}: {exc}",
                              f"Run the station from a folder you can write to, or change station.{key}."))
    return out


def check_web_port(config: dict) -> list[Result]:
    if "photo" not in config["station"]["programs"] or not config["web"]["enabled"]:
        return []
    port = config["web"]["port"]
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return [Result(WARN, f"Port {port} for the photo page is in use (is the station already running?)",
                           "Close the other program, or start with: ttystation --web-port 8081")]
    return [Result(OK, f"Photo page port {port} is free")]


def check_running_web(config: dict) -> list[Result]:
    """From inside the station: is its own photo page up?"""
    if "photo" not in config["station"]["programs"] or not config["web"]["enabled"]:
        return []
    url = (config.get("runtime") or {}).get("photo_url")
    if url:
        return [Result(OK, f"Photo page is running ({url})")]
    return [Result(WARN, "The photo page on this computer is not running",
                   "See the messages where the station was started; "
                   "the port may be in use (start with --web-port 8081).")]


def check_version(latest: Callable[[], str] | None = None) -> list[Result]:
    from . import __version__
    from .net import FetchError
    from .update import latest_version, version_key
    try:
        newest = (latest or latest_version)()
    except FetchError:
        return [Result(WARN, f"Version {__version__}; could not check for a newer one",
                       "Check the internet connection.")]
    if version_key(newest) > version_key(__version__):
        return [Result(WARN, f"Version {__version__}; version {newest} is available",
                       "Run: ttystation update (or type UPDATE at the station's menu)")]
    return [Result(OK, f"Version {__version__}, the latest")]


def check_internet(config: dict) -> list[Result]:
    from .net import FetchError, fetch
    out = check_version()
    feeds = config["news"].get("feeds") or []
    if "news" in config["station"]["programs"] and feeds:
        bad = []
        for feed in feeds:
            try:
                fetch(feed["url"], 8, config["news"]["user_agent"])
            except FetchError:
                bad.append(feed["name"])
        if len(bad) == len(feeds):
            out.append(Result(WARN, "No news wire answers: no internet, or it is blocked",
                              "Check the network. Saved news is used for up to a day."))
        elif bad:
            out.append(Result(WARN, f"Some news wires do not answer: {', '.join(bad)}",
                              "Check or replace those addresses under [[news.feeds]]."))
        else:
            out.append(Result(OK, f"All {len(feeds)} news wires answer"))
    if "weather" in config["station"]["programs"]:
        w = config["weather"]
        try:
            fetch(f"https://api.weather.gov/points/{w['latitude']:.4f},{w['longitude']:.4f}", 8, w["user_agent"])
            out.append(Result(OK, f"Weather service answers for {w['place']}"))
        except FetchError as exc:
            hint = ("The weather service covers the US only; check [weather] latitude and longitude."
                    if "404" in str(exc) else "Check the internet connection.")
            out.append(Result(WARN, "Weather service does not answer", hint))
    relay = config["relay"]
    if "photo" in config["station"]["programs"] and not relay["enabled"]:
        out.append(Result(INFO, "Photo relay switched off: phones must be on the station's Wi-Fi",
                          "Optional: set relay.enabled = true."))
    elif "photo" in config["station"]["programs"] and not (relay["token"] or relay["station_id"]):
        out.append(Result(INFO, "Photo relay: the station signs up with it by itself when it starts",
                          "Nothing to do: no token is needed."))
    elif "photo" in config["station"]["programs"]:
        from .relay_client import RelayBoard
        board = RelayBoard(relay["url"], relay["token"], check_timeout=8,
                           station_id=relay["station_id"], station_key=relay["station_key"],
                           may_sign_up=False)
        how = "accepts the token" if relay["token"] else "knows this station"
        if board.healthy():
            out.append(Result(OK, f"Photo relay {relay['url']} answers and {how}"))
        else:
            if "401" in board.problem and not relay["token"]:
                fix = ("The relay no longer knows this station. Restarting the station signs it "
                       "up again by itself.")
            elif "token" in board.problem:
                fix = ("Copy STATION_TOKEN from Vercel (Settings, Environment Variables) into "
                       "relay.token in config.toml, or empty relay.token to use this station's "
                       "own key; then restart the station.")
            elif "does not accept" in board.problem:
                fix = "The relay's owner has turned this station away, or stopped new sign-ups."
            elif "error" in board.problem or "busy" in board.problem:
                fix = "Try again later."
            else:
                fix = "Check the internet connection, and that relay.url is right."
            out.append(Result(WARN, f"Photo relay not usable: {board.problem}",
                              fix + " Photos use the Wi-Fi page meanwhile."))
    return out + check_telex(config)


def check_telex(config: dict) -> list[Result]:
    from .telex import TelexClient, TelexError, show_number
    if not config["telex"]["enabled"]:
        return []
    client = TelexClient.from_config(config)
    if client is None:
        return [Result(INFO, "Not on the telex network", "Optional: ttystation telex join")]
    try:
        me = client.whoami()
    except TelexError as exc:
        fix = ("The number and key in [telex] do not match the exchange: check them, or empty "
               "both and join again for a new number." if exc.status == 401 else
               "Check the internet connection. Telexes wait at the exchange meanwhile.")
        return [Result(WARN, f"Telex network not usable: {exc}", fix)]
    return [Result(OK, f"On the telex network as {show_number(me['number'])} ({me['answerback']})")]


def sections(config: dict, path: Path | None, offline: bool = False,
             ports: Callable[[], dict] | None = None,
             open_port: Callable[[str, float], str | None] | None = None,
             in_station: bool = False) -> list[tuple[str, Callable[[], list[Result]]]]:
    """The checks, in order, as (title, run). in_station: run from inside
    the running station, which holds the port and the photo page itself."""
    from .ports import list_ports, port_problem
    if in_station:
        machine = lambda: check_running_machine(config)  # noqa: E731
        web = check_running_web
    else:
        machine = lambda: check_machine(config, ports or list_ports, open_port or port_problem)  # noqa: E731
        web = check_web_port
    out = [
        ("Software", lambda: check_python() + check_packages(config)),
        ("Settings", lambda: check_config(config, path)),
        ("Teletype", machine),
        ("This computer", lambda: check_folders(config) + web(config)),
    ]
    if not offline:
        out.append(("Internet", lambda: check_internet(config)))
    return out


def verdict(failures: int, warnings: int) -> str:
    if failures:
        return f"{failures} problem(s) must be fixed before the station can run."
    if warnings:
        return f"Ready to run, with {warnings} thing(s) worth a look."
    return "Everything looks good."


def run_doctor(config: dict, path: Path | None, offline: bool = False,
               ports: Callable[[], dict] | None = None,
               open_port: Callable[[str, float], str | None] | None = None,
               out: Callable[[str], None] = print) -> int:
    failures = warnings = 0
    for title, run in sections(config, path, offline, ports, open_port):
        out(f"\n{title}")
        for r in run():
            out(f"  {r.status:<5} {r.what}")
            if r.fix and r.status != OK:
                out(f"        -> {r.fix}")
            failures += r.status == FAIL
            warnings += r.status == WARN
    out(f"\n{verdict(failures, warnings)}")
    return 1 if failures else 0
