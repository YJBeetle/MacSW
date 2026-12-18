# Mesa GLU for isolated MacSW testing

Wine 11.23's built-in `glu32.dll` returns NULL from `gluNewNurbsRenderer` and
asserts in `gluNurbsProperty`. SOLIDWORKS calls that path while opening
`small_bevel.SLDPRT`. The experimental replacement is the x86-64 Windows
build of [Mesa GLU 9.0.3](https://archive.mesa3d.org/glu/), which implements
NURBS and links against the running Wine prefix's `opengl32.dll`.

Download the pinned `glu-9.0.3.tar.xz` from that directory. With Python 3 and
the x86-64 MinGW-w64 C/C++ tools installed, run from the repo root:

```sh
python3 scripts/experiments/mesa-glu/build.py \
    --source /path/to/glu-9.0.3.tar.xz --output /path/to/new-glu-build
```

The builder verifies the source SHA-256 and the DLL's NURBS exports. It
keeps the source archive alongside the DLL.

For a comparison, make a read-only copy of the sample and use a separate
SOLIDWORKS test prefix. In the candidate run, put the DLL next to
`SLDWORKS.exe` and add `glu32=n,b` to that Wine process's DLL overrides.
Verify the native DLL load with `+loaddll`, then open the sample, close it
and exit SOLIDWORKS. Remove the staged DLL after the run. The x86-64 DLL is
for the x64 CAD process, so the override permits fallback for other
architectures. Formal packaging builds the same DLL and includes the corresponding Mesa source archive. MacSW deploys the DLL next to SOLIDWORKS at launch.

## SolidWorks 2025 SP5.0 comparison

With MacSW 0.3.0's signed Wine runtimes, opening a read-only copy of the
same part hit `gluNurbsProperty`'s assertion in both FEX and Rosetta.
With Mesa GLU, both runs loaded the application-local x64 DLL, opened the
part with zero warnings, closed the document and exited SOLIDWORKS.
The Rosetta test used an APFS clone of the test container, with the x64
Visual C++ DLLs from the same official installer and the bundled
Rosetta Mono runtime.
