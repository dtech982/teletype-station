"""ttystation doctor: one command that checks everything the station needs,
in plain language, with the fix for anything wrong.

    ttystation doctor
    ttystation doctor --offline   # skip the internet checks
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
    if relay["enabled"] and relay["token"] and "photo" in config["station"]["programs"]:
        from .relay_client import RelayBoard
        if RelayBoard(relay["url"], relay["token"], check_timeout=8).healthy():
            out.append(Result(OK, f"Photo relay {relay['url']} answers and accepts the token"))
        else:
            out.append(Result(WARN, f"Photo relay {relay['url']} is not usable",
                              "Check the internet, and that relay.token matches STATION_TOKEN on Vercel. "
                              "Photos fall back to the Wi-Fi page meanwhile."))
    elif "photo" in config["station"]["programs"]:
        out.append(Result(INFO, "No relay token: phones must be on the station's Wi-Fi to send photos",
                          "Optional: set relay.token (see the README)."))
    return out


def run_doctor(config: dict, path: Path | None, offline: bool = False,
               ports: Callable[[], dict] | None = None,
               open_port: Callable[[str, float], str | None] | None = None,
               out: Callable[[str], None] = print) -> int:
    from .ports import list_ports, port_problem
    sections = [
        ("Software", lambda: check_python() + check_packages(config)),
        ("Settings", lambda: check_config(config, path)),
        ("Teletype", lambda: check_machine(config, ports or list_ports, open_port or port_problem)),
        ("This computer", lambda: check_folders(config) + check_web_port(config)),
    ]
    if not offline:
        sections.append(("Internet", lambda: check_internet(config)))
    failures = warnings = 0
    for title, run in sections:
        out(f"\n{title}")
        for r in run():
            out(f"  {r.status:<5} {r.what}")
            if r.fix and r.status != OK:
                out(f"        -> {r.fix}")
            failures += r.status == FAIL
            warnings += r.status == WARN
    if failures:
        out(f"\n{failures} problem(s) must be fixed before the station can run.")
    elif warnings:
        out(f"\nReady to run, with {warnings} thing(s) worth a look.")
    else:
        out("\nEverything looks good.")
    return 1 if failures else 0
