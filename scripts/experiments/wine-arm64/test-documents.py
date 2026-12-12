"""Run against the isolated SOLIDWORKS instance with copied benchmark fixtures."""
import hashlib
import json
from pathlib import Path
import re

import pythoncom
import win32com.client
from win32com.client import VARIANT
from swcli.hosts.windows import _com_value as value
from swcli.hosts.windows_documents import export_active_windows_document

ROOT = Path(__file__).resolve().parent
ASSEMBLY = ROOT / "Moldbase" / "bezel moldbase lifter.sldasm"
DRAWING = ROOT / "cavity.slddrw"
PDF = ROOT / "cavity.pdf"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def inspect_assembly(doc):
    components = doc.GetComponents(False) or ()
    require(len(components) == doc.GetComponentCount(False) == 1, "Missing assembly components")
    paths = []
    for component in components:
        if value(component, "IsSuppressed"):
            continue
        model = value(component, "GetModelDoc2")
        require(model is not None, "Unresolved assembly component")
        path = Path(value(model, "GetPathName")).resolve()
        require(path.is_relative_to(ASSEMBLY.parent) and path.is_file(), f"Unexpected reference {path}")
        paths.append(path.name)
    require(paths == ["unilifter u-coupling.sldprt"], "Unexpected component")
    return {"components": len(components), "resolved": paths}


def inspect_drawing(doc, app):
    sheets = int(value(doc, "GetSheetCount"))
    require(sheets == 1, "Unexpected sheet count")
    sheet_view = value(doc, "GetFirstView")
    view = value(sheet_view, "GetNextView")
    names = []
    while view is not None:
        model = value(view, "ReferencedDocument")
        if model is not None:
            path = Path(value(model, "GetPathName")).resolve()
            require(path == DRAWING.with_suffix(".sldprt"), f"Unexpected drawing reference {path}")
            names.append(path.name)
        view = value(view, "GetNextView")
    require(len(names) == 6, "Expected six views linked to the test part")
    result = export_active_windows_document(str(PDF), strict=True, app=app, document=doc)
    require(result["ok"], f"PDF export failed: {result.get('error')}")
    require(PDF.read_bytes().startswith(b"%PDF-"), "Invalid PDF header")
    return {"sheets": sheets, "linked_views": len(names), "pdf_bytes": PDF.stat().st_size}


def fingerprints():
    return {p: hashlib.sha256(p.read_bytes()).digest() for p in ROOT.rglob("*.sld*")
            if p.is_file() and not p.name.startswith("~")}


def main():
    require(ROOT.drive.upper() == "Z:" and re.fullmatch(r"fex-cad\.[A-Za-z0-9]+", ROOT.name)
            and ROOT.parent == Path("Z:/"), "Use a fresh lab share directory")
    require(ASSEMBLY.is_file() and DRAWING.is_file() and DRAWING.with_suffix(".sldprt").is_file()
            and not PDF.exists(), "Missing fixtures or PDF already exists")
    active = pythoncom.GetActiveObject("SldWorks.Application")
    app = win32com.client.Dispatch(active.QueryInterface(pythoncom.IID_IDispatch))
    before = fingerprints()
    results = {}
    old = value(app, "GetCurrentWorkingDirectory")
    restore = old if old and Path(old).is_dir() else "Z:/"
    try:
        for path, kind in ((ASSEMBLY, 2), (DRAWING, 3)):
            require(value(app, "GetDocumentCount") == 0, "Session has open documents")
            errors = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
            warnings = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
            require(app.SetCurrentWorkingDirectory(str(path.parent)), "Cannot set sample directory")
            doc = app.OpenDoc6(str(path), kind, 3, "", errors, warnings)
            print(path.name, "errors", errors.value, "warnings", warnings.value, flush=True)
            require(doc is not None and Path(value(doc, "GetPathName")).resolve() == path,
                    "Wrong document opened")
            try:
                require(errors.value == 0 and warnings.value == 0, "OpenDoc6 failed or warned")
                require(value(doc, "IsOpenedReadOnly"), "Expected a read-only copy")
                detail = inspect_assembly(doc) if kind == 2 else inspect_drawing(doc, app)
                print(detail, flush=True)
                results[path.name] = detail
            finally:
                app.CloseDoc(value(doc, "GetTitle"))
            require(value(app, "GetDocumentCount") == 0, "Document cleanup failed")
    finally:
        require(app.SetCurrentWorkingDirectory(restore), "Cannot restore working directory")
    require(before == fingerprints(), "Copied SOLIDWORKS files changed")
    (ROOT / "documents.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
