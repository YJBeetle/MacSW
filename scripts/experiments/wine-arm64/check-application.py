import json
import os
import pythoncom
import win32com.client
from win32com.client import VARIANT

active = pythoncom.GetActiveObject("SldWorks.Application")
app = win32com.client.Dispatch(active.QueryInterface(pythoncom.IID_IDispatch))

def get(target, name):
    value = getattr(target, name)
    return value() if callable(value) else value

def check_open(path):
    err = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
    warn = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
    doc = app.OpenDoc6(path, 1, 3, "", err, warn)
    if doc is None or err.value:
        raise RuntimeError(f"OpenDoc6 failed, error={err.value}, warning={warn.value}")
    if os.path.normcase(get(doc, "GetPathName")) != os.path.normcase(path):
        raise RuntimeError("Unexpected document path")
    return doc, warn.value

path = r"Z:\Wine1123Probe.SLDPRT"
revision = get(app, "RevisionNumber")
doc, warning = check_open(path)
bodies = doc.GetBodies2(0, False)
assert bodies, "The part should contain at least one solid body."
title = get(doc, "GetTitle")
app.CloseDoc(title)
doc, reopen_warning = check_open(path)
reopen_bodies = doc.GetBodies2(0, False)
assert len(reopen_bodies) == len(bodies)
app.CloseDoc(get(doc, "GetTitle"))
print(json.dumps({"revision": revision, "opened": path, "open_warning": warning,
                  "body_count": len(bodies), "reopened": True, "reopen_warning": reopen_warning}))
