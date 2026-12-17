"""Select Wine patches and check that their rebuilt outputs reach staging."""
import hashlib
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1] / "patches/wine-crossover"
NATIVE = {"loader": "MacSW", "ntdll": "ntdll.so", "winemac.drv": "winemac.so", "win32u": "win32u.so"}
DUAL = {"shell32", "explorer", "comdlg32", "wined3d"}


def plan(runtime, root=ROOT):
    if runtime not in ("fex", "rosetta"):
        raise ValueError(runtime)
    entries = []
    names = []
    for line in (root / "series.tsv").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        scope, name, outputs = line.split("\t")
        if scope not in ("both", "fex", "rosetta"):
            raise ValueError(line)
        names.append(name)
        path = root / name
        touched = set()
        for diff in path.read_text().splitlines():
            if diff.startswith(("+++ b/", "--- a/")):
                parts = diff[6:].split("/")
                if parts[0] in ("dlls", "programs"):
                    touched.add("comctl32_v6" if parts[1] == "comctl32" else parts[1])
                elif parts[0] == "loader":
                    touched.add("loader")
        if not touched or touched != set(outputs.split(",")):
            raise ValueError(f"{name}: module mismatch {touched} vs {outputs}")
        if scope in ("both", runtime):
            entries.append((path, sorted(touched)))
    if names != sorted(p.name for p in root.glob("[0-9]*.patch")):
        raise ValueError("Missing, duplicated or unordered Wine patches in series.tsv")
    return entries


def digest(entries):
    checksum = hashlib.sha256()
    for path, modules in entries:
        checksum.update(f"{path.name} {','.join(modules)} {hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return checksum.hexdigest()


def outputs(runtime, module):
    if runtime == "fex" and module == "loader":
        yield "aarch64-unix/MacSW.app/Contents/MacOS/wine"
        return
    if runtime == "fex" and module == "ws2_32":
        yield "aarch64-unix/ws2_32.so"
        yield "aarch64-unix/macsw-resolver"
        return
    if runtime == "fex" and module == "dnsapi":
        yield "aarch64-unix/dnsapi.so"
    if module in NATIVE:
        yield ("aarch64-unix/" if runtime == "fex" else "") + NATIVE[module]
        return
    filename = module + (".exe" if module in ("explorer", "wineboot") else ".dll")
    if runtime == "fex":
        yield "aarch64-windows/" + filename
        if module != "wineboot":
            yield "i386-windows/" + filename
    elif module in DUAL:
        yield "x86_64-windows/" + filename
        yield "i386-windows/" + filename
    else:
        yield filename


def verify(runtime, entries, stage, build=None):
    for module in sorted({m for _, modules in entries for m in modules}):
        for name in outputs(runtime, module):
            target = stage / name
            if target.is_symlink() or not target.is_file() or not target.stat().st_size:
                raise ValueError(f"{runtime}: missing patched {name}")
            if build and name.endswith((".dll", ".exe")):
                folder = "programs" if name.endswith(".exe") else "dlls"
                arch = Path(name).parent.name or "x86_64-windows"
                source = build / folder / module / arch / target.name
                if source.read_bytes() != target.read_bytes():
                    raise ValueError(f"{runtime}: stale {name}")


if __name__ == "__main__":
    runtime, action, *args = sys.argv[1:]
    entries = plan(runtime)
    if action == "digest":
        print(digest(entries))
    elif action == "apply":
        source, = args
        subprocess.run(["git", "-C", source, "init", "-q"], check=True)
        for path, _ in entries:
            for flags in (["--check"], []):
                subprocess.run(["git", "-C", source, "apply", *flags, path], check=True)
    elif action == "verify":
        verify(runtime, entries, *map(Path, args))
    else:
        raise ValueError(action)
