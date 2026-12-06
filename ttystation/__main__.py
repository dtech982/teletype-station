"""Command line: ttystation [station|diag|print|ports] ..."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from . import __version__
from .config import build_teletype, load_config
from .relay_client import lan_address


def _setup_logging(config: dict) -> None:
    log_dir = Path(config["station"]["log_dir"])
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_dir / "station.log")],
    )


RELAY_SIGN_UP_FILE = "relay-station.json"


def _relay(args: argparse.Namespace) -> int:
    """ttystation relay ban ID: the relay's owner turns a station away."""
    import getpass
    import json
    import urllib.error
    import urllib.request
    from .config import default_config_path
    path = Path(args.config) if args.config else default_config_path()
    config, _ = load_config(str(path) if path.is_file() else None)
    token = os.environ.get("EXCHANGE_OWNER_TOKEN") or \
        getpass.getpass("Owner token (EXCHANGE_OWNER_TOKEN in Vercel; not shown): ")
    if not token.strip():
        print("Turning a station away needs the owner's token.")
        return 1
    request = urllib.request.Request(
        config["relay"]["url"].rstrip("/") + "/api/station",
        data=json.dumps({"action": "ban", "station": args.station}).encode(), method="POST",
        headers={"Authorization": f"Bearer {token.strip()}", "Content-Type": "application/json",
                 "User-Agent": "ttystation"})
    try:
        with urllib.request.urlopen(request, timeout=10):
            pass
    except urllib.error.HTTPError as exc:
        try:
            message = json.load(exc).get("error", "")
        except Exception:
            message = ""
        print(f"Not done: {message or exc.code}")
        return 1
    except OSError as exc:
        print(f"The relay could not be reached: {exc}")
        return 1
    print(f"Station {args.station} is turned away from the relay.")
    return 0


def _relay_identity(config: dict) -> tuple[str, str]:
    """This station's relay sign-up: from config.toml, or for a station with
    no settings file, from the cache folder."""
    relay = config["relay"]
    if relay["station_id"] and relay["station_key"]:
        return relay["station_id"], relay["station_key"]
    import json
    try:
        saved = json.loads((Path(config["station"]["cache_dir"]) / RELAY_SIGN_UP_FILE).read_text())
        return str(saved["station_id"]), str(saved["station_key"])
    except (OSError, ValueError, KeyError, TypeError):
        return "", ""


def _relay_identity_saver(config: dict):
    """Keep this station's relay sign-up in config.toml (next to the telex key),
    so it is the same station after a restart."""
    def save(station_id: str, station_key: str) -> None:
        config["relay"]["station_id"], config["relay"]["station_key"] = station_id, station_key
        path = (config.get("runtime") or {}).get("config_path")
        if path and Path(path).is_file():
            from .tomledit import update_toml
            path = Path(path)
            path.write_text(update_toml(path.read_text(), {("relay", "station_id"): station_id,
                                                           ("relay", "station_key"): station_key}))
            return
        import json
        import os
        cache = Path(config["station"]["cache_dir"])
        cache.mkdir(parents=True, exist_ok=True)
        file = cache / RELAY_SIGN_UP_FILE
        file.write_text(json.dumps({"station_id": station_id, "station_key": station_key}))
        os.chmod(file, 0o600)
    return save


def _start_web(config: dict, args: argparse.Namespace) -> dict:
    """Set up photo printing. Returns the services the photo program needs:
    "relay" (the hosted site, if configured) and "jobs"/"url" (this computer's
    own page, the Wi-Fi fallback), or {} if photo printing is off.
    Messages go to stderr so they stay out of the simulated Teletype output."""
    web, relay_cfg = config["web"], config["relay"]
    if args.no_web or not web["enabled"] or "photo" not in config["station"]["programs"]:
        return {}
    from .jobs import JobBoard, Limits

    photo, printer = config["photo"], config["printer"]
    limits = Limits(max_cols=printer["width"], max_lines=photo["max_lines"],
                    max_seconds=photo["max_minutes"] * 60, variant=printer["code"],
                    cr_fill=printer["cr_fill"])
    services: dict = {}

    use_relay = bool(relay_cfg["enabled"] and relay_cfg["url"])
    if use_relay:
        from .relay_client import RelayBoard
        station_id, station_key = _relay_identity(config)
        relay = RelayBoard(relay_cfg["url"], relay_cfg["token"], limits,
                           check_timeout=relay_cfg["check_seconds"],
                           poll_seconds=relay_cfg["poll_seconds"],
                           offline_after=relay_cfg["offline_after"],
                           station_id=station_id, station_key=station_key,
                           save_identity=_relay_identity_saver(config))
        services["relay"] = relay
        state = ("reachable" if relay.healthy() else
                 f"NOT usable now: {relay.problem} (Wi-Fi fallback will be used)")
        print(f"[relay] {relay_cfg['url']}: {state}", file=sys.stderr)

    # This computer's own page: the fallback when there is a relay
    port = args.web_port or web["port"]
    host = web["host"]
    if use_relay and relay_cfg["lan_fallback"] and host == "127.0.0.1":
        host = "0.0.0.0"  # phones on the Wi-Fi must reach it
    try:
        from .webserver import start_in_thread
    except ImportError:
        print("[web] local photo page is off: install it with  pip install -e \".[web]\"", file=sys.stderr)
        return services
    board = JobBoard(limits)
    if start_in_thread(board, host, port) is None:
        print(f"[web] could not start the local photo page on port {port} (in use?). "
              f"Try --web-port.", file=sys.stderr)
        return services
    url = web["public_url"]
    if not url:
        lan = lan_address() if host == "0.0.0.0" else None
        url = f"http://{lan}:{port}" if lan else f"http://localhost:{port}"
    print(f"[web] local photo page: http://localhost:{port}"
          + (f"  (Wi-Fi: {url})" if "localhost" not in url else ""), file=sys.stderr)
    services.update(jobs=board, url=url)
    return services


def _calibrate(config: dict, path: Path | None, args: argparse.Namespace) -> int:
    from .calibration import STEPS, Calibration, calibration_path
    names = [n.strip() for n in args.steps.split(",")] if args.steps else list(STEPS)
    unknown = [n for n in names if n not in STEPS]
    if unknown:
        print(f"Unknown steps: {', '.join(unknown)}. Use 'ttystation calibrate --list'.")
        return 1
    names = [n for n in STEPS if n in names]  # each step relies on the ones before it
    cal = Calibration(config, lambda cfg: build_teletype(cfg, force_sim=args.sim, fast=args.fast),
                      calibration_path(config, path))
    try:
        saved = cal.run(names)
    except (KeyboardInterrupt, EOFError):
        try:
            cal.tty.recover("--- CALIBRATION STOPPED ---")
        except Exception:
            pass
        cal.write_log()
        print("\n[calibrate] stopped. Nothing was saved.")
        return 1
    finally:
        cal.tty.close()
    return 0 if saved else 1


def _setup(args: argparse.Namespace) -> int:
    from .doctor import run_doctor
    from .wizard import Setup
    from .config import default_config_path
    path = Path(args.config) if args.config else default_config_path()
    wizard = Setup(path, lambda cfg: build_teletype(cfg, force_sim=args.sim, fast=args.fast),
                   run_doctor=lambda cfg, p: run_doctor(cfg, p))
    if not wizard.run():
        return 0
    return main(["station", "--config", str(path)] + (["--sim"] if args.sim else []))


def _update(args: argparse.Namespace) -> int:
    """ttystation update: the same update as UPDATE on the Teletype, here."""
    from . import service
    from .update import update

    def confirm(question: str) -> bool:
        if args.yes:
            return True
        return input(f"{question.capitalize()} [Y/n] ").strip().lower() not in ("n", "no")

    def tick() -> None:
        print(".", end="", flush=True)

    result = update(say=lambda text: print(text.capitalize()), show=lambda line: print(f"  {line}"),
                    tick=tick, confirm=confirm)
    if result != "updated":
        return 0 if result in ("current", "cancelled") else 1
    if service.is_installed():
        print("Restarting the station's service so it runs the new version...")
        return service.restart()
    print("If the station is running, quit it and start it again to use the new version.")
    return 0


def _telex(args: argparse.Namespace) -> int:
    """ttystation telex join|status|enquiry|directory|note|remove."""
    from .config import default_config_path
    from .telex import AREAS, Directory, TelexClient, TelexError, exchange_url, show_number
    from .exchange import normal_number
    from .programs.telex import directory_line
    from .tomledit import update_toml
    path = Path(args.config) if args.config else default_config_path()
    config, found = load_config(str(path) if path.is_file() else None)
    t = config["telex"]
    url = exchange_url(config)
    rest = args.words
    try:
        if args.action == "join":
            if t["number"] and t["key"]:
                client = TelexClient.from_config({**config, "telex": {**t, "enabled": True}})
                try:
                    gone = client is None  # a number that is not a telex number at all
                    if client is not None:
                        client.whoami()
                except TelexError as exc:
                    gone = exc.status in (401, 404)  # the exchange no longer knows this number
                    if not gone:
                        raise
                if not gone:
                    print(f"This station is already on the telex network as {t['number']}.\n"
                          "To start again with a new number: ttystation telex leave, then join.")
                    return 1
                print(f"{t['number']} is no longer on the exchange. Joining with a new number.")
            if found is None:
                print(f"No settings found at {path}. Run ttystation setup first.")
                return 1
            from .exchange import MAX_ANSWERBACK, MAX_FIELD, clean_text
            for label, value, limit in (("--name", args.name, MAX_FIELD), ("--place", args.place, MAX_FIELD),
                                        ("--answerback", args.answerback, MAX_ANSWERBACK - 5)):
                if value and len(clean_text(value, 10_000)) > limit:
                    extra = " (the station's 4 figures and a space go in front)" if label == "--answerback" else ""
                    print(f"{label} is too long: at most {limit} characters{extra}.")
                    return 1
            area = args.area
            if area is None:
                print("Telex area codes:")
                for code, region in AREAS.items():
                    print(f"  {code}  {region}")
                try:
                    area = input("Area code for this station: ").strip()
                except EOFError:
                    area = ""
            if area not in AREAS:
                print(f"Choose one of the area codes: {', '.join(AREAS)}")
                return 1
            profile = {"name": args.name or t["name"] or config["station"]["name"],
                       "place": args.place or t["place"] or config["weather"]["place"],
                       "answerback": args.answerback or "", "listed": t["listed"],
                       "accept": t["accept"], "approved": t["approved"], "block": t["block"]}
            record = TelexClient(url).join(area, profile)
            number = show_number(record["number"])
            found.write_text(update_toml(found.read_text(), {
                ("telex", "number"): number, ("telex", "key"): record["key"],
                ("telex", "answerback"): record["answerback"]}))
            print(f"This station is telex {number}, answerback {record['answerback']}, "
                  f"on the exchange at {url}.\n"
                  f"Number, answerback and secret key were saved in {found}. "
                  "Keep the key out of git and do not share it.\n"
                  "Restart the station: TELEX is now on its menu.")
            return 0
        if args.action == "inbox":
            from datetime import datetime
            from .telex import Received, telex_header
            from .text import stamp
            copies = Received.for_config(config).items()
            keep, days = t["keep"], t["keep_days"]
            if not copies:
                print("No copies of received telexes are kept here." if not keep else
                      f"No received telexes kept here (the last {keep}, up to {days} days, are kept).")
                return 0
            print(f"Received telexes kept here: {len(copies)} (the last {keep}, up to {days} days), "
                  "oldest first.\n")
            for item in reversed(copies):
                print("\n".join(telex_header(item, t["answerback"])))
                print(f"Printed here {stamp(datetime.fromtimestamp(item['printed_here']))}\n")
                print(item["text"])
                print("\nNNNN\n")
            return 0
        if args.action in ("held", "decline"):
            from datetime import datetime
            from .telegrams import Held
            from .text import stamp
            held = Held.for_config(config)
            items = held.items()
            if args.action == "held":
                if not items:
                    print("No web telegrams are waiting.")
                    return 0
                print(f"Web telegrams waiting for the operator: {len(items)}, oldest first.\n")
                for n, item in enumerate(items, 1):
                    when = stamp(datetime.fromtimestamp(item["sent"])) if item.get("sent") else ""
                    print(f"{n}. {when}  receipt {item['ref']}")
                    print(f"   TO {item.get('to_name') or 'ANYONE'}: {item['text']} "
                          f"FROM {item.get('sender') or 'NO NAME'}\n")
                print("Print one at the Teletype (SETTINGS, TELEX, G), or: ttystation telex decline N")
                return 0
            if len(rest) != 1 or not rest[0].isdigit() or not 1 <= int(rest[0]) <= len(items):
                print(f"Which one? ttystation telex decline N, N from 1 to {len(items)}." if items
                      else "No web telegrams are waiting.")
                return 1
            item = items[int(rest[0]) - 1]
            held.remove(item["ref"])
            client = TelexClient.from_config(config)
            try:
                if client is not None:
                    client.telegram_report(item["ref"], "declined")
            except TelexError as exc:
                print(f"(The exchange could not be told: {exc}. The sender's page will go on "
                      "saying it is held.)")
            print(f"Declined the telegram to {item.get('to_name') or 'ANYONE'} (receipt {item['ref']}).")
            return 0
        if args.action == "leave":
            client = TelexClient.from_config({**config, "telex": {**t, "enabled": True}})
            if client is None or found is None:
                print("This station is not on the telex network.")
                return 1
            number = show_number(normal_number(t["number"]))
            print(f"This takes {number} off the telex network for good. The number is retired:\n"
                  "no station can have it again, this one included. Telexes waiting for it are lost.")
            if input(f"To leave, type the number ({number}): ").replace(" ", "") != normal_number(t["number"]):
                print("Not the same number. Nothing changed.")
                return 1
            try:
                client.leave()
            except TelexError as exc:
                if exc.status != 401:  # 401: the exchange no longer knows it
                    raise
            found.write_text(update_toml(found.read_text(), {
                ("telex", "number"): "", ("telex", "key"): "", ("telex", "answerback"): ""}))
            print(f"{number} has left the network, and is cleared from {found}.\n"
                  "Join again with a new number: ttystation telex join")
            return 0
        if args.action == "remove":
            number = normal_number(" ".join(rest))
            if not number:
                print("Which number? For example: ttystation telex remove 910 4271")
                return 1
            if normal_number(t["number"] or "") == number:
                print("That is this station's own number: use ttystation telex leave.")
                return 1
            import getpass
            token = os.environ.get("EXCHANGE_OWNER_TOKEN") or \
                getpass.getpass("Exchange owner token (EXCHANGE_OWNER_TOKEN in Vercel; not shown): ")
            if not token.strip():
                print("Removing another station needs the exchange owner's token.")
                return 1
            TelexClient(url).remove(number, token.strip())
            print(f"{show_number(number)} was removed from the telex network for good.")
            return 0
        if args.action in ("directory", "note"):
            directory = Directory.for_config(config)
            if args.action == "note":
                number = normal_number(" ".join(rest[:2])) or normal_number(rest[0] if rest else "")
                words = rest[2:] if normal_number(" ".join(rest[:2])) else rest[1:]
                if not number:
                    print('Which number? For example: ttystation telex note 910 4271 "AUNT RUTH"')
                    return 1
                if not directory.note(number, " ".join(words).upper()[:30]):
                    print(f"{show_number(number)} is not in this station's directory.")
                    return 1
                print(f"Note saved for {show_number(number)}.")
                return 0
            entries = directory.listing()
            print(f"{len(entries)} station(s) in this station's directory ({directory.path}):")
            for number, entry in entries:
                print("  " + directory_line(number, entry, None))
            return 0
        client = TelexClient.from_config(config)
        if client is None:
            print("This station is not on the telex network. Join with: ttystation telex join")
            return 1
        if args.action == "status":
            me = client.whoami()
            print(f"Telex {show_number(me['number'])}, answerback {me['answerback']}, on {url}.\n"
                  f"Name {me['name']}, place {me['place'] or '-'}; "
                  f"{'listed' if me['listed'] else 'unlisted'}; accepts: {me['accept']}.")
            return 0
        if args.action == "enquiry":
            if not rest:
                print("Look for what? For example: ttystation telex enquiry MUSEUM")
                return 1
            stations = client.enquiry(" ".join(rest))
            print(f"{len(stations)} listed station(s) match:")
            for st in stations:
                print(f"  {show_number(st['number'])}  {st['answerback']:<20}  "
                      f"{st['name']}, {st['place']}  [{st['state']}]")
            return 0
    except TelexError as exc:
        print(f"Telex: {exc}")
        return 1
    return 1

def _service(args: argparse.Namespace) -> int:
    from . import service
    from .config import default_config_path
    if args.action == "uninstall":
        return service.uninstall()
    if args.action == "status":
        return service.status()
    if args.action == "restart":
        return service.restart()
    path = Path(args.config) if args.config else default_config_path()
    if not path.is_file():
        print(f"No settings found at {path}. Run ttystation setup first.")
        return 1
    config, _ = load_config(str(path))
    if args.action == "install":
        return service.install(config, path)
    with service.KeepAwake():  # run
        return service.supervise(service.station_command(path.resolve()),
                                 Path(config["station"]["log_dir"]) / "service.log")


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="path to config.toml")
    common.add_argument("--sim", action="store_true", help="use the on-screen simulator even if serial is configured")
    common.add_argument("--fast", action="store_true", help="simulator prints instantly instead of at 60 WPM")

    parser = argparse.ArgumentParser(prog="ttystation", description="Interactive station for a Baudot Teletype.")
    parser.add_argument("--version", action="version", version=f"ttystation {__version__}")
    sub = parser.add_subparsers(dest="command")
    station = sub.add_parser("station", parents=[common], help="run the visitor menu (default)")
    station.add_argument("--web-port", type=int, help="port for the photo web page (default from config, 8080)")
    station.add_argument("--no-web", action="store_true", help="do not start the photo web page")

    diag = sub.add_parser("diag", parents=[common], help="maintenance tests")
    diag.add_argument("--tests", help="comma-separated test names (default: all)")
    diag.add_argument("--auto", action="store_true", help="print every pattern without asking the operator")
    diag.add_argument("--list", action="store_true", help="list tests and exit")

    cal = sub.add_parser("calibrate", parents=[common],
                         help="measure the connected machine and save settings for it")
    cal.add_argument("--steps", help="comma-separated steps (default: all)")
    cal.add_argument("--list", action="store_true", help="list steps and exit")

    setup = sub.add_parser("setup", parents=[common],
                           help="guided setup: finds the port, writes config.toml, calibrates")

    doctor = sub.add_parser("doctor", help="check everything the station needs, with fixes")
    doctor.add_argument("--config", help="path to config.toml")
    doctor.add_argument("--offline", action="store_true", help="skip the internet checks")

    service = sub.add_parser("service", help="run the station unattended: start at login, restart if it stops")
    service.add_argument("action", choices=["install", "uninstall", "status", "restart", "run"])
    service.add_argument("--config", help="path to config.toml")

    pr = sub.add_parser("print", parents=[common], help="print text given as arguments or on stdin")
    pr.add_argument("text", nargs="*")

    sub.add_parser("ports", help="list serial ports on this computer")

    telex = sub.add_parser("telex", help="the telex network between stations: join, status, "
                                          "enquiry, directory, note, inbox, held, decline, leave")
    telex.add_argument("action", choices=["join", "status", "enquiry", "directory", "note", "inbox",
                                           "held", "decline", "leave", "remove"])
    telex.add_argument("words", nargs="*", help="enquiry: name or place; note: number and note; "
                                                "decline: the number 'held' lists; "
                                                "remove (the exchange's owner only, with "
                                                "EXCHANGE_OWNER_TOKEN): another station's number")
    telex.add_argument("--area", help="for join: the area code, e.g. 910")
    telex.add_argument("--name", help="for join: the name directory enquiry finds")
    telex.add_argument("--place", help="for join: e.g. 'SAN JOSE, CALIF.'")
    telex.add_argument("--answerback", help="for join: up to 15 characters (the 4 figures go in front); default from the name")
    telex.add_argument("--config", help="path to config.toml")

    relay = sub.add_parser("relay", help="the photo relay's owner: turn a station away")
    relay.add_argument("action", choices=["ban"])
    relay.add_argument("station", help="the station id, as the relay's log shows it")
    relay.add_argument("--config", help="path to config.toml")

    update = sub.add_parser("update", help="install the latest version from GitHub")
    update.add_argument("--yes", action="store_true", help="do not ask before installing")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version"):
        argv.insert(0, "station")
    args = _parser().parse_args(argv)

    if args.command == "ports":
        try:
            from serial.tools import list_ports
        except ImportError:
            print("pyserial is not installed: pip install pyserial")
            return 1
        ports = list(list_ports.comports())
        if not ports:
            print("No serial ports found. Is the converter plugged in?")
        for p in ports:
            print(f"{p.device:<20} {p.description}  [{p.hwid}]")
        return 0

    if args.command == "diag" and args.list:
        from .diagnostics import TESTS
        for name, test in TESTS.items():
            print(f"{name:<10} {test.title}: {test.purpose}")
        return 0

    if args.command == "calibrate" and args.list:
        from .calibration import STEPS
        for name, step in STEPS.items():
            print(f"{name:<10} {step.title}: {step.purpose}")
        return 0

    if args.command == "setup":
        return _setup(args)
    if args.command == "update":
        return _update(args)
    if args.command == "relay":
        return _relay(args)
    if args.command == "telex":
        return _telex(args)
    if args.command == "service":
        return _service(args)

    config, path = load_config(args.config)
    if args.command == "doctor":
        from .doctor import run_doctor
        return run_doctor(config, path, offline=args.offline)
    for problem in config["problems"]:
        print(f"[config] {problem}", file=sys.stderr)
    _setup_logging(config)
    logging.getLogger(__name__).info("starting %s (version %s) with config %s", args.command,
                                     __version__, path or "defaults")
    if args.command == "calibrate":
        return _calibrate(config, path, args)
    from .calibration import startup_notice
    notice = startup_notice(config, args.sim)
    if notice:
        print(notice, file=sys.stderr)
    if args.command == "station":
        config["runtime"] = {"config_path": path, "photo_url": None, "argv": argv}
    from . import trial
    trying = args.command == "station" and trial.pending(config)
    try:
        tty = build_teletype(config, force_sim=args.sim, fast=args.fast)
    except (Exception, SystemExit):
        if not trying:
            raise
        trial.restore(config)  # new machine settings that do not even open: put back the old
        from .update import restart
        return restart(argv)
    if trying and not trial.confirm(tty, config):
        tty.close()
        from .update import restart
        return restart(argv)

    try:
        if args.command == "station":
            from .programs import build_menu, load_programs
            from .station import Station
            from .update import RestartRequested, restart
            services = _start_web(config, args)
            from .telex import Directory, Mailroom, Received, TelexClient
            telex = TelexClient.from_config(config)
            mail = None
            from .telegrams import Held
            services["telex_received"] = Received.for_config(config)
            services["telegrams_held"] = Held.for_config(config)
            if telex is not None:
                services["telex"] = telex
                services["telex_directory"] = Directory.for_config(config)
                mail = Mailroom(config, telex, services["telex_directory"],
                                received=services["telex_received"],
                                held=services["telegrams_held"])
            # For DOCTOR typed at the menu: what the running station has set up.
            config["runtime"]["photo_url"] = services.get("url")
            programs = load_programs(config, services)
            idle = None
            if config["idle"]["enabled"] and "news" in config["station"]["programs"] \
                    and config["news"].get("feeds"):
                from .idle import IdleMode
                idle = IdleMode(config)
            try:
                Station(tty, config, programs, build_menu(config, programs), idle=idle, mail=mail,
                        services=services).run()
            except RestartRequested:
                logging.getLogger(__name__).info("restarting after an update")
                tty.close()
                return restart(argv)
        elif args.command == "diag":
            from .diagnostics import TESTS, run_diagnostics
            names = [n.strip() for n in args.tests.split(",")] if args.tests else list(TESTS)
            unknown = [n for n in names if n not in TESTS]
            if unknown:
                print(f"Unknown tests: {', '.join(unknown)}. Use 'ttystation diag --list'.")
                return 1
            run_diagnostics(tty, config, names, ask=not args.auto)
        elif args.command == "print":
            text = " ".join(args.text) if args.text else sys.stdin.read()
            try:
                tty.write(text)
                tty.start_line()
            except KeyboardInterrupt:
                tty.recover()
                print("\n[operator] printing stopped", file=sys.stderr)
    except (KeyboardInterrupt, EOFError):
        print("\n[station closed]")
    except OSError as exc:  # serial errors: the cable pulled out, the interface lost power
        print(f"\n[station] lost the connection to the Teletype: {exc}", file=sys.stderr)
        logging.getLogger(__name__).error("connection lost: %s", exc)
        return 1
    finally:
        tty.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
