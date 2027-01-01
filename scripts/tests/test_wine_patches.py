"""Both builds must consume the same ordered, scoped Wine patch inventory."""
from pathlib import Path
import tempfile
import unittest

from scripts import wine_patches as patches
from scripts.swcli.wine_runtime import FEX_PE_MODULES, FEX_MODULES


class PatchPlanTests(unittest.TestCase):
    def test_scopes_and_payload(self):
        rosetta, fex = (patches.plan(r) for r in ("rosetta", "fex"))
        x, arm = ({path.name[:4] for path, _ in entries} for entries in (rosetta, fex))
        self.assertEqual(x - arm, {"0001"})
        self.assertEqual(arm - x, {"0035", "0036", "0038"})
        self.assertLessEqual({"0037", "0040"}, x & arm)
        self.assertLessEqual({"0015", "0019"}, x & arm)
        outputs = {"lib/wine/" + path for _, modules in fex for module in modules
                   for path in patches.outputs("fex", module)}
        # FEX rebuilds upstream wineboot even when no downstream patch touches it.
        self.assertEqual({p for p in outputs if p.endswith((".dll", ".exe"))},
                         set(FEX_PE_MODULES.values()) - {FEX_PE_MODULES["FEXWinebootARM64SHA256"]})
        self.assertLessEqual(outputs, set(FEX_MODULES.values()))
        swift = (patches.ROOT.parents[1] / "macos/Bootstrap/Sources/MacSWCore/Services/WineRuntimeService.swift")
        keys = swift.read_text().split("static let fexKeys = [")[1].split("]")[0]
        for key in FEX_MODULES:
            self.assertIn(f'"{key}"', keys)

    def test_invalid_inventory_and_cache_invalidation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            series = root / "series.tsv"
            patch = root / "0001.patch"
            patch.write_text("+++ b/dlls/user32/window.c\n")
            row = "both\t0001.patch\tuser32\n"
            for invalid in ("", row + row, row.replace("both", "other"), row.replace("user32", "shell32")):
                series.write_text(invalid)
                with self.assertRaises(ValueError):
                    patches.plan("fex", root)
            series.write_text(row)
            before = patches.digest(patches.plan("rosetta", root))
            patch.write_text(patch.read_text() + "+changed\n")
            self.assertNotEqual(before, patches.digest(patches.plan("rosetta", root)))
            series.write_text(row.replace("both", "rosetta"))
            self.assertFalse(patches.plan("fex", root))

    def test_missing_or_stale_cross_architecture_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "stage"
            build = Path(tmp) / "build"
            entries = [(Path("0016.patch"), ["explorer"])]
            for runtime in ("rosetta", "fex"):
                for name in patches.outputs(runtime, "explorer"):
                    source, target = build / "programs/explorer" / name, stage / name
                    source.parent.mkdir(parents=True, exist_ok=True)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    source.write_bytes(name.encode())
                    target.write_bytes(source.read_bytes())
                patches.verify(runtime, entries, stage, build)
                target.write_bytes(b"old module")
                with self.assertRaisesRegex(ValueError, "stale"):
                    patches.verify(runtime, entries, stage, build)
                target.unlink()
                with self.assertRaisesRegex(ValueError, "missing"):
                    patches.verify(runtime, entries, stage, build)
