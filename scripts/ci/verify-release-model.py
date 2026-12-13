"""Small MacSW integration check using the pinned SWCLI's native CAD assertions."""
import importlib.util
import hashlib
import os
from pathlib import Path, PureWindowsPath
import sys

from swcli.hosts.export_validation import export_file_valid

CI = Path(__file__).resolve().parents[2] / "Dependencies/SWCLI/scripts/ci"
sys.path.insert(0, str(CI))
spec = importlib.util.spec_from_file_location("macsw_shared_modeling", CI / "verify-modeling.py")
shared = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shared)


class ReleaseModel(shared.ModelingSmoke):
    def run(self, **unused_fixtures):
        self.record["host"] = self.health()["host"]
        self.command("capabilities", "--full")
        self.require_empty()
        self.checkpoint("native-model.starting")
        self.native_model()
        self.require_empty(after_case="native-model")
        self.record["cases"].append("native-model")
        self.checkpoint("polygon-model.starting")
        case = dict(shape="triangle", winding="ccw", mode="boss", plane="front",
                    reverse=False, success=False)
        self.record["polygon_cases"] = [case]
        self._polygon_case(case)
        self.require_empty(after_case="polygon-model")
        case["success"] = True
        self.record["cases"].append("polygon-model")
        self.record["host_after"] = self.health()["host"]
        shared.require(self.record["host_after"] == self.record["host"],
                       "SOLIDWORKS host changed during release smoke")
        self.checkpoint("release-model.verified")


class SignedRuntimeModel(ReleaseModel):
    def run(self, **unused_fixtures):
        super().run()
        self.checkpoint("release-exports.starting")
        native = self.record["polygon_cases"][0]
        source = self.directory / PureWindowsPath(native["native_path"]).name
        shared.require(hashlib.sha256(source.read_bytes()).hexdigest() == native["file_sha256"],
                     "Saved polygon changed before export")
        opened = self.command("document", "open", native["native_path"], "--read-only")
        document = opened["document"]["document_id"]
        shared.require(opened["api_errors"] == opened["api_warnings"] == 0
                       and opened["read_only"] is True
                       and PureWindowsPath(opened["document"]["path"]) == PureWindowsPath(native["native_path"]),
                       "Could not reopen the verified polygon for export")
        exports = self.record["release_exports"] = {}
        for format_name in ("STEP", "STL"):
            output = self.directory / ("release-model." + format_name)
            destination = str(PureWindowsPath(self.host_directory) / output.name)
            result = self.write("document", "export", destination, "--strict", document=document)
            artifact = result["artifact"]
            shared.require(result["api_saved"] is True and result["save_errors"] == result["save_warnings"] == 0
                           and not result.get("warnings") and artifact["format"] == format_name
                           and PureWindowsPath(result["output"]) == PureWindowsPath(artifact["path"]) == PureWindowsPath(destination)
                           and output.is_file() and artifact["size_bytes"] == output.stat().st_size,
                           format_name + " export failed or returned a different file")
            data = output.read_bytes()
            if format_name == "STEP":
                self.verify_step(output.name)
                shared.require(b"MANIFOLD_SOLID_BREP" in data and data.rstrip().endswith(b"END-ISO-10303-21;"),
                               "STEP export did not contain a complete solid representation")
            else:
                shared.require(export_file_valid(format_name, output), "STL export did not contain a valid mesh")
            exports[format_name] = {"size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        shared.require(self.command("document", "inspect", document=document)["document"]["modified"] is False
                       and hashlib.sha256(source.read_bytes()).hexdigest() == native["file_sha256"],
                       "Export changed the native source file or state")
        self.close(document)
        self.require_empty(after_case="release-exports")
        self.record["host_after"] = self.health()["host"]
        shared.require(self.record["host_after"] == self.record["host"], "SOLIDWORKS changed during export")
        self.checkpoint("release-exports.verified")


if __name__ == "__main__":
    shared.ModelingSmoke = SignedRuntimeModel if os.environ.get("MACSW_CI_SIGNED_RUNTIME") == "true" else ReleaseModel
    shared.main()
