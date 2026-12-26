"""Regression coverage for MSI properties and unlabelled custom-action output."""

import json
from pathlib import Path
import runpy
import unittest


PROJECT = Path(__file__).resolve().parents[2]
privacy = runpy.run_path(str(PROJECT / "scripts/ci/redact-evidence.py"))
redact = privacy["redact"]
SERIAL = "TEST-XXXX-YYYY-ZZZZ-WWWW-VVVV"


class InstallerSerialRedactionTests(unittest.TestCase):
    def test_legacy_custom_actions_split_the_serial(self):
        values = privacy["sensitive_values"]({"SW_SERIAL_SOLIDWORKS": SERIAL})
        for separator in ("", "-", " "):
            for groups in (SERIAL.split("-"), SERIAL.split("-")[:4], SERIAL.split("-")[4:]):
                raw = "CustomActionData = 1.2.3;$" + separator.join(groups).lower() + ";$"
                self.assertEqual(redact(raw, values), "CustomActionData = 1.2.3;$[REDACTED];$")

    def test_properties_are_hidden_without_the_serial_environment(self):
        for key, value in (("SOLIDWORKSSERIALNUMBER16", "TEST XXXX YYYY ZZZZ"),
                           ("SOLIDWORKSLEGACYEXTRASERIALNUMBER", "WWWW VVVV"),
                           ("MBDSERIALNUMBER_APPSEARCH64", "TEST XXXX YYYY ZZZZ WWWW VVVV"),
                           ("MOTIONSERIALNUMBER", "[REDACTED] XXXX YYYY ZZZZ WWWW VVVV"),
                           ("SetModifySWSerialNo", SERIAL)):
            raw = f'Property(S): {key} = "{value}" NEXT=keep\n'
            self.assertEqual(redact(raw, []), f'Property(S): {key} = "[REDACTED]" NEXT=keep\n')
            result = json.loads(redact(json.dumps({key: value, "status": "ok"}), []))
            self.assertEqual(result, {key: "[REDACTED]", "status": "ok"})

    def test_installshield_get_and_set_and_adjacent_properties(self):
        for prefix in ("Getting property SIMULATIONSERIALNUMBER it's value is ",
                       "Setting property SOLIDWORKSSERIALNUMBER16 to ",
                       "MSI: XCHANGEWORKSSERIALNUMBER="):
            raw = prefix + "TEST XXXX YYYY ZZZZ NEXT=yes\nAction ended"
            expected = prefix + "[REDACTED] NEXT=yes\nAction ended"
            self.assertEqual(redact(raw, []), expected)
            self.assertEqual(redact(expected, []), expected)

    def test_all_evidence_uploads_supply_serial_to_redactor(self):
        for workflow in ("sign-app", "build-app", "verify-preview"):
            text = (PROJECT / ".github/workflows" / (workflow + ".yml")).read_text()
            step, _ = text.split("run: python3 scripts/ci/redact-evidence.py")
            self.assertIn("SW_SERIAL_SOLIDWORKS: ${{ secrets.SW_SERIAL_SOLIDWORKS }}",
                          step.rsplit("      - name:", 1)[1])
