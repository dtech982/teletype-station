"""Machine settings changed at the Teletype are tried before they are kept.

Changing the port, speed or code at the Teletype could leave the Teletype
unable to talk to the station, and a station with no screen would then be out
of reach. So, as a computer does with new display settings, the change is
tried: the station restarts with it and asks for OK on the Teletype. If OK
does not come within TRIAL_SECONDS (the paper is gibberish, or nothing
prints), the settings files are put back as they were and the station
restarts with the old settings.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

log = logging.getLogger(__name__)

TRIAL_SECONDS = 60
TRIAL_FILE = "machine-trial.json"


def trial_path(config: dict) -> Path:
    return Path(config["station"]["cache_dir"]) / TRIAL_FILE


def settings_files(config: dict) -> list[Path]:
    runtime = config.get("runtime") or {}
    files = [Path(runtime["config_path"])] if runtime.get("config_path") else []
    from .calibration import calibration_path
    files.append(calibration_path(config, files[0] if files else None))
    return files


def begin(config: dict) -> None:
    """Remember the settings files as they are now, before a machine change."""
    saved = {}
    for path in settings_files(config):
        saved[str(path)] = path.read_text() if path.is_file() else None
    path = trial_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"files": saved, "started": time.time()}))


def pending(config: dict) -> bool:
    return trial_path(config).is_file()


def restore(config: dict) -> None:
    """Put the settings files back as they were before the change."""
    path = trial_path(config)
    try:
        data = json.loads(path.read_text())
        for name, text in data.get("files", {}).items():
            file = Path(name)
            if text is None:
                file.unlink(missing_ok=True)
            else:
                file.write_text(text)
        log.warning("machine settings not confirmed at the Teletype: the previous ones are back")
    except (OSError, ValueError) as exc:
        log.error("could not put back the previous machine settings: %s", exc)
    path.unlink(missing_ok=True)


def keep(config: dict) -> None:
    trial_path(config).unlink(missing_ok=True)
    log.info("new machine settings confirmed at the Teletype")


def confirm(tty, config: dict, seconds: float = TRIAL_SECONDS) -> bool:
    """Ask for OK on the Teletype. True: keep the new settings. False: they
    have been put back, and the station must restart."""
    try:
        tty.start_line()
        tty.newline()
        tty.paragraph("NEW MACHINE SETTINGS. IF YOU CAN READ THIS, TYPE OK, THEN CAR RET, "
                      f"WITHIN {int(seconds)} SECONDS TO KEEP THEM. OTHERWISE THE PREVIOUS "
                      "SETTINGS COME BACK BY THEMSELVES.")
        answer = tty.read_line("OK? ", timeout=seconds)
    except Exception as exc:  # a link that does not work at all
        log.warning("machine trial: %s", exc)
        answer = None
    if answer and answer.replace(" ", "").startswith("OK"):
        keep(config)
        tty.line("KEPT.")
        return True
    restore(config)
    return False
