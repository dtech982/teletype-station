"""Finding and opening the serial port of the Teletype interface."""

from __future__ import annotations

import sys


def list_ports() -> dict[str, str]:
    """Serial ports on this computer: {device: description}. On a Mac each
    USB adapter appears twice, as /dev/cu.X and /dev/tty.X; only the cu.
    one is right for this (tty. waits for a modem signal), so tty. is left
    out when its cu. twin exists."""
    try:
        from serial.tools import list_ports as lp
    except ImportError:
        return {}
    ports = {p.device: p.description or "" for p in lp.comports()}
    return {d: desc for d, desc in sorted(ports.items())
            if not (d.startswith("/dev/tty.") and "/dev/cu." + d[len("/dev/tty."):] in ports)}


def port_problem(port: str, baud: float = 45.45) -> str | None:
    """None if the port opens, otherwise what is wrong and what to do."""
    try:
        import serial
    except ImportError:
        return "pyserial is not installed. Run: pip install pyserial"
    try:
        s = serial.serial_for_url(port, baudrate=int(round(baud)), timeout=0.1)
        s.close()
        return None
    except serial.SerialException as exc:
        text = str(exc)
        lower = text.lower()
        if "busy" in lower or "access is denied" in lower and sys.platform == "win32":
            return (f"{port} is in use by another program. Close any other ttystation window, "
                    "serial monitor or terminal program using it.")
        if "permission" in lower:
            return (f"No permission to open {port}. On Linux, run: sudo usermod -aG dialout $USER "
                    "then log out and back in.")
        if "no such file" in lower or "could not open port" in lower or "not found" in lower:
            return f"{port} does not exist. Is the interface plugged in? Run: ttystation ports"
        return f"{port} could not be opened: {text}"
