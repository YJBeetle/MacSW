import json
import os
from pathlib import Path
import sys

import pythoncom
import win32com.client
from win32com.client import VARIANT
from swcli.hosts.windows import _com_value
from swcli.hosts.windows_documents import (
    _diagnose_features,
    _inspect_bodies,
    export_active_windows_document,
)
from swcli.hosts.windows_parts import (
    _verify_box_geometry,
    create_box_part_windows_with_handle,
)


WORKSPACE = Path(__file__).resolve().parent
PART = WORKSPACE / "FEX-Box.SLDPRT"
TEMPLATE = r"C:\ProgramData\SOLIDWORKS\SOLIDWORKS 2025\templates\gb_part.prtdot"
SIZES_MM = (100.0, 50.0, 20.0)
STAGES = {}


def record(stage, result):
    STAGES[stage] = result
    pending = WORKSPACE / "result.json.tmp"
    pending.write_text(json.dumps(STAGES, indent=2, ensure_ascii=False), encoding="utf-8")
    pending.replace(WORKSPACE / "result.json")
    print(f"{stage}: {result.get('ok', True)}", flush=True)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_native_geometry(document):
    body_result = _inspect_bodies(document)
    geometry = _verify_box_geometry(body_result, *SIZES_MM)
    diagnostics = _diagnose_features(document, 500)
    body_count = len([b for b in body_result.get("items", []) if b.get("type", {}).get("name") == "solid"])
    return {"ok": geometry["passed"] and diagnostics["healthy"] and body_count == 1,
            "geometry": geometry, "diagnostics": diagnostics, "solid_bodies": body_count}


def main():
    active = pythoncom.GetActiveObject("SldWorks.Application")
    app = win32com.client.Dispatch(active.QueryInterface(pythoncom.IID_IDispatch))
    baseline_docs = int(_com_value(app, "GetDocumentCount"))
    record("session", {"revision": _com_value(app, "RevisionNumber"), "documents_before": baseline_docs})
    require(baseline_docs == 0, "The isolated session must start with no documents.")
    result, document = create_box_part_windows_with_handle(
        str(PART), width_mm=SIZES_MM[0], height_mm=SIZES_MM[1], depth_mm=SIZES_MM[2],
        template=TEMPLATE, app=app,
    )
    record("model_and_save", result)
    require(result["ok"] and document is not None and result["save_errors"] == 0,
            f"Model and save failed: {result.get('error')}")
    require(result["feature"]["type"].lower() in {"extrusion", "boss"},
            f"Unexpected feature: {result['feature']}")
    require(PART.is_file() and PART.stat().st_size > 0, "Native part was not written.")
    first_title = _com_value(document, "GetTitle")
    app.CloseDoc(first_title)
    require(int(_com_value(app, "GetDocumentCount")) == baseline_docs,
            "The saved part did not close before reopen.")

    errors = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
    warnings = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
    document = app.OpenDoc6(str(PART), 1, 3, "", errors, warnings)
    require(document is not None and errors.value == 0,
            f"OpenDoc6 errors={errors.value} warnings={warnings.value}")
    require(os.path.normcase(_com_value(document, "GetPathName")) == os.path.normcase(str(PART)),
            "Reopened path was not the saved test part.")
    reopened = verify_native_geometry(document)
    reopened.update(open_errors=errors.value, open_warnings=warnings.value,
                    modified=bool(_com_value(document, "GetSaveFlag")))
    record("reopen", reopened)
    require(reopened["ok"] and warnings.value == 0 and not reopened["modified"],
            "Reopened native part did not match the saved solid.")
    for extension in ("STEP", "STL"):
        export = export_active_windows_document(
            str(WORKSPACE / f"FEX-Box.{extension}"), strict=True, app=app, document=document
        )
        record("export_" + extension.lower(), export)
        require(export["ok"], f"{extension} export failed: {export.get('error')}")
    require(not _com_value(document, "GetSaveFlag"), "Export modified the native source.")
    app.CloseDoc(_com_value(document, "GetTitle"))
    after = int(_com_value(app, "GetDocumentCount"))
    record("cleanup", {"ok": after == baseline_docs, "documents_after": after})
    require(after == baseline_docs, "The test part remained open.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        record("failure", {"ok": False, "type": type(error).__name__, "message": str(error)})
        raise
