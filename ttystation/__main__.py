"""Command line: ttystation [station|diag|print|ports] ..."""

from __future__ import annotations

import argparse
import logging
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

    use_relay = relay_cfg["enabled"] and relay_cfg["url"] and relay_cfg["token"]
    if relay_cfg["enabled"] and not relay_cfg["token"]:
        print("[relay] relay.token is not set in config.toml; using the local page only", file=sys.stderr)
    if use_relay:
        from .relay_client import RelayBoard
        relay = RelayBoard(relay_cfg["url"], relay_cfg["token"], limits,
                           check_timeout=relay_cfg["check_seconds"],
                           poll_seconds=relay_cfg["poll_seconds"],
                           offline_after=relay_cfg["offline_after"])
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
    tty = build_teletype(config, force_sim=args.sim, fast=args.fast)

    try:
        if args.command == "station":
            from .programs import build_menu, load_programs
            from .station import Station
            from .update import RestartRequested, restart
            services = _start_web(config, args)
            # For DOCTOR typed at the menu: what the running station has set up.
            config["runtime"] = {"config_path": path, "photo_url": services.get("url")}
            programs = load_programs(config, services)
            idle = None
            if config["idle"]["enabled"] and "news" in config["station"]["programs"] \
                    and config["news"].get("feeds"):
                from .idle import IdleMode
                idle = IdleMode(config)
            try:
                Station(tty, config, programs, build_menu(config, programs), idle=idle).run()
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
