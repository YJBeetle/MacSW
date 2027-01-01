/* Run on an unobscured interactive desktop. Only sample our own test window. */
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <stdio.h>

static unsigned checks, failures;

static void paint(HWND window, COLORREF color)
{
    RECT rect;
    HDC dc = GetDC(window);
    HBRUSH brush = CreateSolidBrush(color);
    MSG msg;
    DWORD start;

    UpdateWindow(window);
    GetClientRect(window, &rect);
    FillRect(dc, &rect, brush);
    DeleteObject(brush);
    ReleaseDC(window, dc);
    GdiFlush();
    start = GetTickCount();
    while (GetTickCount() - start < 350)
    {
        while (PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE)) DispatchMessageW(&msg);
        Sleep(10);
    }
}

static HWND popup(int origin, int size, DWORD flags)
{
    HWND window = CreateWindowExW(WS_EX_TOPMOST | WS_EX_NOACTIVATE | flags,
        L"STATIC", L"", WS_POPUP | SS_OWNERDRAW, origin, origin, size, size, NULL, NULL, NULL, NULL);
    if (window && flags && !SetLayeredWindowAttributes(window, 0, 230, LWA_ALPHA))
    {
        DestroyWindow(window);
        return NULL;
    }
    if (window) ShowWindow(window, SW_SHOWNOACTIVATE);
    return window;
}

static void check(HDC dc, int x, int y, COLORREF expected)
{
    COLORREF pixel = GetPixel(dc, x, y);
    checks++;
    if (pixel == CLR_INVALID || pixel != expected)
    {
        fprintf(stderr, "FAIL (%d,%d) got %08lx expected %08lx\n", x, y, pixel, expected);
        failures++;
    }
}

int main(void)
{
    const int sizes[][2] = {{461,461}, {462,461}, {461,462}, {462,462}, {461,461}};
    HWND base, window;
    HDC screen, dc;
    HBITMAP bitmap, old;
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    base = popup(220, 580, 0);
    if (!base) return 2;
    paint(base, RGB(212,44,45));
    printf("dpi=%u desktop=%dx%d\n", GetDpiForWindow(base), GetSystemMetrics(SM_CXSCREEN),
           GetSystemMetrics(SM_CYSCREEN));
    screen = GetDC(NULL);
    dc = CreateCompatibleDC(screen);
    bitmap = CreateCompatibleBitmap(screen, 470, 470);
    old = SelectObject(dc, bitmap);
    if (!screen || !dc || !bitmap || !old) return 2;

    for (int layered = 0; layered <= 1; layered++)
    {
        window = popup(280, 461, layered ? WS_EX_LAYERED : 0);
        if (!window) return 2;
        for (unsigned i = 0; i < sizeof(sizes)/sizeof(sizes[0]); i++)
        {
            int w = sizes[i][0], h = sizes[i][1];
            COLORREF bg, fg;
            if (!SetWindowPos(window, NULL, 280, 280, w, h, SWP_NOACTIVATE | SWP_NOZORDER)) return 2;
            paint(window, RGB(48,198,102));
            if (!BitBlt(dc, 0, 0, 470, 470, screen, 280, 280, SRCCOPY)) return 2;
            /* Reference the composited colors so color management and layered alpha are included. */
            bg = GetPixel(dc, 468, 468);
            fg = GetPixel(dc, 80, 80);
            if (GetRValue(bg) <= GetGValue(bg) || GetGValue(fg) <= GetRValue(fg)) return 2;
            printf("layered=%d size=%dx%d\n", layered, w, h);
            check(dc, w-1, 80, fg);
            check(dc, 80, h-1, fg);
            check(dc, w-1, h-1, fg);
            check(dc, w, 80, bg);
            check(dc, 80, h, bg);
            check(dc, w, h, bg);
        }
        /* A custom region must survive a resize. Removing it must restore padding clipping. */
        if (!SetWindowRgn(window, CreateRectRgn(0,0,300,300), TRUE)) return 2;
        for (int i = 0; i < 3; i++)
        {
            if (i == 2 && !SetWindowRgn(window, NULL, TRUE)) return 2;
            if (!SetWindowPos(window, NULL, 280, 280, i == 0 ? 462 : 461, 461,
                              SWP_NOACTIVATE | SWP_NOZORDER)) return 2;
            paint(window, RGB(48,198,102));
            if (!BitBlt(dc, 0, 0, 470, 470, screen, 280, 280, SRCCOPY)) return 2;
            check(dc, 400, 80, i == 2 ? GetPixel(dc, 80, 80) : GetPixel(dc, 468, 468));
            check(dc, 80, 461, GetPixel(dc, 468, 468));
        }
        DestroyWindow(window);
    }
    SelectObject(dc, old);
    DeleteObject(bitmap);
    DeleteDC(dc);
    ReleaseDC(NULL, screen);
    DestroyWindow(base);
    printf("popup edges: %u checks, %u failures\n", checks, failures);
    return failures ? 1 : 0;
}
