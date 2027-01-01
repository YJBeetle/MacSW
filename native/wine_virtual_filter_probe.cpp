// Reproduce SW's filter submission inside OnFolderChange without opening any document.
#define UNICODE
#include <windows.h>
#include <shlobj.h>
#include <dlgs.h>
#include <cstdio>
#include <initializer_list>

static HWND dialog;
static unsigned errors;

static BOOL CALLBACK find_dialog(HWND hwnd, LPARAM)
{
    if (!GetDlgItem(hwnd, edt1) || !GetDlgItem(hwnd, cmb1)) return TRUE;
    dialog = hwnd;
    return FALSE;
}

static LRESULT CALLBACK observe(int code, WPARAM wp, LPARAM lp)
{
    HWND hwnd = reinterpret_cast<HWND>(wp);
    if (code == HCBT_ACTIVATE && dialog && GetWindow(hwnd, GW_OWNER) == dialog)
    {
        WCHAR text[128] = {};
        GetDlgItemTextW(hwnd, 65535, text, ARRAYSIZE(text));
        if (!wcscmp(text, L"File does not exist")) ++errors;
        else errors += 100;
        PostMessageW(hwnd, WM_COMMAND, IDOK, 0);
    }
    return CallNextHookEx(nullptr, code, wp, lp);
}

struct Events final : IFileDialogEvents
{
    const WCHAR *name;
    bool submitted = false;
    explicit Events(const WCHAR *value) : name(value) {}
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void **out) override
    {
        *out = nullptr;
        if (iid != IID_IUnknown && iid != IID_IFileDialogEvents) return E_NOINTERFACE;
        *out = static_cast<IFileDialogEvents *>(this);
        AddRef();
        return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return 2; }
    ULONG STDMETHODCALLTYPE Release() override { return 1; }
    HRESULT STDMETHODCALLTYPE OnFolderChange(IFileDialog *dlg) override
    {
        if (submitted) return S_OK;
        EnumThreadWindows(GetCurrentThreadId(), find_dialog, 0);
        submitted = dialog && SUCCEEDED(dlg->SetFileName(name));
        if (submitted) SendMessageW(dialog, WM_COMMAND, IDOK, 0);
        dlg->Close(HRESULT_FROM_WIN32(ERROR_CANCELLED));
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE OnFileOk(IFileDialog *) override { errors += 100; return S_FALSE; }
    HRESULT STDMETHODCALLTYPE OnFolderChanging(IFileDialog *, IShellItem *) override { return S_OK; }
    HRESULT STDMETHODCALLTYPE OnSelectionChange(IFileDialog *) override { return S_OK; }
    HRESULT STDMETHODCALLTYPE OnTypeChange(IFileDialog *) override { return S_OK; }
    HRESULT STDMETHODCALLTYPE OnShareViolation(IFileDialog *, IShellItem *, FDE_SHAREVIOLATION_RESPONSE *) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE OnOverwrite(IFileDialog *, IShellItem *, FDE_OVERWRITE_RESPONSE *) override { return E_NOTIMPL; }
};

int main()
{
    if (FAILED(CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED))) return 2;
    SetEnvironmentVariableW(L"MACSW_NATIVE_FILE_PANEL", L"probe");
    HHOOK hook = SetWindowsHookExW(WH_CBT, observe, nullptr, GetCurrentThreadId());
    IShellItem *computer = nullptr;
    if (!hook || FAILED(SHGetKnownFolderItem(FOLDERID_ComputerFolder, KF_FLAG_DEFAULT,
                                              nullptr, IID_PPV_ARGS(&computer)))) return 2;
    const COMDLG_FILTERSPEC all = {L"All files", L"*.*"};
    unsigned failed = 0;
    for (const auto &test : {L"*.*", L"*.SLDPRT", L"missing-file.SLDPRT"})
    {
        IFileDialog *dlg = nullptr;
        Events events(test);
        DWORD cookie;
        dialog = nullptr;
        errors = 0;
        if (FAILED(CoCreateInstance(CLSID_FileOpenDialog, nullptr, CLSCTX_INPROC_SERVER,
                                    IID_PPV_ARGS(&dlg))) ||
            FAILED(dlg->SetFolder(computer)) || FAILED(dlg->SetFileTypes(1, &all)) ||
            FAILED(dlg->SetDefaultExtension(L"SLDPRT")) || FAILED(dlg->Advise(&events, &cookie))) return 2;
        HRESULT hr = dlg->Show(nullptr);
        printf("%ls submitted=%d errors=%u hr=%08lx\n", test, events.submitted, errors, hr);
        if (!events.submitted || hr != HRESULT_FROM_WIN32(ERROR_CANCELLED) ||
            errors != (test[0] == L'*' ? 0u : 1u)) ++failed;
        dlg->Unadvise(cookie);
        dlg->Release();
    }
    computer->Release();
    UnhookWindowsHookEx(hook);
    CoUninitialize();
    return failed ? 1 : 0;
}
