"""Run the patched Wine caption code against simulated GDI and mouse events."""
import argparse
from pathlib import Path
import subprocess
import tempfile


def probe(s):
    return (r'''

#include "config.h"
#include <stdarg.h>
#include "windef.h"
#include "winbase.h"
#include "wingdi.h"
#include "winuser.h"
#include <assert.h>
#include <string.h>
#define ARRAY_SIZE(x) (sizeof(x) / sizeof(*(x)))
static TRIVERTEX pixels[10];
#define NtGdiGradientFill(dc, v, n, m, l, k) (memcpy(pixels, v, sizeof pixels), 1)
'''+s[s.index('#define SW_HOT_MIN'):s.index('static BOOL draw_frame_caption')]+r'''

#define WIN_NCACTIVATED 4
static unsigned statebits = 4, draws, tracks;
static int allowed = 1, tracking_ok = 1, dc_ok = 1;
static TRACKMOUSEEVENT existing;
static BOOL track(TRACKMOUSEEVENT *event) {
    if (event->dwFlags == TME_QUERY) {
        *event = existing;
        return TRUE;
    }
    tracks++;
    if (!tracking_ok)
        return FALSE;
    existing = *event;
    return TRUE;
}
#define win_get_flags(h) statebits
#define win_set_flags(h, n, m) statebits = ((statebits & ~(m)) | (n))
#define sw_document_caption(h) allowed
#define NtUserTrackMouseEvent(e) track(e)
#define NtUserGetWindowDC(h) (dc_ok ? (HDC)1 : NULL)
#define get_window_long(h, i) 0
#define draw_min_button(...) draws = 10 * draws + 1
#define draw_max_button(...) draws = 10 * draws + 2
#define draw_close_button(...) draws = 10 * draws + 3
#define get_menu_state(...) 0
#define NtUserReleaseDC(h, d) (void)0
'''+s[s.index('static void update_sw_caption_hover'):s.index('static LRESULT handle_nc_mouse_move')]+r'''

int main(void) {
    int dpi, kind, active, mod;
    int types[] = {DFCS_CAPTIONCLOSE, DFCS_CAPTIONMIN, DFCS_CAPTIONMAX, DFCS_CAPTIONRESTORE};
    int modifiers[] = {0, DFCS_PUSHED, DFCS_INACTIVE, DFCS_INACTIVE | DFCS_PUSHED};
    for (dpi = 96; dpi <= 288; dpi += 24)
        for (kind = 0; kind < 4; kind++)
            for (active = 0; active < 2; active++)
                for (mod = 0; mod < 4; mod++) {
                    RECT r = {0, 0, 35 * dpi / 96, 20 * dpi / 96};
                    TRIVERTEX base[10];
                    assert(draw_sw_caption_face(0, &r, types[kind] | modifiers[mod], active));
                    memcpy(base, pixels, sizeof base);
                    assert(draw_sw_caption_face(0, &r, types[kind] | modifiers[mod] | DFCS_HOT,
                                                active));
                    assert(!!memcmp(base, pixels, sizeof base) == (active && !mod));
                }
#define move(h) update_sw_caption_hover((HWND)1, h)
    move(HTMINBUTTON);
    move(HTMINBUTTON);
    assert(draws == 1 && tracks == 1);
    move(HTMAXBUTTON);
    assert(draws == 112 && tracks == 1);
    move(HTCLOSE);
    assert(draws == 11223 && tracks == 1);
    move(0);
    assert(draws == 112233 && statebits == 4);
    allowed = 0;
    move(HTCLOSE);
    assert(draws == 112233);
    allowed = 1;
    statebits = 0;
    move(HTCLOSE);
    assert(draws == 112233);
    statebits = WIN_NCACTIVATED | 0x80;
    draws = tracks = 0;
    existing = (TRACKMOUSEEVENT){sizeof(existing), TME_NONCLIENT | TME_HOVER, (HWND)1, 123};
    tracking_ok = 0;
    move(HTCLOSE);
    assert(!draws && statebits == (WIN_NCACTIVATED | 0x80));
    tracking_ok = 1;
    dc_ok = 0;
    move(HTCLOSE);
    assert(!draws && !(statebits & SW_HOT_MASK));
    assert(existing.dwHoverTime == 123 &&
           existing.dwFlags == (TME_NONCLIENT | TME_HOVER | TME_LEAVE));
    dc_ok = 1;
    move(HTCLOSE);
    assert(draws == 3 && tracks == 2);
    move(HTCAPTION);
    assert(draws == 33 && statebits == (WIN_NCACTIVATED | 0x80));
    move(HTMINBUTTON);
    dc_ok = 0;
    move(0);
    assert(statebits == (WIN_NCACTIVATED | 0x80));
}
''')


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Wine source after applying 0028")
    parser.add_argument("build", type=Path, help="Configured Wine build directory")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "caption"
        source = (args.source / "dlls/win32u/defwnd.c").read_text()
        subprocess.run(["cc", "-std=gnu11", "-Werror", "-I", args.build / "include",
                        "-I", args.source / "include", "-x", "c", "-", "-o", exe],
                       input=probe(source), text=True, check=True)
        subprocess.run([exe], check=True)
        print("Caption hover passed: 288 face combinations and pointer transitions")
