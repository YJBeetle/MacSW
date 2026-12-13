"""Check startup framebuffer handling and both packaged WineD3D modules."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
PATCH = "0033-wined3d-clear-defined-drawable.patch"


class WineInitialDrawableTests(unittest.TestCase):
    def test_build_and_manifest_include_both_architectures(self):
        build, package, verify = (
            (ROOT / "scripts" / script).read_text()
            for script in ("build_winemac.sh", "package_app.sh", "verify_app.sh")
        )
        for script in (build, package, verify):
            self.assertIn(PATCH, script)
        self.assertIn('${INITIAL_DRAWABLE_CLEAR_PATCH_SHA256}', build.split("BUILD_KEY=", 1)[1].splitlines()[0])
        self.assertIn('apply --check "${INITIAL_DRAWABLE_CLEAR_PATCH}"', build)
        self.assertIn('apply "${INITIAL_DRAWABLE_CLEAR_PATCH}"', build)
        for arch, key in (("x86_64-windows", "WineD3DX64ModuleSHA256"),
                          ("i386-windows", "WineD3DX86ModuleSHA256")):
            self.assertIn(f"dlls/wined3d/{arch}/wined3d.dll", build)
            for script in (package, verify):
                self.assertIn(f"'{arch} wined3d.dll {key}'", script)
        for script in (package, verify):
            self.assertIn("WineD3DInitialDrawableClearPatchSHA256", script)

    @unittest.skipUnless(shutil.which("cc"), "A C compiler is required for the clear test")
    def test_first_clear_checks_default_framebuffer_status(self):
        # Compile the actual change with GL stubs to check which operations run.
        patch = (ROOT / "patches/wine-crossover" / PATCH).read_text()
        hunk = patch.split("@@", 2)[2].splitlines()[1:]
        implementation = "\n".join(line[1:] for line in hunk if line.startswith((" ", "+")))
        stubs = r'''
#include <assert.h>
#include <stdbool.h>
#include <string.h>

typedef unsigned int GLenum;
enum { ARB_FRAMEBUFFER_OBJECT, WINED3D_OK = 0,
       GL_DRAW_FRAMEBUFFER = 0x8ca9, GL_FRAMEBUFFER_COMPLETE = 0x8cd5,
       GL_FRAMEBUFFER_UNDEFINED = 0x8219, GL_FRAMEBUFFER_INCOMPLETE_ATTACHMENT = 0x8cd6,
       GL_COLOR_BUFFER_BIT = 0x4000, GL_DEPTH_BUFFER_BIT = 0x100, GL_STENCIL_BUFFER_BIT = 0x400 };
static GLenum status;
static char calls[8];
static size_t call_count;
static void record(char step) { assert(call_count < sizeof(calls) - 1); calls[call_count++] = step; }
static GLenum query(GLenum target) { assert(target == GL_DRAW_FRAMEBUFFER); record('q'); return status; }
static void color(float r, float g, float b, float a) { assert(!r && !g && !b && !a); record('c'); }
static void depth(double d) { assert(d == 1); record('d'); }
static void stencil(int s) { assert(!s); record('s'); }
static void clear(unsigned int mask)
{
    assert(mask == (GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT));
    record('C');
}
static void check(const char *call)
{
    assert(!strcmp(call, "glClear") || !strcmp(call, "glCheckFramebufferStatus"));
    record(!strcmp(call, "glClear") ? 'e' : 'E');
}
#define checkGLcall check
#define TRACE(...) record('t')

static struct gl_info
{
    bool supported[1];
    struct { GLenum (*glCheckFramebufferStatus)(GLenum); } fbo_ops;
    struct { struct {
        void (*p_glClearColor)(float, float, float, float);
        void (*p_glClearDepth)(double);
        void (*p_glClearStencil)(int);
        void (*p_glClear)(unsigned int);
    } gl; } gl_ops;
} info = {{false}, {query}, {{color, depth, stencil, clear}}};

static int initialize(bool new_drawable)
{
    const struct gl_info *gl_info = &info;
'''
        checks = r'''
    return WINED3D_OK;
}

static void expect(bool new_drawable, bool arb, GLenum framebuffer, const char *expected)
{
    info.supported[ARB_FRAMEBUFFER_OBJECT] = arb;
    status = framebuffer;
    memset(calls, 0, sizeof(calls));
    call_count = 0;
    assert(initialize(new_drawable) == WINED3D_OK);
    assert(!strcmp(calls, expected));
}

int main(void)
{
    expect(false, true, GL_FRAMEBUFFER_COMPLETE, "");
    expect(true, false, GL_FRAMEBUFFER_UNDEFINED, "cdsCe");
    expect(true, true, GL_FRAMEBUFFER_COMPLETE, "qEcdsCe");
    expect(true, true, GL_FRAMEBUFFER_UNDEFINED, "qEt");
    expect(true, true, GL_FRAMEBUFFER_INCOMPLETE_ATTACHMENT, "qEcdsCe");
    expect(true, true, 0, "qEcdsCe");
}
'''
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "initial-clear.c"
            executable = Path(directory) / "initial-clear"
            source.write_text(stubs + implementation + checks)
            subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", str(source),
                            "-o", str(executable)], check=True)
            subprocess.run([str(executable)], check=True)
