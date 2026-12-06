"""Version numbers and updating, from the Teletype and the laptop."""

import copy
import sys
import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest import mock

from ttystation import __version__, service, update
from ttystation.baudot import BaudotCodec
from ttystation.config import DEFAULTS
from ttystation.net import FetchError
from ttystation.terminal import Teletype
from ttystation.update import RELEASE_SOURCE, RESTART_CODE, RestartRequested

from .test_core import KeyboardLink

NEWER = "99.0.0"


def init_file(version):
    return lambda url, timeout, agent, check=None: f'"""Doc."""\n\n__version__ = "{version}"\n'.encode()


class Updater:
    """Runs update() with stand-ins for the network and the installer."""

    def __init__(self, latest=NEWER, install_codes=(0,), versions=(NEWER,), confirm=True):
        self.said, self.shown, self.commands = [], [], []
        self.latest, self.install_codes = latest, list(install_codes)
        self.versions, self.answer = list(versions), confirm

    def get(self, url, timeout, agent, check=None):
        if isinstance(self.latest, Exception):
            raise self.latest
        return init_file(self.latest)(url, timeout, agent)

    def run(self, command, show, tick):
        self.commands.append(command)
        show("Installed 1 package")
        return self.install_codes.pop(0)

    def __call__(self, kind="uv"):
        with mock.patch.object(update, "find_uv", return_value="/bin/uv"):
            return update.update(self.said.append, self.shown.append, tick=lambda: None,
                                 confirm=lambda q: self.answer, get=self.get, run=self.run,
                                 kind=kind, verify=lambda: self.versions.pop(0))


class VersionTests(unittest.TestCase):
    def test_versions_compare_as_numbers(self):
        self.assertGreater(update.version_key("0.10.0"), update.version_key("0.9.9"))
        self.assertEqual(update.version_key("1.2.3"), (1, 2, 3))

    def test_version_is_one_number(self):
        import tomllib
        project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())["project"]
        self.assertIn("version", project["dynamic"])  # read from ttystation/__init__.py
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")

    def test_latest_version_read_from_github_file(self):
        self.assertEqual(update.latest_version(get=init_file("1.4.0")), "1.4.0")
        with self.assertRaises(FetchError):
            update.latest_version(get=lambda *a, **k: b"nothing here")

    def test_install_kind(self):
        root = Path(tempfile.mkdtemp())
        (root / "pkg").mkdir()
        self.assertEqual(update.install_kind(root / "pkg", "/usr"), "pip")
        (root / ".git").mkdir()
        self.assertEqual(update.install_kind(root / "pkg", "/usr"), "git")
        self.assertEqual(update.install_kind(Path(tempfile.mkdtemp()) / "pkg",
                                             "/home/a/.local/share/uv/tools/ttystation"), "uv")


class UpdateTests(unittest.TestCase):
    def test_already_current(self):
        u = Updater(latest=__version__)
        self.assertEqual(u(), "current")
        self.assertEqual(u.commands, [])

    def test_unreachable(self):
        u = Updater(latest=FetchError("timed out"))
        self.assertEqual(u(), "failed")
        self.assertIn("COULD NOT REACH THE UPDATE SERVER (timed out).", u.said)

    def test_declined_changes_nothing(self):
        u = Updater(confirm=False)
        self.assertEqual(u(), "cancelled")
        self.assertEqual(u.commands, [])

    def test_installs_and_checks_the_new_version(self):
        u = Updater()
        self.assertEqual(u(), "updated")
        self.assertEqual(u.commands[0][:4], ["/bin/uv", "tool", "install", "--force"])
        self.assertEqual(u.shown, ["Installed 1 package"])  # the installer's progress is passed on
        self.assertIn(f"UPDATE COMPLETE: VERSION {NEWER} IS INSTALLED.", u.said)

    def test_failed_install_keeps_old_version(self):
        u = Updater(install_codes=[1])
        self.assertEqual(u(), "failed")
        self.assertIn(f"UPDATE FAILED. THIS STATION STILL RUNS VERSION {__version__}.", u.said)

    def test_broken_new_version_is_rolled_back(self):
        u = Updater(install_codes=[0, 0], versions=[None, __version__])
        self.assertEqual(u(), "failed")
        self.assertEqual(u.commands[1][-1], RELEASE_SOURCE.format(version=__version__))
        self.assertIn(f"VERSION {__version__} IS BACK IN PLACE.", u.said)

    def test_git_clone_pulls(self):
        u = Updater()
        u("git")
        self.assertEqual(u.commands[0][-2:], ["pull", "--ff-only"])

    def test_paper_gets_the_milestones(self):
        output = ["Resolved 16 packages in 397ms", "Building ttystation @ https://github.com/x/main.zip",
                  "Prepared 1 package in 141ms", "Uninstalled 1 package in 3ms",
                  "Installed 16 packages in 9ms", " + anyio==4.16.0", " - ttystation==0.1.9",
                  " + ttystation==0.2.0 (from https://github.com/x/main.zip)",
                  "Installed 1 executable: ttystation", "error: Failed to fetch"]
        self.assertEqual([b for b in map(update.brief, output) if b], [
            "Resolved 16 packages", "Building ttystation", "Prepared 1 package",
            "Uninstalled 1 package", "Installed 16 packages", "REMOVED ttystation 0.1.9",
            "INSTALLED ttystation 0.2.0", "error: Failed to fetch"])

    def test_installer_output_and_ticks(self):
        shown, ticks = [], []
        code = update.run_command(
            [sys.executable, "-c", "import time; print('one', flush=True); time.sleep(0.8); print('two')"],
            shown.append, lambda: ticks.append(1), tick_seconds=0.2)
        self.assertEqual((code, shown), (0, ["one", "two"]))
        self.assertTrue(ticks)


class TeletypeCommandTests(unittest.TestCase):
    def run_station(self, typed, result="updated", code=""):
        from ttystation.programs import build_menu, load_programs
        from ttystation.station import Station
        config = copy.deepcopy(DEFAULTS)
        config["station"]["operator_code"] = code
        programs = load_programs(config)
        link = KeyboardLink(typed)
        tty = Teletype(link, partial(BaudotCodec), stop_on_break=True)
        self.calls = []
        self.installed = False

        def fake_update(say, show, tick, confirm, check, installing):
            self.calls.append(confirm)
            say("VERSION 9.9.9 IS AVAILABLE.")
            if not confirm("INSTALL VERSION 9.9.9?"):
                say("UPDATE CANCELLED. NOTHING WAS CHANGED.")
                return "cancelled"
            self.installed = True
            with installing():
                self.assertFalse(tty.stop_on_break)  # BREAK cannot cut an install short
            say("CHECKING FOR A NEW VERSION...")
            return result

        original = tty.read_line

        def read_line(*args, **kwargs):
            if not link.lines:
                raise EOFError
            return original(*args, **kwargs)
        tty.read_line = read_line
        self.raised = None
        with mock.patch("ttystation.station.update", fake_update):
            try:
                Station(tty, config, programs, build_menu(config, programs)).run()
            except (EOFError, RestartRequested) as exc:
                self.raised = exc
        return BaudotCodec().decode(bytes(link.sent))

    def test_banner_and_version_command_show_the_version(self):
        out = self.run_station(["VERSION"])
        self.assertIn(f"SOFTWARE VERSION {__version__}", out)
        self.assertIn(f"TELETYPE STATION SOFTWARE, VERSION {__version__}.", out)

    def test_update_restarts_the_station(self):
        out = self.run_station(["UPDATE", "YES", "TTY1"], code="tty1")
        self.assertIsInstance(self.raised, RestartRequested)
        self.assertIn("RESTARTING WITH THE NEW VERSION...", out)

    def test_nothing_new_returns_to_the_menu(self):
        out = self.run_station(["UPDATE", "YES", "TTY1"], result="current", code="tty1")
        self.assertIsInstance(self.raised, EOFError)
        self.assertEqual(out.count("  A  ABOUT THIS MACHINE"), 2)

    def test_anyone_may_ask_but_installing_takes_the_code(self):
        out = self.run_station(["UPDATE", "NO"], code="tty1")
        self.assertIn("VERSION 9.9.9 IS AVAILABLE.", out)  # no code needed to ask
        self.assertNotIn("OPERATOR CODE", out)
        self.assertFalse(self.installed)
        out = self.run_station(["UPDATE", "YES", "WRONG"], code="tty1")
        self.assertIn("OPERATOR CODE: ", out)
        self.assertIn("UPDATE CANCELLED. NOTHING WAS CHANGED.", out)
        self.assertFalse(self.installed)
        self.run_station(["UPDATE", "YES", "TTY1"], code="tty1")  # the Teletype types capitals only
        self.assertTrue(self.installed)

    def test_no_code_set_no_install_from_the_teletype(self):
        out = self.run_station(["UPDATE", "YES"])
        self.assertIn("INSTALLING AN UPDATE FROM THE TELETYPE NEEDS AN OPERATOR CODE", out)
        self.assertFalse(self.installed)


class SupervisorRestartTests(unittest.TestCase):
    def test_updated_station_restarts_at_once(self):
        log = Path(tempfile.mkdtemp()) / "service.log"
        pauses = []
        code = service.supervise(
            [sys.executable, "-c", f"import os,sys; assert os.environ['{update.SUPERVISED}']; sys.exit({RESTART_CODE})"],
            log, sleep=pauses.append, max_runs=2)
        self.assertEqual((code, pauses), (RESTART_CODE, []))
        self.assertIn("starting the new version", log.read_text())


if __name__ == "__main__":
    unittest.main()
