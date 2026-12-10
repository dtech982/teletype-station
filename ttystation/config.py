"""Settings: built-in defaults, overridden by config.toml."""

from __future__ import annotations

import copy
import logging
import os
import re
import tomllib
from functools import partial
from pathlib import Path

from .baudot import AsciiCodec, BaudotCodec
from .terminal import ConsoleLink, SerialLink, Teletype

DEFAULTS: dict = {
    "device": {
        "mode": "sim",          # "sim" or "serial"
        "port": "",             # e.g. "/dev/ttyUSB0" or "COM3"
        "baud": 45.45,
        "data_bits": 5,
        "stop_bits": 1.5,
        "protocol": "baudot",   # "baudot" (raw 5-bit codes) or "ascii" (box converts)
        "echo_input": False,    # True only if typed keys do not print by themselves
        "stop_on_break": False, # BREAK key stops printing; test with the real converter first
    },
    "printer": {
        "width": 72,
        "code": "us",           # "us" or "ita2", match the machine's type box
        "cr_fill": 1,           # extra LTRS codes after each CR LF
        "unshift_on_space": False,
        "sim_speed": 1.0,       # 1.0 is real speed in the simulator
        "tear_lines": True,     # TEAR HERE at the end of printouts (photo, banner, news, telex...)
        "tear_feed": 6,         # lines fed after a tear line, to bring it up to the tear bar
    },
    "station": {
        "name": "TELETYPE STATION",
        "answerback": "",   # the reply to WRU (who are you), up to 20 characters; empty: the telex answerback, or the name
        "operator_code": "",  # opens SETTINGS, and installing an update, at the Teletype; set it here only
        # Programs that are switched on. station.menu decides where they appear.
        "programs": ["about", "news", "weather", "telegram", "photo", "hangman", "guess",
                     "tictactoe", "ticker", "headline", "wolfpack", "banner", "baudot"],
        # Main menu, in order: a program name, or a submenu {key, title, programs}.
        # Short menus print faster; a submenu of one program shows it directly.
        "menu": [
            "about",
            {"key": "N", "title": "NEWS AND WEATHER", "programs": ["news", "weather"]},
            {"key": "M", "title": "SEND A MESSAGE", "programs": ["telegram", "telex"]},
            {"key": "P", "title": "PRINT SOMETHING TO TAKE HOME",
             "programs": ["photo", "banner", "baudot"]},
            {"key": "G", "title": "GAMES", "programs": ["hangman", "guess", "tictactoe",
                                                       "ticker", "headline", "wolfpack"]},
        ],
        "submenu_timeout": 120, # seconds a submenu waits before going back
        "programs_added": [],   # written by the station: programs updates have added to the menu
        "calibration_file": "calibration.toml",  # written by `ttystation calibrate`
        "log_dir": "logs",
        "cache_dir": "cache",   # saved copies of the news, for when the wire is down
    },
    "bell": {
        "enabled": True,        # false silences every program's bell (bell tests still ring)
        "win": 1,               # rings when a visitor wins a game
        "received": 1,          # when something arrives for the visitor, e.g. their photo
        "done": 2,              # when a keepsake (photo, banner, name) is ready to tear off
        "attention": 1,         # when the visitor must act, e.g. after a long printout
        "alarm": 2,             # something bad in a game, e.g. a torpedo in WOLFPACK
        "bulletin": 5,          # a big story arriving on the wire in idle mode
        "long_seconds": 60,     # printing at least this long before a prompt rings once
    },
    "news": {
        "stories": 6,             # printed in full, one after another; CAR RET stops
        "max_summary_chars": 500,
        "timeout": 10,            # seconds, the whole download included
        "saved_hours": 24,        # wire down: offer saved news up to this old
        "idle_timeout": 300,
        "user_agent": "ttystation/0.1",
        "feeds": [
            # One wire per subject, each from a careful, regularly updated source.
            {"name": "WORLD NEWS - BBC", "url": "https://feeds.bbci.co.uk/news/world/rss.xml"},
            {"name": "UNITED STATES NEWS - NPR", "url": "https://feeds.npr.org/1001/rss.xml"},
            {"name": "SCIENCE AND NATURE - BBC",
             "url": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"},
            {"name": "HISTORY AND CULTURE - SMITHSONIAN",
             "url": "https://www.smithsonianmag.com/rss/latest_articles/"},
        ],
    },
    "idle": {
        # With no one at the machine, it goes on the wire (see ttystation/idle.py).
        "enabled": True,
        "after_minutes": 10,      # quiet time at the menu before it starts
        "check_minutes": 5,       # how often the wires are read
        "wires": [],              # names from [[news.feeds]] to follow; empty: all of them
        "max_stories_per_hour": 4,  # to spare the paper; bulletins always print
        "bulletins": True,        # big stories (on two wires, or BREAKING) print with 5 rings
        "time_check": True,       # a time check on the hour
        "line_test": "09:00",     # daily RYRY and quick-brown-fox test from this time; "" for none
        "quiet_hours": "22:00-07:00",  # nothing prints in these hours; "" to print day and night
    },
    "telex": {
        # Telexes between stations (see ttystation/telex.py). Join with:
        #   ttystation telex join
        "enabled": True,
        "number": "",             # this station's telex number, e.g. "910 4271"; empty: not on the network
        "key": "",                # its secret key, written by `telex join`; keep it out of git
        "answerback": "",         # e.g. "4271 MUSEUM SEA": up to 20 characters, starting with the number's last 4 figures
        "name": "",               # for directory enquiries; empty: station.name
        "place": "",              # e.g. "SEATTLE, WASH."; empty: weather.place
        "listed": True,           # found by directory enquiry; false: only those given the number can dial it
        "accept": "open",         # "open", "known" (stations written to) or "approved" (the approved list only)
        "approved": [],           # numbers always accepted, e.g. ["910 4271"]
        "block": [],              # numbers whose telexes are never printed
        "quiet_hours": "",        # e.g. "22:00-07:00": telexes wait until morning; "" prints any time
        "directory_file": "telex-directory.json",  # this station's own directory, next to config.toml
        "keep": 20,               # copies of received telexes kept for reprinting (SETTINGS, T, R); 0: none
        "keep_days": 30,          # and none older than this
        "received_file": "telex-received.json",  # those copies, next to config.toml
        "url": "",                # the exchange; empty: the same site as relay.url
        "poll_seconds": 120,      # how often the exchange is checked for telexes
    },
    "weather": {
        "place": "SAN JOSE, CALIF.",
        "latitude": 37.3382,
        "longitude": -121.8863,
        "periods": 3,
        "ask_other": True,        # ask for the station's town or another US town; false: the station's, at once
        "other_periods": 2,       # forecast periods for a visitor's town (fewer, to save paper)
        "idle_timeout": 120,      # seconds to wait for a visitor's town
        "timeout": 10,
        "user_agent": "ttystation/0.1 (set a contact email here)",
    },
    "about": {
        "model": "",            # e.g. "MODEL 15"; adds "THIS MACHINE IS A TELETYPE MODEL 15."
        "year": "",             # e.g. 1943
        "paragraphs": [],       # your own text instead of the built-in introduction
    },
    "telegram": {
        "idle_timeout": 300,    # seconds without an answer before the telegram is cancelled
        "style": "classic",     # "classic": a period telegram blank, typed; "plain": quicker
        "service": "",          # class shown before the name: "", "DL", "NL" or "LT"
        "max_words": 50,        # longest message; 0 for no limit
        "sheet": "auto",        # tear lines around it: "auto" (half a sheet, or a full one), "half", "full", "off"
        "sheet_lines": 66,      # lines on a full sheet: 11 inches at 6 lines an inch
        "feed_lines": 6,        # blank lines after the bottom tear line, to clear the tear bar
        "web": "code",          # telegrams from the web page: "off", "code" (with a code printed here) or "open"
        "filter": True,         # keep profanity off the paper (web telegrams and telexes)
        "filter_words": [],     # more words for the filter to stop
        "hold": False,          # web telegrams wait for the operator before they print
        "share": True,          # offer to put a telegram online, with a delivery code
    },
    "hangman": {
        "max_misses": 6,
        "words": [],            # your own list, always used as it is; empty: as below
        "online": True,         # words on a theme from the internet; saved or built-in ones when it is down
        "online_timeout": 3,    # seconds to wait for them
        "themes": [],           # e.g. ["THE OCEAN", "TRAINS"]; empty: the built-in themes
        "show_theme": False,    # tell the theme at the start; otherwise ? buys it for a miss
        "idle_timeout": 300,    # seconds without an answer before the game ends
    },
    "guess": {
        "low": 1,
        "high": 100,
        "idle_timeout": 300,
    },
    "tictactoe": {
        "skill": "fair",        # "easy", "fair" (makes a few mistakes) or "perfect" (never loses)
        "certificate": True,    # a certificate of victory to take home, when a visitor wins
        "feed_lines": 6,
        "idle_timeout": 300,
    },
    "ticker": {
        "feed_lines": 6,
        "idle_timeout": 300,
    },
    "headline": {
        "paper": "",            # the newspaper's name; empty: THE <station name> GAZETTE
        "max_chars": 16,        # longest word a visitor may give
        "feed_lines": 6,
        "idle_timeout": 300,
        "briefs": 3,            # one-line headlines under the story, IN OTHER NEWS; 0 for none
        "only_mine": False,     # true: only the stories and briefs below, not the built-in ones
        "stories": [],          # more front pages: [[headline.stories]] headline, deck, story
        "brief_headlines": [],  # more IN OTHER NEWS headlines, e.g. ["{NAME} OPENS {THING} MUSEUM"]
    },
    "wolfpack": {
        "u_boats": 2,           # 1 for an easier game, 2, or 3 for a whole wolfpack (Arctic convoys add one)
        "turns": 0,             # shots until port; 0: by the convoy's speed (16 to 23)
        "report": True,         # in the record: a signal to the Admiralty for each convoy
        "roll": True,           # in the record: the ships and U-boats lost; and a running count
        "feed_lines": 6,
        "idle_timeout": 300,
    },
    "banner": {
        "max_chars": 20,        # longest name accepted
        "feed_lines": 6,        # blank lines after, to clear the tear bar
        "idle_timeout": 300,
    },
    "baudot": {
        "max_chars": 20,
        "feed_lines": 6,
        "idle_timeout": 300,
    },
    "photo": {
        "wait_minutes": 10,     # how long a pairing code stays good
        "max_lines": 80,        # tallest picture accepted
        "max_minutes": 10,      # longest print accepted
        "long_minutes": 30,     # LONGPHOTO at the menu: one code with this limit (at most 30)
        "long_lines": 240,      # and pictures this tall
        "feed_lines": 6,
        "wifi_name": "",        # printed with the Wi-Fi fallback address, e.g. "MUSEUM-GUEST"
    },
    "relay": {
        "enabled": True,        # phones send photos through the hosted site
        "url": "https://teletype-station.vercel.app",
        "token": "",            # the relay's owner only: STATION_TOKEN on Vercel; keep it out of git
        "station_id": "",       # written by the station when it signs up with the relay by itself
        "station_key": "",      # its secret key, likewise; keep it out of git
        "lan_fallback": True,   # with a relay, also serve the local page to the Wi-Fi
        "check_seconds": 3,     # slower than this counts as poor internet: use Wi-Fi
        "poll_seconds": 1.5,
        "offline_after": 15,    # seconds without the relay while waiting before switching
    },
    "web": {
        "enabled": True,        # serve the photo page (needs pip install -e ".[web]")
        "host": "127.0.0.1",    # this computer only; "0.0.0.0" lets phones on the network in
        "port": 8080,
        "public_url": "",       # address printed on the Teletype; default http://localhost:PORT
    },
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def _read_toml(path: Path, fix: str) -> dict:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise SystemExit(f"{path} has a mistake in it: {exc}.\n{fix}") from None


def _checked(raw: dict, path: Path, problems: list) -> dict:
    """Check settings; stop on errors, keep warnings for the caller to show."""
    from .configcheck import check, report
    found = check(raw, DEFAULTS)
    errors = [p for p in found if p.level == "error"]
    if errors:
        raise SystemExit("Please fix these settings, then try again.\n" + report(found, str(path)))
    problems.extend(f"{path}: {p}" for p in found)
    return raw


EXAMPLE = Path(__file__).resolve().parent / "config.example.toml"


log = logging.getLogger(__name__)

# Programs added in later versions, and the program whose submenu they join.
# A station whose config.toml lists its own programs (as setup writes it) gets
# each one once, in its list and that submenu; station.programs_added records
# it, so a program the operator removes afterwards stays removed.
NEW_PROGRAMS = (("tictactoe", "hangman"), ("ticker", "hangman"), ("headline", "hangman"),
                ("wolfpack", "hangman"))


def _mentions(station: dict, name: str) -> bool:
    if name in (station.get("programs") or []):
        return True
    for entry in station.get("menu") or []:
        if entry == name or (isinstance(entry, dict) and name in (entry.get("programs") or [])):
            return True
    return False


def _with_new_programs(raw: dict) -> list[str]:
    """Add new programs to the user's own lists (in memory). The names added."""
    station = raw.get("station")
    if not isinstance(station, dict) or not isinstance(station.get("programs"), list):
        return []  # the defaults apply, and have them
    done = station.get("programs_added") if isinstance(station.get("programs_added"), list) else []
    added = []
    for name, beside in NEW_PROGRAMS:
        if name in done or _mentions(station, name):
            continue
        station["programs"] = [*station["programs"], name]
        for entry in station.get("menu") or []:
            if isinstance(entry, dict) and isinstance(entry.get("programs"), list) \
                    and beside in entry["programs"]:
                entry["programs"] = [*entry["programs"], name]
                break
        added.append(name)
    return added


MESSAGE_MENU = {"key": "M", "title": "SEND A MESSAGE", "programs": ["telegram", "telex"]}


def _message_menu(raw: dict) -> bool:
    """Once: put SEND A TELEGRAM and SEND A TELEX together in a SEND A
    MESSAGE submenu, in a menu of the station's own where the telegram is
    still on the main menu (in memory). Recorded in station.programs_added
    as "telex", so a menu rearranged afterwards stays as it is."""
    station = raw.get("station")
    if not isinstance(station, dict) or not isinstance(station.get("menu"), list):
        return False
    done = station.get("programs_added") if isinstance(station.get("programs_added"), list) else []
    menu = station["menu"]
    if "telex" in done or "telegram" not in menu or any(
            isinstance(e, dict) and {"telegram", "telex"} & set(e.get("programs") or []) for e in menu):
        return False
    from .programs import REGISTRY
    keys = {str(e.get("key", "")).upper()[:1] for e in menu if isinstance(e, dict)}
    keys |= {REGISTRY[e].key for e in menu if isinstance(e, str) and e in REGISTRY
             and e not in ("telegram", "telex")}
    if MESSAGE_MENU["key"] in keys:
        return False
    at = menu.index("telegram")
    station["menu"] = [e for e in menu[:at] if e != "telex"] + [copy.deepcopy(MESSAGE_MENU)] + \
        [e for e in menu[at + 1:] if e != "telex"]
    station["programs_added"] = [*done, "telex"]
    return True


def _note_message_menu(path: Path, station: dict) -> None:
    """Write the SEND A MESSAGE submenu into config.toml: in place of the
    telegram's line when the menu is one entry a line (as setup writes it),
    keeping the rest of the layout and its comments; else the whole menu."""
    import tomllib
    from .calibration import toml_value
    from .tomledit import _value_end, update_toml
    try:
        text = path.read_text()
        lines = text.splitlines()
        at = next((i for i, line in enumerate(lines) if re.match(r"\s*menu\s*=\s*\[", line)), None)
        last = _value_end(lines, at, lines[at]) if at is not None else None
        if at is not None and last > at:
            kept = lines[:at + 1]
            for line in lines[at + 1:last + 1]:
                entry = re.match(r'^(\s*)"(telegram|telex)"\s*(,?)(\s*#.*)?$', line)
                if entry and entry.group(2) == "telegram":
                    kept.append(f"{entry.group(1)}{toml_value(MESSAGE_MENU)}{entry.group(3)}")
                elif not entry:
                    kept.append(line)
            lines = kept + lines[last + 1:]
            text = "\n".join(lines) + "\n"
        if tomllib.loads(text).get("station", {}).get("menu") != station["menu"]:
            text = update_toml(path.read_text(), {("station", "menu"): station["menu"]})
        done = list(tomllib.loads(text).get("station", {}).get("programs_added") or [])
        text = update_toml(text, {("station", "programs_added"): [*done, "telex"]})
        if tomllib.loads(text)["station"]["menu"] == station["menu"]:
            path.write_text(text)
            log.info("the telegram and telex are now together under SEND A MESSAGE")
    except (OSError, ValueError) as exc:
        log.warning("could not write the SEND A MESSAGE menu to %s: %s", path, exc)


def _note_new_programs(path: Path, added: list[str]) -> None:
    """Write the added programs into config.toml, on the lines that list
    programs with their companion, keeping the file's layout and comments;
    and record them in station.programs_added. Nothing is written if the
    file is laid out some other way (they are still added each start)."""
    import tomllib
    from .tomledit import update_toml
    try:
        text = path.read_text()
        before = tomllib.loads(text).get("station", {})
        lines = text.splitlines()
        for name in added:
            beside = dict(NEW_PROGRAMS)[name]
            for i, line in enumerate(lines):
                match = re.search(r'(\bprograms\s*=\s*\[)([^\]#]*)(\])', line)
                if match and f'"{beside}"' in match.group(2) and f'"{name}"' not in match.group(2):
                    inside = match.group(2)
                    kept = inside.rstrip()
                    lines[i] = (line[:match.start(2)] + f'{kept}, "{name}"' + inside[len(kept):]
                                + line[match.end(2):])
        done = list(before.get("programs_added") or [])
        text = update_toml("\n".join(lines) + "\n",
                           {("station", "programs_added"): done + [n for n in added if n not in done]})
        after = tomllib.loads(text)["station"]
        if all(n in after.get("programs", []) for n in added):
            path.write_text(text)
            log.info("added to the menu by this version: %s", ", ".join(added))
    except (OSError, ValueError) as exc:
        log.warning("could not add new programs to %s: %s", path, exc)


def station_home() -> Path:
    """Where an installed station keeps config.toml, logs and saved news."""
    return Path(os.environ.get("TTYSTATION_HOME") or Path.home() / "TeletypeStation")


def default_config_path() -> Path:
    """config.toml in the current folder if there is one, else in the home."""
    local = Path("config.toml")
    return local if local.is_file() else station_home() / "config.toml"


def load_config(path: str | None = None, fallback: bool = True) -> tuple[dict, Path | None]:
    """Defaults, then config.toml, then calibration.toml (the measured
    settings for the connected machine) on top. config["problems"] lists
    warnings, e.g. misspelled settings."""
    config, found, problems = copy.deepcopy(DEFAULTS), None, []
    # fallback=False: only the file named, or the defaults (setup writing a new file)
    candidates = ([path, os.environ.get("TTYSTATION_CONFIG"), "config.toml", str(station_home() / "config.toml")]
                  if fallback else [path])
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            found = Path(candidate)
            raw = _read_toml(found, f"Compare it with {EXAMPLE}. ttystation setup can start a fresh one.")
            added = _with_new_programs(raw)
            if added:
                _note_new_programs(found, added)
            if _message_menu(raw):
                _note_message_menu(found, raw["station"])
            config = _merge(DEFAULTS, _checked(raw, found, problems))
            break
        if candidate == path and path:
            raise SystemExit(f"Config file not found: {path}")
    config = apply_calibration(config, found, problems)
    config["problems"] = problems
    # Folders named relative to config.toml, so the station finds its logs and
    # saved news wherever it is started from (for example as a service).
    base = found.resolve().parent if found else Path.cwd()
    for key in ("log_dir", "cache_dir"):
        folder = Path(config["station"][key])
        if not folder.is_absolute():
            config["station"][key] = str(base / folder)
    # SEND A TELEX is on the menu while telex is on (the default), whatever the
    # program list says; before the station joins the network it explains telex.
    telex = config["telex"]
    if telex["enabled"] and "telex" not in config["station"]["programs"]:
        config["station"]["programs"] = [*config["station"]["programs"], "telex"]
    for key in ("directory_file", "received_file"):
        file = Path(config["telex"][key])
        if not file.is_absolute():
            config["telex"][key] = str(base / file)
    return config, found


def apply_calibration(config: dict, config_path: Path | None, problems: list | None = None) -> dict:
    from .calibration import calibration_path
    cal = calibration_path(config, config_path)
    config["calibration"] = {}
    if cal.is_file():
        data = _read_toml(cal, "Delete it and run: ttystation calibrate")
        meta = data.pop("calibration", {})
        config = _merge(config, _checked(data, cal, problems if problems is not None else []))
        config["calibration"] = {**meta, "file": str(cal)}
    return config


def telex_answerback(config: dict) -> str:
    """On the telex network, the machine answers WRU with its telex answerback."""
    telex = config["telex"]
    return telex["answerback"] if telex["enabled"] and telex["number"] else ""


def build_teletype(config: dict, force_sim: bool = False, fast: bool = False) -> Teletype:
    dev, prn = config["device"], config["printer"]
    if dev["protocol"] == "baudot":
        factory = partial(BaudotCodec, prn["code"], prn["unshift_on_space"])
    elif dev["protocol"] == "ascii":
        factory = partial(AsciiCodec, prn["code"])
    else:
        raise SystemExit(f"Unknown device.protocol {dev['protocol']!r}")

    mode = "sim" if force_sim else dev["mode"]
    if mode == "sim":
        link = ConsoleLink(factory, speed=0 if fast else prn["sim_speed"])
    elif mode == "serial":
        link = SerialLink(dev["port"], dev["baud"], dev["data_bits"], dev["stop_bits"])
    else:
        raise SystemExit(f"Unknown device.mode {mode!r}")
    return Teletype(link, factory, width=prn["width"], cr_fill=prn["cr_fill"],
                    echo_input=dev["echo_input"],
                    stop_on_break=dev["stop_on_break"] and mode == "serial",
                    bell=config.get("bell"), tear_lines=prn.get("tear_lines", True),
                    tear_feed=prn.get("tear_feed", 6),
                    answerback=config["station"]["answerback"] or telex_answerback(config)
                    or config["station"]["name"])
