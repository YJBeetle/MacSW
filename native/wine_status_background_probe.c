/* Build as SLDWORKS.exe in a scratch directory, with the v6 manifest.
 * Exercise the frame subclass in-process without CAD or screen capture. */
#define UNICODE
#include <windows.h>
#include <commctrl.h>
#include <stdio.h>

static COLORREF background;
static int calls;
static BOOL nested, decline;
static LRESULT CALLBACK erase(HWND w, UINT m, WPARAM wp, LPARAM lp, UINT_PTR id, DWORD_PTR data)
{
    if (m == WM_ERASEBKGND)
    {
        HDC dc = (HDC)wp;
        RECT r;
        GetClientRect(w, &r);
        ++calls;
        if (decline)
            return FALSE;
        if (nested && calls == 1)
            SendMessageW(w, WM_PRINTCLIENT, wp, PRF_CLIENT);
        SetDCBrushColor(dc, background);
        FillRect(dc, &r, GetStockObject(DC_BRUSH));
        return TRUE;
    }
    return DefSubclassProc(w, m, wp, lp);
}

int main(void)
{
    INITCOMMONCONTROLSEX init = {sizeof(init), ICC_BAR_CLASSES};
    int ends[18], failures = 0;
    InitCommonControlsEx(&init);
    HWND frame =
        CreateWindowW(L"STATIC", L"Probe", WS_POPUP, -10000, -10000, 720, 120, NULL, NULL, NULL, NULL);
    HWND bar = CreateWindowW(STATUSCLASSNAMEW, L"", WS_CHILD | WS_VISIBLE | SBARS_SIZEGRIP, 0, 0, 0, 0, frame,
                             (HMENU)0xe801, NULL, NULL);
    if (!bar || !SetWindowSubclass(bar, erase, 0, 0))
        return 2;
    for (int i = 0; i < 18; i++)
        ends[i] = (i + 1) * 40;
    SendMessageW(bar, SB_SETPARTS, 18, (LPARAM)ends);
    for (int i = 0; i < 18; i++)
        SendMessageW(bar, SB_SETTEXTW, i | SBT_NOBORDERS | (i < 9 ? SBT_OWNERDRAW : 0), 0);
    ShowWindow(frame, SW_SHOWNOACTIVATE);
    HDC screen = GetDC(NULL), dc = CreateCompatibleDC(screen);
    HBITMAP bmp = CreateCompatibleBitmap(screen, 720, 120);
    HGDIOBJ old = SelectObject(dc, bmp);
    RECT r;
    GetClientRect(bar, &r);
    for (int i = 0; i < 8; i++)
    {
        background = i == 0 ? RGB(72, 72, 72) : RGB(234, 234, 234);
        if (i == 2)
            SetWindowLongPtrW(bar, GWLP_ID, 99);
        if (i == 3)
        {
            SetWindowLongPtrW(bar, GWLP_ID, 0xe801);
            SendMessageW(bar, SB_SETTEXTW, 2, (LPARAM)L"");
        }
        if (i == 4)
        {
            SendMessageW(bar, SB_SETTEXTW, 2 | SBT_NOBORDERS | SBT_OWNERDRAW, 0);
            SendMessageW(bar, SB_SETBKCOLOR, 0, RGB(1, 2, 3));
        }
        if (i == 5)
        {
            SendMessageW(bar, SB_SETBKCOLOR, 0, CLR_DEFAULT);
            SendMessageW(bar, SB_SETTEXTW, 0 | SBT_NOBORDERS, (LPARAM)L"");
        }
        if (i == 6)
            SendMessageW(bar, SB_SETTEXTW, 0 | SBT_NOBORDERS | SBT_OWNERDRAW, 0);
        nested = i == 6;
        decline = i == 7;
        calls = 0;
        PatBlt(dc, 0, 0, 720, 120, BLACKNESS);
        SendMessageW(bar, WM_PRINTCLIENT, (WPARAM)dc, PRF_CLIENT);
        COLORREF pixel = GetPixel(dc, 50, r.bottom / 2);
        printf("case=%d calls=%d pixel=%06lx\n", i, calls, pixel);
        if (i < 2 || nested)
        {
            if (calls != 1 || pixel != background)
                ++failures;
        }
        else if (decline)
        {
            if (calls != 1 || pixel == RGB(0, 0, 0) || pixel == CLR_INVALID)
                ++failures;
        }
        else if (calls != 0)
            ++failures;
    }
    SelectObject(dc, old);
    DeleteObject(bmp);
    DeleteDC(dc);
    ReleaseDC(NULL, screen);
    DestroyWindow(frame);
    return failures;
}
