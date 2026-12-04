"""Command line: ttystation [station|diag|print|ports] ..."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .config import build_teletype, load_config


def _setup_logging(config: dict) -> None:
    log_dir = Path(config["station"]["log_dir"])
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_dir / "station.log")],
    )


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="path to config.toml")
    common.add_argument("--sim", action="store_true", help="use the on-screen simulator even if serial is configured")
    common.add_argument("--fast", action="store_true", help="simulator prints instantly instead of at 60 WPM")

    parser = argparse.ArgumentParser(prog="ttystation", description="Interactive station for a Baudot Teletype.")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("station", parents=[common], help="run the visitor menu (default)")

    diag = sub.add_parser("diag", parents=[common], help="maintenance tests")
    diag.add_argument("--tests", help="comma-separated test names (default: all)")
    diag.add_argument("--auto", action="store_true", help="print every pattern without asking the operator")
    diag.add_argument("--list", action="store_true", help="list tests and exit")

    pr = sub.add_parser("print", parents=[common], help="print text given as arguments or on stdin")
    pr.add_argument("text", nargs="*")

    sub.add_parser("ports", help="list serial ports on this computer")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0].startswith("-") and argv[0] not in ("-h", "--help"):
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

    config, path = load_config(args.config)
    _setup_logging(config)
    logging.getLogger(__name__).info("starting %s with config %s", args.command, path or "defaults")
    tty = build_teletype(config, force_sim=args.sim, fast=args.fast)

    try:
        if args.command == "station":
            from .programs import load_programs
            from .station import Station
            Station(tty, config, load_programs(config)).run()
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
            tty.write(text)
            tty.start_line()
    except (KeyboardInterrupt, EOFError):
        print("\n[station closed]")
    finally:
        tty.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
