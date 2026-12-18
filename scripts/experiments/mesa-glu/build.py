"""Build the experimental x86-64 Windows Mesa GLU for MacSW testing."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


VERSION = "9.0.3"
SOURCE_URL = f"https://archive.mesa3d.org/glu/glu-{VERSION}.tar.xz"
SOURCE_SHA256 = "bd43fe12f374b1192eb15fe20e45ff456b9bc26ab57f0eee919f96ca0f8a330f"
SOURCE_PATTERN = r"'((?:libutil|libtess|libnurbs)/[^']+\.(?:cc|c))'"
# Hide names of Win32 GDI declarations that collide with Mesa's C++ types.
WINDOWS_HEADER = """\
#define Arc Win32GdiArc
#define Polygon Win32GdiPolygon
#include <windows.h>
#undef Polygon
#undef Arc
#include <GL/gl.h>
#include <GL/glext.h>
"""


def build(archive, output):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SOURCE_SHA256:
        raise RuntimeError("Mesa GLU source SHA-256 mismatch")
    with tempfile.TemporaryDirectory(prefix="macsw-mesa-glu-") as directory:
        root = Path(directory)
        subprocess.run(["tar", "-xf", archive, "-C", root], check=True)
        source = root / f"glu-{VERSION}"
        header = root / "mingw-gl.h"
        header.write_text(WINDOWS_HEADER)
        # Use the pinned upstream list so the built DLL includes every GLU
        # subsystem, including NURBS curves, surfaces and trimming.
        names = re.findall(SOURCE_PATTERN, (source / "src/meson.build").read_text())
        if not names or len(set(names)) != len(names):
            raise RuntimeError("Invalid upstream GLU source inventory")
        build_flags = ["-O2", "-DLIBRARYBUILD", "-DBUILD_GLU32", "-DRESOLVE_3D_TEXTURE_SUPPORT",
                       "-include", header, "-Iinclude", "-Isrc/include", "-Isrc/libnurbs/internals",
                       "-Isrc/libnurbs/interface", "-Isrc/libnurbs/nurbtess"]

        def compile_source(name):
            compiler = "x86_64-w64-mingw32-g++" if name.endswith(".cc") else "x86_64-w64-mingw32-gcc"
            obj = root / (name.replace("/", "_") + ".o")
            subprocess.run([compiler, *build_flags, "-c", "src/" + name, "-o", obj], cwd=source, check=True)
            return obj

        with ThreadPoolExecutor(max_workers=3) as pool:
            objects = list(pool.map(compile_source, names))
        dll = root / "glu32.dll"
        subprocess.run(["x86_64-w64-mingw32-g++", "-shared", "-static", "-static-libgcc", "-static-libstdc++",
                        "-o", dll, *objects, "-lopengl32"], check=True)
        exports = subprocess.check_output(["x86_64-w64-mingw32-objdump", "-p", dll], text=True)
        required = ("gluNewNurbsRenderer", "gluNurbsProperty", "gluNurbsCurve", "gluNurbsSurface")
        if not all(re.search(r"\s" + name + r"\s*$", exports, re.MULTILINE) for name in required):
            raise RuntimeError("Missing Mesa GLU NURBS exports")
        output.mkdir()
        shutil.copyfile(dll, output / dll.name)
        shutil.copyfile(archive, output / f"glu-{VERSION}.tar.xz")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help=f"Pinned Mesa archive from {SOURCE_URL}")
    parser.add_argument("--output", required=True, type=Path, help="New output directory for DLL and source archive")
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error("output already exists")
    build(args.source.resolve(), args.output)


if __name__ == "__main__":
    main()
