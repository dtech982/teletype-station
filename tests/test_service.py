"""Unattended running: the supervisor and the service files."""

import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ttystation import service


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.counter = self.dir / "runs"
        self.counter.write_text("0")
        self.log = self.dir / "logs" / "service.log"
        self.pauses = []

    def command(self, fail_times):
        """A stand-in station that fails fail_times times, then quits cleanly."""
        code = (f"import pathlib,sys; p=pathlib.Path({str(self.counter)!r}); n=int(p.read_text())+1; "
                f"p.write_text(str(n)); print('run', n); sys.exit(3 if n <= {fail_times} else 0)")
        return [sys.executable, "-c", code]

    def test_restarts_after_failures_with_growing_pauses(self):
        code = service.supervise(self.command(3), self.log, sleep=self.pauses.append)
        self.assertEqual(code, 0)
        self.assertEqual(self.counter.read_text(), "4")
        self.assertEqual(self.pauses, [5, 10, 20])
        log = self.log.read_text()
        self.assertIn("exit code 3); restarting in 5 s", log)
        self.assertIn("quit normally; not restarting", log)
        self.assertIn("run 4", log)  # the station's own output is kept

    def test_long_runs_reset_the_pause(self):
        times = iter([0, 400, 400, 401, 401, 1000])  # first run long, second short
        service.supervise(self.command(2), self.log, sleep=self.pauses.append, clock=lambda: next(times))
        self.assertEqual(self.pauses, [5, 10])

    def test_pause_stops_growing(self):
        service.supervise(self.command(99), self.log, sleep=self.pauses.append, max_runs=8)
        self.assertEqual(self.pauses[-2:], [60, 60])


class ServiceFileTests(unittest.TestCase):
    path = Path("/Users/a b/TeletypeStation/config.toml")

    def test_runs_the_supervisor_with_this_python(self):
        cmd = service.supervisor_command(self.path)
        self.assertEqual(cmd[0], sys.executable)
        self.assertEqual(cmd[2:], ["ttystation", "service", "run", "--config", str(self.path)])

    def test_launchd_plist(self):
        data = plistlib.loads(service.launchd_plist(self.path, Path("/logs")))
        self.assertEqual(data["Label"], service.LABEL)
        self.assertTrue(data["RunAtLoad"])
        self.assertEqual(data["WorkingDirectory"], "/Users/a b/TeletypeStation")
        self.assertEqual(data["StandardErrorPath"], "/logs/service.log")

    @unittest.skipUnless(shutil.which("plutil"), "macOS only")
    def test_plist_is_valid_for_macos(self):
        f = Path(tempfile.mkdtemp()) / "x.plist"
        f.write_bytes(service.launchd_plist(self.path, Path("/logs")))
        self.assertEqual(subprocess.run(["plutil", "-lint", str(f)], capture_output=True).returncode, 0)

    def test_systemd_unit_quotes_paths_with_spaces(self):
        unit = service.systemd_unit(self.path)
        self.assertIn('"/Users/a b/TeletypeStation/config.toml"', unit)
        self.assertIn("Restart=on-failure", unit)
        self.assertIn("WantedBy=default.target", unit)

    def test_windows_task(self):
        cmd = service.schtasks_create(self.path)
        self.assertEqual(cmd[:4], ["schtasks", "/Create", "/TN", service.TASK])
        self.assertIn('"/Users/a b/TeletypeStation/config.toml"', cmd[5])
        self.assertIn("ONLOGON", cmd)

    def test_simulator_is_not_installed(self):
        said = []
        config = {"device": {"mode": "sim"}, "station": {"log_dir": "logs"}}
        self.assertEqual(service.install(config, self.path, say=said.append, run=None), 1)
        self.assertIn("simulator", said[0])


if __name__ == "__main__":
    unittest.main()
