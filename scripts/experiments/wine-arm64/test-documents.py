"""Run against the isolated SOLIDWORKS instance with copied 2025 SP5 fixtures."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil

import pythoncom
import win32com.client
from win32com.client import VARIANT
from swcli.hosts.windows import _com_value as value
from swcli.hosts.windows_documents import export_active_windows_document, save_active_windows_document

ROOT = Path(__file__).resolve().parent
CARRIER = ROOT / "carrier-copy" / "carrier.slddrw"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def document_path(doc):
    return Path(value(doc, "GetPathName")).resolve()


def inspect_assembly(doc, assembly, expected):
    components = doc.GetComponents(False) or ()
    require(len(components) == doc.GetComponentCount(False) == expected, "Wrong component count")
    paths = []
    for component in components:
        require(not value(component, "IsSuppressed"), "Suppressed component")
        model = value(component, "GetModelDoc2")
        require(model is not None, "Unresolved assembly component")
        path = document_path(model)
        require(path.parent == assembly.parent and path.is_file(), f"Unexpected reference {path}")
        paths.append(path.name)
    if expected == 1:
        require(paths == ["unilifter u-coupling.sldprt"], "Unexpected component")
    return {"components": len(components), "resolved": paths}


def inspect_drawing(doc, app, drawing, expected):
    sheets = int(value(doc, "GetSheetCount"))
    require(sheets == 1, "Unexpected sheet count")
    view = value(value(doc, "GetFirstView"), "GetNextView")
    linked = 0
    while view is not None:
        model = value(view, "ReferencedDocument")
        if model is not None:
            path = document_path(model)
            require(path == drawing.with_suffix(".sldprt"), f"Unexpected drawing reference {path}")
            linked += 1
        view = value(view, "GetNextView")
    require(linked == expected, f"Expected {expected} views linked to the test part")

    # A derived part can bring its source to the foreground while resolving views.
    if document_path(value(app, "ActiveDoc")) != drawing:
        error = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
        app.ActivateDoc3(value(doc, "GetTitle"), False, 1, error)
        require(error.value == 0, f"ActivateDoc3 failed: {error.value}")
    require(document_path(value(app, "ActiveDoc")) == drawing, "Wrong active document")
    saved = False
    if drawing == CARRIER and value(doc, "GetSaveFlag"):
        require(document_path(doc) == CARRIER, "Refusing to save outside the scratch copy")
        result = save_active_windows_document(app=app, document=doc)
        require(result["ok"] and result["save_warnings"] == 0, f"Scratch save failed: {result}")
        saved = True
    pdf = drawing.with_suffix(".pdf")
    require(not pdf.exists(), f"PDF already exists: {pdf}")
    result = export_active_windows_document(str(pdf), strict=True, app=app, document=doc)
    require(result["ok"], f"PDF export failed: {result.get('error')}")
    require(pdf.read_bytes().startswith(b"%PDF-"), "Invalid PDF header")
    return {"sheets": sheets, "linked_views": linked, "pdf_bytes": pdf.stat().st_size,
            "saved_scratch": saved}


def fingerprints():
    return {p: hashlib.sha256(p.read_bytes()).digest() for p in ROOT.rglob("*.sld*")
            if p.is_file() and not p.name.startswith("~") and p != CARRIER}


def dependencies(app, path):
    # GetComponents alone misses the source part used to derive an ejector pin.
    deps = app.GetDocumentDependencies2(str(path), True, True, False) or ()
    require(bool(deps) and len(deps) % 2 == 0, f"Expected dependency pairs for {path}")
    paths = [Path(p).resolve() for p in deps[1::2]]
    base = path.parent if path == CARRIER else ROOT / "Mold"
    for ref in paths:
        require(ref.is_relative_to(base) and ref.is_file(), f"Missing or external dependency: {ref}")
    if path == CARRIER:
        require(set(paths) == {path.with_suffix(".sldprt"), base / "cavity.sldprt"},
                "Unexpected carrier dependencies")
    elif path.name == "bezel moldbase ejector set.sldasm":
        require(base / "bezel.sldprt" in paths, "Missing bezel source")
    return [str(ref.relative_to(ROOT)) for ref in paths]


def check_document(app, path, expected, extended):
    require(value(app, "GetDocumentCount") == 0, "Session has open documents")
    require(path.is_file() and path.resolve() == path, f"Missing or redirected fixture: {path}")
    require(app.SetCurrentWorkingDirectory(str(path.parent)), "Cannot set sample directory")
    refs = dependencies(app, path) if extended else []
    errors = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
    warnings = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
    kind = 2 if path.suffix == ".sldasm" else 3
    doc = app.OpenDoc6(str(path), kind, 1 if path == CARRIER else 3, "", errors, warnings)
    print(path.name, "errors", errors.value, "warnings", warnings.value, flush=True)
    require(doc is not None and document_path(doc) == path, "Wrong document opened")
    try:
        require(errors.value == 0 and warnings.value == 0, "OpenDoc6 failed or warned")
        require(bool(value(doc, "IsOpenedReadOnly")) == (path != CARRIER), "Unexpected write mode")
        if kind == 2:
            detail = inspect_assembly(doc, path, expected)
        else:
            detail = inspect_drawing(doc, app, path, expected)
        if extended:
            detail["dependencies"] = refs
    finally:
        app.CloseDoc(value(doc, "GetTitle"))
        if path == CARRIER and value(app, "GetDocumentCount") == 1:
            extra = value(app, "ActiveDoc")
            if (extra is not None and document_path(extra) == path.parent / "cavity.sldprt"
                    and not value(extra, "GetSaveFlag")):
                app.CloseDoc(value(extra, "GetTitle"))
    require(value(app, "GetDocumentCount") == 0, "Document cleanup failed")
    return detail


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--extended", action="store_true", help="Test both mold assemblies and carrier")
    args = parser.parse_args()
    require(ROOT.drive.upper() == "Z:" and re.fullmatch(r"fex-cad\.[A-Za-z0-9]+", ROOT.name)
            and ROOT.parent == Path("Z:/"), "Use a fresh lab share directory")
    require(not (ROOT / "documents.json").exists(), "This job already has results")
    active = pythoncom.GetActiveObject("SldWorks.Application")
    app = win32com.client.Dispatch(active.QueryInterface(pythoncom.IID_IDispatch))
    require(value(app, "GetDocumentCount") == 0, "Session has open documents")
    require(not CARRIER.parent.exists(), "Use a fresh job without an existing scratch directory")
    if args.extended:
        CARRIER.parent.mkdir()
        for name in ("carrier.slddrw", "carrier.sldprt", "cavity.sldprt"):
            shutil.copyfile(ROOT / name, CARRIER.parent / name)
        mold = ROOT / "Mold" / "Moldbase"
        cases = [(mold / "bezel moldbase ejector set.sldasm", 22),
                 (mold / "bezel moldbase fixed half.sldasm", 28), (CARRIER, 7)]
    else:
        cases = [(ROOT / "Moldbase" / "bezel moldbase lifter.sldasm", 1), (ROOT / "cavity.slddrw", 6)]
        require((ROOT / "cavity.sldprt").is_file() and not (ROOT / "cavity.pdf").exists(),
                "Missing cavity part or PDF already exists")
    before = fingerprints()
    results = {}
    old = value(app, "GetCurrentWorkingDirectory")
    restore = old if old and Path(old).is_dir() else "Z:/"
    try:
        for path, expected in cases:
            require(not (ROOT / "stop").exists(), "Stopped by host")
            results[path.name] = check_document(app, path, expected, args.extended)
    finally:
        require(app.SetCurrentWorkingDirectory(restore), "Cannot restore working directory")
        require(before == fingerprints(), "Copied SOLIDWORKS files changed")
    (ROOT / "documents.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
