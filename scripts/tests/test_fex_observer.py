import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("observer", ROOT / "scripts/ci/watch-fex-switch.py")
observer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(observer)


class FEXObserverTests(unittest.TestCase):
    def test_only_known_frames_leave_private_report(self):
        report = """Path: private
Call graph:
    92 Thread_182 private
      92 start_main_thread  (in ntdll.so) + 32 [0x123]
        92 secret  (in private.dll)
          92 secret  (in OpenGL)
            92 server_wait  (in ntdll.so)
              92 read  (in libsystem_kernel.dylib)
Total number in stack
    92 Thread_10
      92 poll  (in private.dll)
"""
        self.assertEqual(observer.stacks(report), [
            ("start_main_thread > ? > OpenGL > server_wait > read", 1)])
        self.assertEqual(observer.stacks("private"), [])

    def test_samples_only_stalled_direct_child_twice_across_exec(self):
        child = Mock(pid=24)
        child.poll.side_effect = [None] * 5 + [0]
        events = []
        with patch.object(observer.time, "sleep"), \
                patch.object(observer.time, "monotonic", side_effect=[0, 1, 8, 10, 20, 26]), \
                patch.object(observer, "snapshot", side_effect=[
                    [(35, 24, name), (36, 25, "reg.exe")] for name in
                    ["wine", "wine", "wine", "reg.exe", "reg.exe"]]), \
                patch.object(observer, "capture", return_value={}) as sample:
            observer.observe(child, ROOT, events.append)
        self.assertEqual([call.args for call in sample.call_args_list], [(35,), (35,)])
        self.assertEqual([e["elapsed"] for e in events if "elapsed" in e], [9, 19])

    def test_only_signed_boot_service_is_sampled(self):
        child = Mock(pid=24)
        child.poll.side_effect = [None, None, 0]
        rows = [(35, 24, "wine"), (36, 1, "wineboot.exe"), (37, 1, "wineboot.exe")]
        maps = [Mock(stdout=b"n/other/WineFEX/bin/wine"),
                Mock(stdout=b"n/app/Contents/Resources/WineFEX/bin/wine")]
        events = []
        with (patch.object(observer.time, "sleep"),
              patch.object(observer.time, "monotonic", side_effect=[0, 1, 10]),
              patch.object(observer, "snapshot", return_value=rows),
              patch.object(observer.subprocess, "run", side_effect=maps),
              patch.object(observer, "capture", return_value={}) as sample):
            observer.observe(child, Path("/app/Contents"), events.append)
        self.assertEqual([call.args for call in sample.call_args_list], [(35,), (37,)])
        self.assertEqual(events[-1]["fex_services"], {"wineboot.exe": 1})

    def test_tool_timeouts_do_not_hide_later_cold_start(self):
        child = Mock(pid=24)
        child.poll.side_effect = [None] * 5 + [1]
        first = [(35, 24, "wine"), (36, 1, "wineboot.exe")]
        second = [(40, 24, "reg.exe")]
        timeout = observer.subprocess.TimeoutExpired("private", 2)
        events = []
        with (patch.object(observer.time, "sleep"),
              patch.object(observer.time, "monotonic", side_effect=[0, 1, 10, 50, 59]),
              patch.object(observer, "snapshot", side_effect=[first, first, timeout, second, second]),
              patch.object(observer.subprocess, "run", side_effect=timeout),
              patch.object(observer, "capture", side_effect=[timeout, {"threads": []}])):
            observer.observe(child, ROOT, events.append)
        for key in ("ps_error", "sample_error", "lsof_error"):
            self.assertTrue(any(e.get(key) == "TimeoutExpired" for e in events))
        self.assertNotIn("private", str(events))
        self.assertTrue(any(e.get("pid") == 40 and "threads" in e for e in events))

    def test_observer_failure_preserves_signed_exit_and_arguments(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(observer.subprocess, "Popen") as spawn:
            spawn.return_value.wait.return_value = 7
            command = ["signed-python", "-I", "-B", "runtime", "switch-fex"]
            self.assertEqual(observer.main(command, Path(directory), ROOT), 7)
            spawn.assert_called_once_with(command)
