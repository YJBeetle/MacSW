"""Stable filenames for the existing feed and opt-in single-runtime previews."""

BASE = "https://github.com/YJBeetle/MacSW/releases/latest/download/"


def channel(info):
    variant = info.get("MacSWWineVariant", "standard")
    if variant not in ("standard", "rosetta", "fex"):
        raise ValueError("Unknown Wine distribution")
    if variant == "fex" and info.get("LSMinimumSystemVersion") != "27.0":
        raise ValueError("FEX requires macOS 27")
    return variant


def suffix(info):
    variant = channel(info)
    return "" if variant == "standard" else "-" + variant


def feed(info):
    return "appcast" + suffix(info) + ".xml"


def archive(info):
    return "MacSW-" + info["CFBundleShortVersionString"] + suffix(info) + "-macOS-signed.zip"


def check_feed(info):
    if info.get("SUFeedURL") != BASE + feed(info):
        raise ValueError("Update channel and Wine distribution disagree")
