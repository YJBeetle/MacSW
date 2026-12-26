"""Run both halves of patch 0036 without changing the host name or making DNS requests."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform == "darwin", "Darwin Wine helper")
class LocalResolverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        patch = Path(__file__).resolve().parents[2] / "patches/wine-crossover/0036-native-local-resolver.patch"
        subprocess.run(["git", "apply", "--include=include/wine/macsw_local.h", str(patch)],
                       check=True, cwd=cls.root)
        for program, flags in (("macsw-resolver", ["-DMACSW_RESOLVER_MAIN"]), ("client", [])):
            subprocess.run(["clang", "-O2", "-Wall", "-Wextra", "-Werror", "-Iinclude", *flags,
                            str(Path(__file__).with_name("wine_local_resolver.c")), "-o", program],
                           cwd=cls.root, check=True)

    def test_order_scope_and_more_than_one_pipe_buffer(self):
        for count in (1, 32, 33, 1024):
            with self.subTest(count=count):
                subprocess.run([self.root / "client", str(count)], check=True, timeout=10)

    def test_error_and_timeout_do_not_retry_in_wine(self):
        for scenario in ("error", "alarm", "stalled"):
            with self.subTest(scenario=scenario):
                subprocess.run([self.root / "client", scenario], check=True, timeout=10)
