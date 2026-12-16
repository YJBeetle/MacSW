import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("timeline", Path(__file__).resolve().parents[1] / "ci/runtime-timeline.py")
timeline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(timeline)


class TimelineTests(unittest.TestCase):
    def test_only_known_process_roles_and_no_paths(self):
        rows = timeline.processes("123 1 Ss /private/name/Contents/Resources/WineFEX/bin/wineserver\n"
                                  "456 123 R C:\\some folder\\services.exe\n"
                                  "999 1 S /private/unknown\n")
        self.assertEqual(rows[123]["runtime"], "fex")
        self.assertEqual(rows[456]["parent"], 123)
        self.assertNotIn(999, rows)
        self.assertNotIn("private", json.dumps(rows))

    def test_no_raw_addresses_or_other_output(self):
        rows = timeline.listeners("p7\ntIPv6\nn*:25734\np9\ntIPv4\nn192.0.2.5:1234\n")
        self.assertEqual(rows[0], dict(pid=7, family="IPv6", scope="any", port=25734))
        self.assertEqual(rows[1]["scope"], "other")
        self.assertNotIn("192.0", json.dumps(rows))

    def test_darwin_listener_protocols_are_scoped_to_service(self):
        ignored = ("tcp4 0 0 192.0.2.4.125734 *.* LISTEN\n"
                   "tcp6 0 0 ::1.25734 ::1.12345 ESTABLISHED\n"
                   "udp4 0 0 *.25734 *.* LISTEN\n")
        self.assertEqual(timeline.service_protocols(ignored), [])
        for label in ("tcp4", "tcp6", "tcp46"):
            self.assertEqual(timeline.service_protocols(ignored + f"{label} 0 0 *.25734 *.* LISTEN\n"), [label])

    def test_kernel_query_failure_keeps_process_and_socket_evidence(self):
        ps = subprocess.CompletedProcess([], 0, "77 1 S /private/name/wine\n")
        lsof = subprocess.CompletedProcess([], 0, "p77\ntIPv6\nn*:25734\n")
        with patch.object(subprocess, "run", side_effect=[ps, lsof, OSError("private")]):
            state = timeline.sample()
        self.assertEqual(state["processes"][77]["role"], "wine")
        self.assertEqual(state["listeners"][0]["pid"], 77)
        self.assertEqual(state["protocols_unavailable"], "OSError")
        self.assertNotIn("private", json.dumps(state))

    def test_lsof_failure_is_not_an_empty_listener_list(self):
        ps = subprocess.CompletedProcess([], 0, "")
        tcp = subprocess.CompletedProcess([], 0, "tcp46 0 0 *.25734 *.* LISTEN\n")
        with patch.object(subprocess, "run", side_effect=[ps, OSError("private"), tcp]):
            state = timeline.sample()
        self.assertEqual(state["service_protocols"], ["tcp46"])
        self.assertNotIn("listeners", state)
        self.assertEqual(state["listeners_unavailable"], "OSError")

    def test_observer_failure_preserves_failed_child_and_omits_argv(self):
        with tempfile.TemporaryDirectory() as d, patch.object(timeline, "sample", side_effect=subprocess.TimeoutExpired("private", 2)):
            path = Path(d) / "events.log"
            self.assertEqual(timeline.run(path, "test", [sys.executable, "-c", "exit(9)", "private"]), 9)
            rows = [json.loads(s) for s in path.read_text().splitlines()]
            self.assertNotIn("private", path.read_text())
            self.assertEqual(rows[0]["event"], "before")
            self.assertEqual(rows[-2]["status"], 9)
            self.assertEqual(rows[-1]["event"], "after")
            self.assertEqual(rows[-1]["unavailable"], "TimeoutExpired")
