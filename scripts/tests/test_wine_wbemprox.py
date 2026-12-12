"""The patched WMI provider must reach the runtime that hosts SOLIDWORKS."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]


class WbemproxTests(unittest.TestCase):
    def test_provider_is_part_of_build_package_and_verification(self):
        build, package, verify = (
            (ROOT / "scripts" / script).read_text()
            for script in ("build_winemac.sh", "package_app.sh", "verify_app.sh")
        )
        for script in (build, package, verify):
            self.assertIn("0031-wbemprox-sw-empty-mac-address.patch", script)
            self.assertIn("0032-wbemprox-report-ip-enabled.patch", script)
        self.assertIn('${WBEMPROX_IP_PATCH_SHA256}', build.split("BUILD_KEY=", 1)[1].splitlines()[0])
        self.assertIn('apply --check "${WBEMPROX_IP_PATCH}"', build)
        self.assertLess(build.index('apply "${WBEMPROX_PATCH}"'), build.index('apply "${WBEMPROX_IP_PATCH}"'))
        self.assertIn('${WBEMPROX_PATCH_SHA256}', build.split("BUILD_KEY=", 1)[1].splitlines()[0])
        self.assertIn('[ -f "${WBEMPROX_OUTPUT}" ]', build)
        self.assertIn('apply --check "${WBEMPROX_PATCH}"', build)
        self.assertIn('apply "${WBEMPROX_PATCH}"', build)
        self.assertIn("dlls/wbemprox/x86_64-windows/wbemprox.dll", build)
        for script in (package, verify):
            self.assertIn("lib/wine/x86_64-windows/wbemprox.dll", script)
            self.assertIn("WineWbemproxModuleSHA256", script)
            self.assertIn("WineWbemproxPatchSHA256", script)
            self.assertIn("WineWbemproxIPPatchSHA256", script)
        self.assertIn('cp "${WBEMPROX_PATCH}" "${WBEMPROX_TARGET}"', package)
        self.assertIn('cmp "${WORKSPACE_ROOT}/dist/${WINEMAC_OUTPUT_NAME}/wbemprox.dll"', verify)
        self.assertNotIn("wbem_network_adapter_probe", package)
