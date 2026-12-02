"""Small MacSW integration check using the pinned SWCLI's native CAD assertions."""
import importlib.util
from pathlib import Path
import sys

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


if __name__ == "__main__":
    shared.ModelingSmoke = ReleaseModel
    shared.main()
