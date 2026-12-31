"""Upgrade a managed bottle and switch between Rosetta and FEX.

Receipt inspection never launches Wine. Architecture changes prepare and
validate an APFS clone under the launch lock, then swap the original path.
Same-runtime Rosetta upgrades retain the existing in-place policy.
"""
import argparse
import ctypes
import errno
from contextlib import contextmanager, nullcontext
import fcntl
import hashlib
import json
import os
import platform
from pathlib import Path
import plistlib
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import uuid

MODULES = {
    "WineMacModuleSHA256": "lib/wine/x86_64-unix/winemac.so",
    "WineInputModuleSHA256": "lib/wine/x86_64-unix/win32u.so",
    "WineCOMBaseModuleSHA256": "lib/wine/x86_64-windows/combase.dll",
    "WineUser32ModuleSHA256": "lib/wine/x86_64-windows/user32.dll",
    "WineComctl32V6ModuleSHA256": "lib/wine/x86_64-windows/comctl32_v6.dll",
    "WineNtdllModuleSHA256": "lib/wine/x86_64-unix/ntdll.so",
    "WineLoaderSHA256": "lib/wine/x86_64-unix/MacSW",
    "MonoPatchSHA256": "share/wine/mono/wine-mono-{MonoVersion}/bin/libmono-2.0-x86.dll",
    "MonoMscorlibSHA256": "share/wine/mono/wine-mono-{MonoVersion}/lib/mono/4.5/mscorlib.dll",
    "MonoRegAsmX86SHA256": "lib/wine/i386-windows/regasm.exe",
    "MonoRegAsmX64SHA256": "lib/wine/x86_64-windows/regasm.exe",
}

MSXML_MODULES = {
    "WineMSXML3ModuleSHA256": "lib/wine/x86_64-windows/msxml3.dll",
}
MSXML_IDENTITY_KEYS = ("WineMSXMLSchemaPatchSHA256", *MSXML_MODULES)

WBEMPROX_MODULES = {
    "WineWbemproxModuleSHA256": "lib/wine/x86_64-windows/wbemprox.dll",
}
WBEMPROX_IDENTITY_KEYS = ("WineWbemproxPatchSHA256", *WBEMPROX_MODULES)

FILE_MANAGER_MODULES = {
    "WineShell32X64ModuleSHA256": "lib/wine/x86_64-windows/shell32.dll",
    "WineShell32X86ModuleSHA256": "lib/wine/i386-windows/shell32.dll",
    "WineExplorerX64ModuleSHA256": "lib/wine/x86_64-windows/explorer.exe",
    "WineExplorerX86ModuleSHA256": "lib/wine/i386-windows/explorer.exe",
}
FILE_MANAGER_IDENTITY_KEYS = ("WineNativeFileManagerPatchSHA256", *FILE_MANAGER_MODULES)
FILE_PANEL_MODULES = {
    "WineComdlg32X64ModuleSHA256": "lib/wine/x86_64-windows/comdlg32.dll",
    "WineComdlg32X86ModuleSHA256": "lib/wine/i386-windows/comdlg32.dll",
}
FILE_PANEL_IDENTITY_KEYS = ("WineNativeFilePanelPatchSHA256", *FILE_PANEL_MODULES)

D3D_MODULES = {
    "WineD3DX64ModuleSHA256": "lib/wine/x86_64-windows/wined3d.dll",
    "WineD3DX86ModuleSHA256": "lib/wine/i386-windows/wined3d.dll",
}
D3D_IDENTITY_KEYS = ("WineD3DInitialDrawableClearPatchSHA256", *D3D_MODULES)

FEX_PE_MODULES = {
    "FEXWinebootARM64SHA256": "lib/wine/aarch64-windows/wineboot.exe",
    **{f"FEX{label}{cpu}SHA256": f"lib/wine/{arch}/{filename}"
       for label, filename in (
           ("COMBase", "combase.dll"),
           ("Shell32", "shell32.dll"),
           ("Comdlg32", "comdlg32.dll"),
           ("Explorer", "explorer.exe"),
           ("MSXML3", "msxml3.dll"),
           ("User32", "user32.dll"),
           ("Comctl32V6", "comctl32_v6.dll"),
           ("Wbemprox", "wbemprox.dll"),
           ("Dnsapi", "dnsapi.dll"),
           ("WineD3D", "wined3d.dll"),
       )
       for cpu, arch in (("ARM64", "aarch64-windows"), ("X86", "i386-windows"))},
}
# FEX translates the guest CLR as well as the application. The ARM64
# engine alone does not cover x64 CCWs or 32-bit COM helpers.
FEX_MONO_OVERLAYS = {
    "FEXMonoX64SHA256": ("MonoCCWModuleSHA256", "bin/libmono-2.0-x86_64.dll"),
    "FEXMonoX86SHA256": ("MonoPatchSHA256", "bin/libmono-2.0-x86.dll"),
    "FEXMonoMscorlibSHA256": ("MonoMscorlibSHA256", "lib/mono/4.5/mscorlib.dll"),
}
FEX_MONO_LOCAL = {key: relative for key, (_, relative) in FEX_MONO_OVERLAYS.items()}
FEX_MONO_LOCAL["FEXMonoDLLSHA256"] = "bin/libmono-2.0-arm64.dll"
# Pre-overlay 11.3.0 installations could park the stock MSI without recording its hash.
LEGACY_MONO_ARM64 = "03d9223853e9581420a937091ed516a0aec2534060cef63214baff603308d090"
FEX_MODULES = {
    **{key: "share/wine/mono/wine-mono-{FEXMonoVersion}/" + path
       for key, (_, path) in FEX_MONO_OVERLAYS.items()},
    "FEXLoaderSHA256": "lib/wine/aarch64-unix/MacSW.app/Contents/MacOS/wine",
    "FEXWineSHA256": "bin/wine",
    "FEXWineserverSHA256": "bin/wineserver",
    "FEXNtdllSHA256": "lib/wine/aarch64-unix/ntdll.so",
    "FEXWinsockSHA256": "lib/wine/aarch64-unix/ws2_32.so",
    "FEXDnsUnixSHA256": "lib/wine/aarch64-unix/dnsapi.so",
    "FEXLocalResolverSHA256": "lib/wine/aarch64-unix/macsw-resolver",
    "FEXWin32uSHA256": "lib/wine/aarch64-unix/win32u.so",
    "FEXWinemacSHA256": "lib/wine/aarch64-unix/winemac.so",
    "FEXEmulatorAMD64SHA256": "lib/wine/aarch64-windows/libarm64ecfex.dll",
    "FEXEmulatorX86SHA256": "lib/wine/aarch64-windows/libwow64fex.dll",
    "FEXProbeX64SHA256": "probe-x64.exe",
    "FEXMonoMSISHA256": "share/wine/mono/wine-mono-{FEXMonoVersion}-arm64.msi",
    "FEXMonoDLLSHA256": "share/wine/mono/wine-mono-{FEXMonoVersion}/bin/libmono-2.0-arm64.dll",
    **FEX_PE_MODULES,
}
FEX_IDENTITY_KEYS = ("FEXVersion", "FEXRuntimeSHA256", "FEXRuntimeSourceCommit", "FEXEmulatorVersion",
                     "FEXToolchainSHA256", "FEXPatchSHA256", "FEXMonoVersion", "FEXMonoRuntimeSHA256",
                     *FEX_MODULES)
FEX_WOW64 = {"amd64": "FEXEmulatorAMD64SHA256", "x86": "FEXEmulatorX86SHA256"}
PREFIX_MARKER = ".macsw-wine-prefix-id"
MACSW_TEAM = "84GS944T65"
MACSW_BUNDLE = "com.yjbeetle.macsw"
FEX_LOADER_BUNDLE = "com.yjbeetle.macsw.winearm64lab.loader"

# Older baseline receipts predate these modules. New manifests must bind the
# entire extension group; partial declarations never weaken verification.
TOOLBOX_MODULES = {
    "MonoCCWModuleSHA256": "share/wine/mono/wine-mono-{MonoVersion}/bin/libmono-2.0-x86_64.dll",
    "MonoBTLSModuleSHA256": "share/wine/mono/wine-mono-{MonoVersion}/lib/x86_64/libmono-btls-shared.dll",
}


def state_root(prefix):
    if prefix.is_symlink() or prefix.name in ("", ".", "..") or len(prefix.parts) < 3:
        raise RuntimeError("容器路径不安全，拒绝迁移。")
    return prefix.parent / ("." + prefix.name + ".wine-runtime")


def has_wbemprox(values):
    # Older manifests can contain the MAC compatibility patch without the IP fix.
    keys = WBEMPROX_IDENTITY_KEYS
    if "WineWbemproxIPPatchSHA256" in values:
        keys = (*keys, "WineWbemproxIPPatchSHA256")
    if not any(key in values for key in keys):
        return False
    if not all(values.get(key) for key in keys):
        raise RuntimeError("App 的 WMI 运行时身份不完整。")
    return True


def identity(contents, runtime="rosetta"):
    with (contents / "Resources/BuildManifest.plist").open("rb") as stream:
        manifest = plistlib.load(stream)
    values = {key: value for key, value in manifest.items()
              if key.startswith(("Wine", "Mono")) and isinstance(value, str)}
    if not all(values.get(key) for key in ("WineVersion", "MonoVersion", *MODULES)):
        raise RuntimeError("App 的 Wine/Mono 构建身份不完整，请重新下载完整 App。")
    if any(key in values for key in MSXML_IDENTITY_KEYS) and not all(values.get(key) for key in MSXML_IDENTITY_KEYS):
        raise RuntimeError("App 的 MSXML 运行时身份不完整。")
    has_wbemprox(values)
    if any(key in values for key in TOOLBOX_MODULES) and not all(values.get(key) for key in TOOLBOX_MODULES):
        raise RuntimeError("App 的 Toolbox 运行时身份不完整。")
    if any(key in values for key in FILE_MANAGER_IDENTITY_KEYS) and not all(values.get(key) for key in FILE_MANAGER_IDENTITY_KEYS):
        raise RuntimeError("App 的 Finder 桥接运行时身份不完整。")
    if any(key in values for key in FILE_PANEL_IDENTITY_KEYS) and not all(values.get(key) for key in FILE_PANEL_IDENTITY_KEYS):
        raise RuntimeError("App 的原生文件面板运行时身份不完整。")
    if any(key in values for key in D3D_IDENTITY_KEYS) and not all(values.get(key) for key in D3D_IDENTITY_KEYS):
        raise RuntimeError("App 的 WineD3D 运行时身份不完整。")
    if runtime == "fex":
        fex = {key: value for key, value in manifest.items()
               if key.startswith("FEX") and isinstance(value, str)}
        if (not all(fex.get(key) for key in FEX_IDENTITY_KEYS)
                or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", fex.get("FEXMonoVersion", ""))
                or any(not re.fullmatch(r"[a-f0-9]{64}", v) for k, v in fex.items() if k.endswith("SHA256"))):
            raise RuntimeError("App 的 FEX 运行时身份不完整；请使用包含 FEX 的完整签名版本。")
        values.update(fex)
    return values


def is_fex_only(contents):
    info = contents / "Info.plist"
    return info.is_file() and plistlib.loads(info.read_bytes()).get("MacSWWineVariant") == "fex"


MANAGED_COM_FILES = {
    "MonoMscorlibSHA256": "mscorlib.dll",
    "MonoRegAsmX86SHA256": "regasm-x86.exe",
    "MonoRegAsmX64SHA256": "regasm-x64.exe",
}


def verify_app(contents, values):
    if is_fex_only(contents):
        if not all(values.get(key) for key in FEX_IDENTITY_KEYS):
            raise RuntimeError("此 MacSW 安装包仅包含 FEX。")
        for key in MANAGED_COM_FILES:
            managed_com_file(contents, values, key)
        verify_modules(runtime_root(contents, "fex"), values, FEX_MODULES)
        return
    modules = dict(MODULES)
    if any(key in values for key in FILE_PANEL_IDENTITY_KEYS):
        if not all(values.get(key) for key in FILE_PANEL_IDENTITY_KEYS):
            raise RuntimeError("App 的原生文件面板运行时身份不完整。")
        modules.update(FILE_PANEL_MODULES)
    if any(key in values for key in MSXML_IDENTITY_KEYS):
        if not all(values.get(key) for key in MSXML_IDENTITY_KEYS):
            raise RuntimeError("App 的 MSXML 运行时身份不完整。")
        modules.update(MSXML_MODULES)
    if has_wbemprox(values):
        modules.update(WBEMPROX_MODULES)
    if any(key in values for key in TOOLBOX_MODULES):
        if not all(values.get(key) for key in TOOLBOX_MODULES):
            raise RuntimeError("App 的 Toolbox 运行时身份不完整。")
        modules.update(TOOLBOX_MODULES)
    if any(key in values for key in FILE_MANAGER_IDENTITY_KEYS):
        if not all(values.get(key) for key in FILE_MANAGER_IDENTITY_KEYS):
            raise RuntimeError("App 的 Finder 桥接运行时身份不完整。")
        modules.update(FILE_MANAGER_MODULES)
    if any(key in values for key in D3D_IDENTITY_KEYS):
        if not all(values.get(key) for key in D3D_IDENTITY_KEYS):
            raise RuntimeError("App 的 WineD3D 运行时身份不完整。")
        modules.update(D3D_MODULES)
    verify_modules(contents / "Frameworks/wine", values, modules)


def file_digest(path):
    with path.open("rb") as stream:
        hasher = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
        return hasher.hexdigest()


def verify_modules(runtime, values, modules):
    for key, relative in modules.items():
        path = runtime / relative.format(**values)
        if file_digest(path) != values[key]:
            raise RuntimeError(f"Wine/Mono 模块校验失败：{key}；未升级容器。")


def runtime_root(contents, runtime):
    return contents / ("Resources/WineFEX" if runtime == "fex" else "Frameworks/wine")


def loader_path(contents, runtime):
    wine = runtime_root(contents, runtime)
    return wine / ("bin/wine" if runtime == "fex" else "lib/wine/x86_64-unix/MacSW")


def verify_switch_app(contents, values, runtime):
    # Bind the code seal to the published Developer ID, including the separately
    # provisioned loader. A valid ad-hoc seal alone gives no provenance guarantee.
    targets = [(contents.parent, MACSW_BUNDLE, ["--deep"])]
    if runtime == "fex":
        targets.append((runtime_root(contents, runtime) / "lib/wine/aarch64-unix/MacSW.app",
                        FEX_LOADER_BUNDLE, []))
    for path, identifier, options in targets:
        requirement = (f'identifier "{identifier}" and anchor apple generic and '
                       'certificate 1[field.1.2.840.113635.100.6.2.6] exists and '
                       'certificate leaf[field.1.2.840.113635.100.6.1.13] exists and '
                       f'certificate leaf[subject.OU] = "{MACSW_TEAM}"')
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", *options,
                        "-R=" + requirement, str(path)], check=True, timeout=90)
    verify_app(contents, values)
    if runtime == "fex":
        wine = runtime_root(contents, runtime)
        verify_modules(wine, values, FEX_MODULES)
        loader = wine / "lib/wine/aarch64-unix/MacSW.app"
        result = subprocess.run(["/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", str(loader)],
                                check=True, capture_output=True, timeout=30)
        rights = plistlib.loads(result.stdout)
        if (rights.get("com.apple.developer.cross-architecture-support") is not True
                or rights.get("com.apple.developer.team-identifier") != MACSW_TEAM
                or rights.get("com.apple.application-identifier") != f"{MACSW_TEAM}.{FEX_LOADER_BUNDLE}"):
            raise RuntimeError("App 的 FEX loader 权限不匹配。")


def verify_seal(contents):
    # Unsigned source-build fixtures have no resource seal. Keep this separate
    # from verify_app: packaging checks module hashes before the outer re-sign.
    if not (contents / "_CodeSignature/CodeResources").exists():
        return
    try:
        result = subprocess.run(
            ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(contents.parent)],
            capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"无法验证 App 签名，已停止迁移，未执行 Wine：{contents.parent}") from error
    if result.returncode:
        raise RuntimeError(
            f"App 签名校验失败，已停止迁移，未执行 Wine：{contents.parent}。"
            "请重新下载完整 App；未修改容器，勿跳过安全检查。")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    # fsync before publication so a power loss cannot expose a partial receipt.
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
            sync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


def managed(prefix):
    main = Path.home() / "Library/Application Support/MacSW/bottle"
    return prefix.absolute() == main or state_root(prefix).exists()


def read_metadata(path):
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"运行时状态文件不安全：{path}")
    value = read_json(path)
    if not isinstance(value, dict):
        raise RuntimeError(f"运行时状态文件格式无效：{path}")
    return value


def receipt_runtime(receipt):
    if receipt.get("format") in (1, 2) and "runtime" not in receipt:
        return "rosetta"
    if receipt.get("format") == 3 and receipt.get("runtime") == "fex":
        return "fex"
    raise RuntimeError("容器的 Wine 运行时记录格式无效。")


def prefix_matches(prefix, receipt):
    marker = prefix / PREFIX_MARKER
    return (not marker.is_symlink() and marker.is_file() and bool(receipt.get("prefix_id"))
            and marker.read_text(encoding="utf-8").strip() == receipt["prefix_id"])


def selected_runtime(prefix):
    root = state_root(prefix)
    if root.is_symlink():
        raise RuntimeError("Wine 运行时状态目录不能是符号链接。")
    receipt_path = root / "receipt.json"
    if not receipt_path.exists() and not receipt_path.is_symlink():
        return "rosetta"
    receipt = read_metadata(receipt_path)
    runtime = receipt_runtime(receipt)
    if runtime == "fex" and not prefix_matches(prefix, receipt):
        raise RuntimeError("FEX 容器身份不匹配，请在维护中处理。")
    return runtime


def status(contents, prefix):
    root = state_root(prefix)
    pending = root / "pending.json"
    if root.is_symlink():
        return "invalid"
    if pending.exists() or pending.is_symlink():
        return "recovery"
    if not managed(prefix):
        return "unmanaged"
    receipt = root / "receipt.json"
    has_drive = (prefix / "drive_c").exists()
    if not receipt.exists() and not receipt.is_symlink():
        if has_drive and is_fex_only(contents):
            return "invalid"
        return "baseline" if has_drive else "fresh"
    try:
        old = read_metadata(receipt)
        runtime = receipt_runtime(old)
    except (OSError, ValueError, RuntimeError):
        return "invalid"
    if runtime == "fex" and not prefix.exists():
        # Deletion completed before the separate receipt reset. Never launch
        # or recreate the prefix here. The installer must confirm the reset.
        return "interrupted-clean"
    if runtime == "fex" and old.get("installation_pending") is True:
        if not prefix_matches(prefix, old):
            return "invalid"
        try:
            matches = (old.get("identity") == identity(contents, runtime)
                       and old.get("active_app") == str(contents.parent.resolve()))
        except (OSError, ValueError, RuntimeError):
            return "invalid"
        return "installing-fex" if matches else "resume-fex"
    if not has_drive:
        return "invalid" if runtime == "fex" else "fresh"
    if is_fex_only(contents) and runtime == "rosetta":
        prior = old.get("identity")
        if (not prefix_matches(prefix, old) or not isinstance(prior, dict)
                or not all(prior.get(k) for k in ("WineVersion", "MonoVersion"))):
            return "invalid"
        return "requires-fex-migration"
    if not prefix_matches(prefix, old):
        return "invalid" if runtime == "fex" else "baseline"
    if runtime == "rosetta" and local_arm_mono(prefix).is_file():
        return "upgrade"
    matches_path = not old.get("active_app") or old["active_app"] == str(contents.parent.resolve())
    try:
        values = identity(contents, runtime)
    except (OSError, ValueError, RuntimeError):
        if runtime == "fex":
            return "upgrade"
        raise
    return "ready" if old.get("identity") == values and matches_path else "upgrade"


def require_ready(contents, prefix):
    check_launch_state(status(contents, prefix))


def check_launch_state(value):
    if value not in ("ready", "fresh", "unmanaged"):
        raise RuntimeError("Wine 容器需要版本确认、升级或重试；请在 MacSW 设置 → 维护中处理，未启动新版 Wine。")


class LaunchBusy(RuntimeError):
    pass


@contextmanager
def launch_lock(prefix, exclusive=False):
    root = state_root(prefix)
    root.mkdir(parents=True, exist_ok=True)
    if root.is_symlink():
        raise RuntimeError("Wine 升级状态目录不能是符号链接。")
    descriptor = os.open(root / "launch.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as lock:
        os.set_inheritable(descriptor, False)
        try:
            fcntl.flock(lock, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise LaunchBusy("Wine 容器升级或启动正在执行，请稍后重试。") from error
        yield root


def daemon_preflight(contents, prefix):
    """Return the selected engine or a lifecycle error before any host launch."""
    state, engine = "invalid", None
    try:
        with launch_lock(prefix) if managed(prefix) else nullcontext():
            state = status(contents, prefix)
            engine = selected_runtime(prefix)
            check_launch_state(state)
    except (RuntimeError, OSError, ValueError, KeyError, TypeError) as error:
        if isinstance(error, LaunchBusy):
            state = "upgrading" if (state_root(prefix) / "pending.json").is_file() else "maintenance"
        print(str(error), file=sys.stderr)
        print(json.dumps({
            "success": False,
            "error": {"code": "MacSWRuntimeNotReady", "message": str(error)},
            "runtime": engine, "runtime_state": state,
            "maintenance": "MacSW 设置 → 维护",
            "launch_attempted": False, "outcome_unknown": False,
        }))
        return 1
    print(engine)
    return 0


def launch(contents, prefix, arguments):
    # Lock only the check + spawn boundary. The upgrader can stop a running
    # SOLIDWORKS after explicit confirmation, without deadlocking on its lease.
    if not managed(prefix):
        process = subprocess.Popen(arguments)
    else:
        with launch_lock(prefix):
            require_ready(contents, prefix)
            runtime = selected_runtime(prefix)
            executable = Path(arguments[0])
            wine = runtime_root(contents, runtime)
            if executable.name in ("wine", "wine64", "wineloader", "wineserver", "MacSW"):
                allowed = {loader_path(contents, runtime).resolve(), (wine / "bin/wineserver").resolve()}
                if runtime == "rosetta":
                    allowed.add((wine / "bin/wineloader").resolve())
                if executable.resolve() not in allowed:
                    raise RuntimeError("Wine 启动目标与容器选择的运行时不一致，请重试。")
                configured = os.environ.get("WINESERVER")
                if configured and Path(configured).resolve() != (wine / "bin/wineserver").resolve():
                    raise RuntimeError("Wine 服务进程路径与容器选择的运行时不一致，请重试。")
            if runtime == "fex":
                env = dict(os.environ, WINEPREFIX=str(prefix), WINESERVER=str(wine / "bin/wineserver"))
                env.pop("WINELOADER", None)
                process = subprocess.Popen(arguments, env=env)
            else:
                process = subprocess.Popen(arguments)
    return process.wait()


def baseline(contents, prefix):
    with launch_lock(prefix, exclusive=True) as root:
        pending = root / "pending.json"
        if pending.exists() or pending.is_symlink():
            raise RuntimeError("存在未完成的迁移，请先重试升级或重新安装。")
        if not (prefix / "drive_c").is_dir():
            raise RuntimeError("请先完成容器安装。")
        verify_seal(contents)
        values = identity(contents)
        receipt = root / "receipt.json"
        marker = prefix / ".macsw-wine-prefix-id"
        if receipt.exists() or receipt.is_symlink():
            old = read_metadata(receipt)
            if receipt_runtime(old) == "fex":
                raise RuntimeError("请从维护中切回 Rosetta 后再记录基线。")
        if receipt.exists() and marker.exists():
            if old["identity"] != values or (old.get("active_app") and old["active_app"] != str(contents.parent.resolve())):
                raise RuntimeError("不能用记录基线绕过 Wine 版本升级。")
        verify_app(contents, values)
        if marker.is_symlink():
            raise RuntimeError("容器身份标记不能是符号链接。")
        prefix_id = marker.read_text().strip() if marker.exists() else str(uuid.uuid4())
        marker.write_text(prefix_id, encoding="utf-8")
        write_json(receipt, {"format": 2, "prefix_id": prefix_id,
                             "identity": values, "active_app": str(contents.parent.resolve())})
        print("已记录当前可用 Wine/Mono。", flush=True)


def begin_fex_install(contents, prefix):
    check_switch_host()
    # Foundation can pass /tmp for /private/tmp. Keep the bottle itself untrusted.
    prefix = prefix.parent.resolve() / prefix.name
    with launch_lock(prefix, exclusive=True) as root:
        current = status(contents, prefix)
        if current == "ready" and selected_runtime(prefix) == "fex":
            receipt = root / "receipt.json"
            record = read_metadata(receipt)
            saved_wow64(record)
            inspect_bottle(prefix)
            require_idle(prefix)
            verify_switch_app(contents, identity(contents, "fex"), "fex")
            write_json(receipt, dict(record, installation_pending=True))
            return
        if current in ("installing-fex", "resume-fex"):
            receipt = root / "receipt.json"
            record = read_metadata(receipt)
            saved_wow64(record)
            require_idle(prefix)
            values = identity(contents, "fex")
            verify_switch_app(contents, values, "fex")
            if current == "resume-fex":
                # Rebind only on an explicit retry. prepare/finish still require
                # an exact match, and launch stays blocked until finish succeeds.
                write_json(receipt, dict(record, identity=values, active_app=str(contents.parent.resolve())))
            return
        receipt = root / "receipt.json"
        if (prefix.exists() or prefix.is_symlink() or receipt.exists() or receipt.is_symlink()
                or (root / "pending.json").exists() or (root / "pending.json").is_symlink()):
            raise RuntimeError("FEX 首装需要空白容器，请先清理未完成的安装。")
        values = identity(contents, "fex")
        verify_switch_app(contents, values, "fex")
        prefix.mkdir(mode=0o700)
        prefix_id = str(uuid.uuid4())
        try:
            (prefix / PREFIX_MARKER).write_text(prefix_id, encoding="utf-8")
            write_json(receipt, {"format": 3, "runtime": "fex", "prefix_id": prefix_id,
                                 "active_app": str(contents.parent.resolve()), "identity": values,
                                 "installation_pending": True,
                                 "rosetta_wow64": dict.fromkeys(FEX_WOW64)})
        except Exception:
            if not receipt.exists():
                (prefix / PREFIX_MARKER).unlink(missing_ok=True)
                prefix.rmdir()
            raise


def prepare_fex_install(contents, prefix):
    with launch_lock(prefix, exclusive=True) as root:
        if status(contents, prefix) != "installing-fex":
            raise RuntimeError("没有可继续的 FEX 首装。")
        values = identity(contents, "fex")
        verify_switch_app(contents, values, "fex")
        runtime = runtime_root(contents, "fex")
        log = root / "fex-install.log"
        stop(contents, prefix, log, runtime="fex")
        if pe_machine(prefix / "drive_c/windows/system32/ntdll.dll") != 0xaa64:
            raise RuntimeError("FEX 初始化未生成 ARM64 容器。")
        for key, target in fex_builtin_targets(prefix):
            stage_file(runtime / FEX_PE_MODULES[key], target)
        system32 = prefix / "drive_c/windows/system32"
        for key in FEX_WOW64.values():
            module = runtime / FEX_MODULES[key]
            stage_file(module, system32 / module.name)
        wow64_registry(prefix / "system.reg", fex_registry_entries())
        mono = prefix / "drive_c/windows/mono/mono-2.0"
        if not (mono / "bin/libmono-2.0-arm64.dll").is_file():
            # A fresh prefix need not have downloaded the add-on. Install
            # the exact MSI already verified as part of the signed payload.
            run(contents, prefix, [r"C:\windows\system32\msiexec.exe", "/i",
                                   runtime / FEX_MODULES["FEXMonoMSISHA256"].format(**values),
                                   "/qn", "/norestart"], log, runtime="fex", timeout=300)
            stop(contents, prefix, log, runtime="fex")
        sync_fex_mono(contents, prefix, values)


def sync_fex_mono(contents, prefix, values, *, verify_only=False):
    # mscoree prefers the MSI copy over RuntimePath, including after repair.
    mono = prefix / "drive_c/windows/mono/mono-2.0"
    runtime = runtime_root(contents, "fex")
    for key, relative in FEX_MONO_LOCAL.items():
        target = mono / relative
        if not target.is_file() or not target.resolve().is_relative_to(prefix.resolve()):
            raise RuntimeError(f"FEX Mono 安装目标缺失或指向容器外: {relative}")
        if file_digest(target) == values[key]:
            continue
        source = runtime / FEX_MODULES[key].format(**values)
        if verify_only or file_digest(source) != values[key]:
            raise RuntimeError(f"FEX Mono 校验失败: {relative}")
        stage_file(source, target)
        if file_digest(target) != values[key]:
            raise RuntimeError(f"FEX Mono 写入校验失败: {relative}")


def finish_fex_install(contents, prefix):
    with launch_lock(prefix, exclusive=True) as root:
        receipt = root / "receipt.json"
        if status(contents, prefix) != "installing-fex":
            raise RuntimeError("没有可记录的 FEX 首装。")
        values = identity(contents, "fex")
        verify_switch_app(contents, values, "fex")
        verify_fex_builtins(prefix, values)
        executable = prefix / "drive_c/Program Files"
        if not any(executable.glob("**/SLDWORKS.exe")):
            raise RuntimeError("未找到已安装的 SOLIDWORKS。")
        sync_fex_mono(contents, prefix, values, verify_only=True)
        record = read_metadata(receipt)
        del record["installation_pending"]
        write_json(receipt, record)


def managed_com_file(contents, values, key):
    path = contents / "Resources/ManagedCOM" / MANAGED_COM_FILES[key]
    if not is_fex_only(contents) and not path.exists():
        path = runtime_root(contents, "rosetta") / MODULES[key].format(**values)
    if file_digest(path) != values[key]:
        raise RuntimeError(f"托管 COM 模块校验失败：{key}")
    return path


def environment(contents, prefix, runtime="rosetta"):
    result = dict(os.environ)
    for key in ("WINEDLLPATH", "CX_ROOT", "CX_BOTTLE", "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH",
                "WINEDLLOVERRIDES", "MONO_ENV_OPTIONS"):
        result.pop(key, None)
    wine = runtime_root(contents, runtime)
    result.update(WINEPREFIX=str(prefix), WINELOADER=str(loader_path(contents, runtime)),
                  WINESERVER=str(wine / "bin/wineserver"), WINEDEBUG="-all", WINE_MONO_AOT="none",
                  WINEDLLOVERRIDES="winemenubuilder.exe=d",
                  LANG="zh_CN.UTF-8", LC_ALL="zh_CN.UTF-8")
    if runtime == "fex":
        result.pop("WINELOADER", None)
        result["WINEDLLOVERRIDES"] += ";concrt140=n,b"
    result["MACSW_NATIVE_FILE_MANAGER"] = "1"
    panel = contents / "Helpers/MacSWFilePanel.app/Contents/MacOS/MacSWFilePanel"
    result.pop("MACSW_NATIVE_FILE_PANEL", None)
    if panel.is_file() and os.access(panel, os.X_OK):
        result["MACSW_NATIVE_FILE_PANEL"] = str(panel)
    return result


def run(contents, prefix, arguments, log, *, server=False, runtime="rosetta", workspace=None,
        trace=False, timeout=120):
    env = environment(contents, prefix, runtime)
    binary = env["WINESERVER"] if server else str(loader_path(contents, runtime))
    command = [binary, *arguments]
    if trace:
        env["WINEDEBUG"] = "+loaddll"
    if workspace is not None:
        # Keep Wine and any services registered in this prefix from changing
        # files via C:/Z: symlinks or host integration during the trial boot.
        temporary = workspace / "tmp"
        server_directory = wine_server_path(prefix)
        env.update(TMPDIR=str(temporary))
        env.pop("WINEARCH", None)
        for key in ("MACSW_NATIVE_FILE_MANAGER", "MACSW_NATIVE_FILE_PANEL", "WINE_D3D_CONFIG"):
            env.pop(key, None)
        policy = ('(version 1) (allow default) (deny file-write*) '
                  '(allow file-write* (subpath (param "MACSW_TRIAL")) '
                  '(subpath (param "MACSW_TRIAL_SERVER")) (literal "/dev/null"))')
        command = ["/usr/bin/sandbox-exec", "-D", f"MACSW_TRIAL={workspace}",
                   "-D", f"MACSW_TRIAL_SERVER={server_directory}", "-p", policy, *command]
    with log.open("ab") as output:
        subprocess.run(command, env=env, stdout=output, stderr=output,
                       timeout=timeout, check=True)


def stop(contents, prefix, log, *, runtime="rosetta", workspace=None):
    verify_seal(contents)
    options = {} if runtime == "rosetta" and workspace is None else {"runtime": runtime, "workspace": workspace}
    # -k may report no server (1); still require a successful bounded -w.
    try:
        run(contents, prefix, ["-k"], log, server=True, **options)
    except subprocess.CalledProcessError as error:
        if error.returncode != 1:
            raise
    run(contents, prefix, ["-w"], log, server=True, **options)


def deploy_file_manager(contents, prefix):
    # wineboot -u can retain builtin files with the same Wine version. Publish
    # these explicitly while this prefix's server is stopped, never in place.
    for arch, directory in (("x86_64-windows", "system32"), ("i386-windows", "syswow64")):
        values = identity(contents)
        modules = []
        if all(values.get(key) for key in FILE_MANAGER_IDENTITY_KEYS):
            modules.extend(("shell32.dll", "explorer.exe"))
        if all(values.get(key) for key in FILE_PANEL_IDENTITY_KEYS):
            modules.append("comdlg32.dll")
        if all(values.get(key) for key in D3D_IDENTITY_KEYS):
            modules.append("wined3d.dll")
        for module in modules:
            source = contents / "Frameworks/wine/lib/wine" / arch / module
            targets = [prefix / "drive_c/windows" / directory / module]
            if arch == "x86_64-windows" and module == "explorer.exe":
                targets.append(prefix / "drive_c/windows/explorer.exe")
            for target in targets:
                if not target.parent.resolve().is_relative_to(prefix.resolve()):
                    raise RuntimeError("文件面板/Finder 桥接目标目录指向容器外部。")
                target.parent.mkdir(parents=True, exist_ok=True)
                stage_file(source, target)


def stage_file(source, target):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        staging = Path(stream.name)
    try:
        shutil.copy2(source, staging)
        with staging.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(staging, target)
    finally:
        staging.unlink(missing_ok=True)


def windows_python_probe(script, *, isolated=False):
    # Embedded Python can ignore PYTHONDONTWRITEBYTECODE. Keep probes
    # from adding caches to the deployment checked after each switch.
    flags = ["-I"] if isolated else []
    return [r"C:\MacSW\Python311\python.exe", *flags, "-B", "-c", script]


def fex_builtin_targets(prefix):
    windows = prefix / "drive_c/windows"
    for key, relative in FEX_PE_MODULES.items():
        directory = "system32" if "ARM64" in key else "syswow64"
        targets = [windows / directory / Path(relative).name]
        if key == "FEXExplorerARM64SHA256":
            targets.append(windows / "explorer.exe")
        for target in targets:
            if not target.parent.resolve().is_relative_to(prefix.resolve()):
                raise RuntimeError("FEX 模块目标目录指向容器外部。")
            yield key, target


def verify_fex_builtins(prefix, values):
    # Startup may refresh builtins after staging. Recheck the idle trial
    # before committing the prefix swap, including the Windows explorer copy.
    for key, target in fex_builtin_targets(prefix):
        if target.is_symlink() or not target.is_file() or file_digest(target) != values[key]:
            raise RuntimeError(f"FEX 试运行后模块与发布包不一致：{target.name}，未切换容器。")


def boot(contents, prefix, log, *, runtime="rosetta", workspace=None):
    verify_seal(contents)
    values = identity(contents, runtime)
    verify_app(contents, values)
    runtime_dir = runtime_root(contents, runtime)
    options = {} if runtime == "rosetta" and workspace is None else {"runtime": runtime, "workspace": workspace}
    wineboot = r"C:\windows\system32\wineboot.exe"
    if workspace is not None:
        arch = "aarch64-windows" if runtime == "fex" else "x86_64-windows"
        wineboot = str(runtime_dir / "lib/wine" / arch / "wineboot.exe")
    run(contents, prefix, [wineboot, "-u"], log, **options)
    if runtime == "rosetta" and (all(values.get(key) for key in FILE_MANAGER_IDENTITY_KEYS)
                                  or all(values.get(key) for key in FILE_PANEL_IDENTITY_KEYS)
                                  or all(values.get(key) for key in D3D_IDENTITY_KEYS)):
        stop(contents, prefix, log, **options)
        deploy_file_manager(contents, prefix)
    if runtime == "fex":
        stop(contents, prefix, log, **options)
        # Same-version upgrades may retain old builtins in system32.
        verify_modules(runtime_dir, values, FEX_PE_MODULES)
        for key, target in fex_builtin_targets(prefix):
            stage_file(runtime_dir / FEX_PE_MODULES[key], target)
    mono_version = values["FEXMonoVersion" if runtime == "fex" else "MonoVersion"]
    mono = runtime_dir / f"share/wine/mono/wine-mono-{mono_version}"
    run(contents, prefix, [r"C:\windows\system32\reg.exe", "add", r"HKCU\Software\Wine\Mono",
                          "/v", "RuntimePath", "/t", "REG_SZ", "/d",
                          "Z:" + str(mono).replace("/", "\\"), "/f"], log, **options)
    for key, framework in (("MonoRegAsmX86SHA256", "Framework"), ("MonoRegAsmX64SHA256", "Framework64")):
        target = prefix / f"drive_c/windows/Microsoft.NET/{framework}/v4.0.30319/regasm.exe"
        if not target.parent.resolve().is_relative_to(prefix.resolve()):
            raise RuntimeError("RegAsm 目标目录指向容器外部。")
        target.parent.mkdir(parents=True, exist_ok=True)
        stage_file(managed_com_file(contents, values, key), target)
    if runtime == "fex":
        if (prefix / "drive_c/windows/mono/mono-2.0").exists():
            sync_fex_mono(contents, prefix, values)
    # Check protocol dependencies after wineboot, before allowing a launch.
    run(contents, prefix, [r"C:\windows\system32\reg.exe", "query", r"HKCR\SldWorks.Application\CLSID"],
        log, **options)
    imports = windows_python_probe("import pythoncom, win32com.client, swcli; print('backend imports OK')")
    run(contents, prefix, imports, log, **options)
    run(contents, prefix, [r"C:\windows\system32\reg.exe", "query",
                          r"HKLM\Software\Microsoft\Windows NT\CurrentVersion\FontLink\SystemLink",
                          "/v", "Tahoma"], log, **options)


def needs_aero_upgrade(prefix, previous, target):
    # Check the stopped prefix once, when crossing the themed status bar fix.
    # Older MacSW installs disabled the stock Aero theme during setup.
    key = "WineStatusPanePatchSHA256"
    if key in previous or not target.get(key):
        return False
    settings = {}
    section = False
    with (prefix / "user.reg").open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if line.startswith("["):
                section = line.split("]", 1)[0].casefold() == (
                    r"[software\\microsoft\\windows\\currentversion\\thememanager")
            elif section:
                name, _, value = line.strip().partition("=")
                settings[name.casefold()] = value.casefold()
    return (settings.get('"themeactive"') == '"0"' and
            settings.get('"dllname"') == r'"c:\\windows\\resources\\themes\\aero\\aero.msstyles"' and
            settings.get('"colorname"') == '"blue"')


def enable_aero(contents, prefix, log):
    run(contents, prefix, [r"C:\windows\system32\reg.exe", "add",
                           r"HKCU\Software\Microsoft\Windows\CurrentVersion\ThemeManager",
                           "/v", "ThemeActive", "/t", "REG_SZ", "/d", "1", "/f"], log)


def check_switch_host():
    # sysctl also accepts an x86_64 Python running under Rosetta on Apple Silicon.
    if (sys.platform != "darwin" or int(platform.mac_ver()[0].split(".")[0]) < 27
            or subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"],
                              capture_output=True, text=True, timeout=5).stdout.strip() != "1"):
        raise RuntimeError("切换 Wine 运行时需要 Apple 芯片和 macOS 27 或更新版本。")


def safe_directory(path, *, private=False):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022
            or (private and info.st_mode & 0o077)):
        raise RuntimeError(f"运行时切换目录不安全：{path}")
    return info


def wine_server_path(prefix):
    info = prefix.stat()
    base = Path("/private/tmp") / f".wine-{os.getuid()}"
    return base / f"server-{info.st_dev:x}-{info.st_ino:x}"


def require_server_idle(prefix):
    directory = wine_server_path(prefix)
    for path in (directory.parent, directory):
        try:
            safe_directory(path, private=True)
        except FileNotFoundError:
            return
    try:
        fd = os.open(directory / "lock", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return
    with os.fdopen(fd, "rb") as lock:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise RuntimeError(f"无法验证 Wine 会话锁：{directory}")
        # wineserver uses a POSIX exclusive byte-range lock, separate from
        # the MacSW flock. A shared probe closes immediately without modifying it.
        try:
            fcntl.lockf(lock, fcntl.LOCK_SH | fcntl.LOCK_NB, 1)
        except OSError as error:
            if error.errno not in (errno.EAGAIN, errno.EACCES):
                raise
            raise RuntimeError("此容器仍有 Wine 会话，请退出 SOLIDWORKS 并关闭容器。") from error


def process_prefix(pid):
    """Read only WINEPREFIX from Darwin KERN_PROCARGS2."""
    libc = ctypes.CDLL(None, use_errno=True)
    selectors = (ctypes.c_int * 3)(1, 49, pid)
    size = ctypes.c_size_t()
    if libc.sysctl(selectors, 3, None, ctypes.byref(size), None, 0):
        return None
    if not 4 <= size.value <= 4 * 1024 * 1024:
        return None
    buffer = ctypes.create_string_buffer(size.value)
    if libc.sysctl(selectors, 3, buffer, ctypes.byref(size), None, 0):
        return None
    argc = struct.unpack_from("i", buffer.raw)[0]
    separator = buffer.raw.find(b"\0", 4)
    if not 0 < argc <= 4096 or separator < 0:
        return None
    args = buffer.raw[separator + 1:size.value].lstrip(b"\0").split(b"\0")
    for entry in (entry for entry in args[argc:] if entry):
        if entry.startswith(b"WINEPREFIX=/"):
            return Path(os.fsdecode(entry[len(b"WINEPREFIX="):]))
    return None


def require_idle(prefix):
    require_server_idle(prefix)
    listing = subprocess.run(["/bin/ps", "-x", "-U", str(os.getuid()), "-ww", "-o", "pid=,command="],
                             capture_output=True, check=True, text=True, timeout=10,
                             errors="replace").stdout
    for line in listing.splitlines():
        fields = line.split(maxsplit=1)
        if len(fields) != 2 or not fields[0].isdigit():
            continue
        pid, command = int(fields[0]), fields[1]
        if not re.search(r"(?i)^(?:[a-z]:[\\/]|[^\s/\\]+\.exe(?:\s|$))|"
                         r"/(?:wine|wine64|wineloader|wineserver|wine-preloader|MacSW)(?: |$)", command):
            continue
        owned_prefix = process_prefix(pid)
        if owned_prefix is not None and owned_prefix.resolve() == prefix:
            raise RuntimeError(f"此容器仍有 Wine 进程（PID {pid}），请先关闭。")
        if owned_prefix is None and str(prefix) in command:
            raise RuntimeError(f"无法确认容器进程（PID {pid}）已退出。")


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def darwin_clone(source, destination):
    libc = ctypes.CDLL(None, use_errno=True)
    # CLONE_ACL | CLONE_NOFOLLOW_ANY. Do not fall back to a byte-for-byte
    # copy when the volume cannot perform copy-on-write.
    if libc.clonefile(os.fsencode(source), os.fsencode(destination), 0x0004 | 0x0008):
        code = ctypes.get_errno()
        raise RuntimeError(f"无法创建 APFS 写时复制副本：{os.strerror(code)}。容器未切换。")

    # The directory clone duplicates each hard link separately. Preserve
    # links between files within this bottle, keeping all inodes in the copy.
    linked = {}
    volume = source.stat().st_dev

    def unreadable(error):
        raise error

    for directory, directories, files in os.walk(source, followlinks=False, onerror=unreadable):
        for name in directories:
            if (Path(directory) / name).lstat().st_dev != volume:
                raise RuntimeError("容器包含其他挂载卷，无法安全切换运行时。")
        for name in files:
            original = Path(directory) / name
            info = original.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink < 2:
                continue
            copy = destination / original.relative_to(source)
            first = linked.setdefault((info.st_dev, info.st_ino), copy)
            if first == copy or first.samefile(copy):
                continue
            staging = copy.with_name(".macsw-link-" + uuid.uuid4().hex)
            os.link(first, staging, follow_symlinks=False)
            try:
                os.replace(staging, copy)
            finally:
                staging.unlink(missing_ok=True)


def exchange_prefix(prefix, candidate):
    libc = ctypes.CDLL(None, use_errno=True)
    # RENAME_SWAP | RENAME_NOFOLLOW_ANY. Both directory names always exist.
    if libc.renamex_np(os.fsencode(prefix), os.fsencode(candidate), 0x00000002 | 0x00000010):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(prefix))
    sync_directory(prefix.parent)
    sync_directory(candidate.parent)


def inspect_bottle(prefix):
    for name in ("drive_c", "drive_c/windows", "drive_c/windows/system32", "dosdevices"):
        path = prefix / name
        if path.resolve() != path or not path.is_dir():
            raise RuntimeError(f"容器目录指向外部或不存在：{path}")
    for name in ("system.reg", "user.reg", "userdef.reg"):
        path = prefix / name
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"容器注册表不安全或不存在：{path}")
    drive_c = prefix / "dosdevices/c:"
    if not drive_c.is_symlink() or drive_c.resolve() != prefix / "drive_c":
        raise RuntimeError("C: 盘未指向本容器的 drive_c。")


def wow64_registry(path, overrides=None):
    """Read or replace the two exact default values, preserving all other data."""
    data = path.read_bytes()
    previous = {}
    for arch in FEX_WOW64:
        key = rb"Software\\Microsoft\\Wow64\\" + arch.encode("ascii")
        headers = list(re.finditer(rb"(?mi)^\[" + re.escape(key) + rb"\][^\n]*\n", data))
        if len(headers) > 1:
            raise RuntimeError("容器包含重复的 Wow64 注册表项。")
        value = None
        if headers:
            start = headers[0].end()
            next_header = re.search(rb"(?m)^\[", data[start:])
            end = start + next_header.start() if next_header else len(data)
            default = list(re.finditer(rb"(?m)^@=[^\n]*\n?", data[start:end]))
            if len(default) > 1:
                raise RuntimeError("容器包含重复的 Wow64 默认值。")
            if default:
                match = default[0]
                value = match.group().rstrip(b"\n").decode("ascii")
                start, end = start + match.start(), start + match.end()
            else:
                end = start
            if overrides is not None:
                replacement = overrides[arch]
                data = data[:start] + (replacement.encode("ascii") + b"\n" if replacement else b"") + data[end:]
        elif overrides is not None and overrides[arch]:
            data += b"\n[" + key + b"]\n" + overrides[arch].encode("ascii") + b"\n\n"
        previous[arch] = value
    if overrides is not None:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            staged = Path(stream.name)
        try:
            shutil.copystat(path, staged, follow_symlinks=False)
            staged.write_bytes(data)
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)
    return previous


def fex_registry_entries():
    return {architecture: '@="' + Path(FEX_MODULES[key]).name + '"'
            for architecture, key in FEX_WOW64.items()}


def saved_wow64(receipt):
    recorded = receipt.get("rosetta_wow64")
    if (not isinstance(recorded, dict) or recorded.keys() != FEX_WOW64.keys()
            or any(value is not None and (not isinstance(value, str)
                   or not re.fullmatch(r"@=[ -~]{0,512}", value)) for value in recorded.values())):
        raise RuntimeError("容器缺少可验证的 Rosetta Wow64 状态记录。")
    return recorded


def local_arm_mono(prefix):
    return prefix / "drive_c/windows/mono/mono-2.0/bin/libmono-2.0-arm64.dll"


def switch_local_mono(candidate, source, target):
    # mscoree prefers windows/mono to RuntimePath. A cold FEX install has a
    # complete ARM64 Mono tree there, unlike a bottle created under Rosetta.
    local = candidate / "drive_c/windows/mono/mono-2.0"
    parked = candidate / "drive_c/MacSW/FEXMono"
    leaving = receipt_runtime(source) == "fex"
    if receipt_runtime(source) == receipt_runtime(target):
        return
    values = (source if leaving else target)["identity"]
    expected = {values.get("FEXMonoDLLSHA256")}
    if not leaving:
        expected = ({source["parked_fex_mono"]} if "parked_fex_mono" in source
                    else expected | {LEGACY_MONO_ARM64})
    move_local_mono(local, parked, leaving=leaving, expected=expected)


def move_local_mono(local, parked, *, leaving, expected):
    src, dst = (local, parked) if leaving else (parked, local)
    if src.resolve() != src or dst.resolve() != dst or src.is_symlink() or dst.is_symlink():
        raise RuntimeError("Mono 目录指向外部，拒绝迁移。")
    if not src.exists():
        return
    engine = src / "bin/libmono-2.0-arm64.dll"
    if not engine.exists() and leaving and not engine.is_symlink():
        return
    if (dst.exists() or engine.resolve() != engine or not engine.is_file()
            or file_digest(engine) not in expected):
        raise RuntimeError("FEX Mono 目录冲突或架构模块校验失败，未切换容器。")
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dst)


def stage_runtime(contents, candidate, source, target):
    source_runtime = receipt_runtime(source)
    target_runtime = receipt_runtime(target)
    if "fex" not in (source_runtime, target_runtime):
        raise RuntimeError("无效的 FEX 迁移方向。")
    switch_local_mono(candidate, source, target)
    path = candidate / "drive_c/windows/system32"
    for arch, key in FEX_WOW64.items():
        module = runtime_root(contents, "fex") / FEX_MODULES[key]
        installed = path / module.name
        if installed.exists() or installed.is_symlink():
            # Do not overwrite or unlink an unrelated or locally customized DLL.
            if (source_runtime != "fex" or installed.is_symlink() or not installed.is_file()
                    or file_digest(installed) != source["identity"].get(key)):
                raise RuntimeError(f"发现未经此次迁移安装的 Wow64 模块：{installed.name}")
        if target_runtime == "fex":
            stage_file(module, installed)
        else:
            installed.unlink(missing_ok=True)
    registry = candidate / "system.reg"
    if source_runtime == "fex" and wow64_registry(registry) != fex_registry_entries():
        raise RuntimeError("FEX Wow64 注册项已经变化，拒绝覆盖。")
    wow64_registry(registry, fex_registry_entries() if target_runtime == "fex" else saved_wow64(source))


def pe_machine(path):
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) == 64 and header[:2] == b"MZ":
            stream.seek(struct.unpack_from("<I", header, 60)[0])
            pe = stream.read(6)
            if len(pe) == 6 and pe[:4] == b"PE\0\0":
                return struct.unpack_from("<H", pe, 4)[0]
    return None


# Require working x64 Winsock before committing a FEX migration. Use a
# fresh Wine session and no external server, configured port or credentials.
FEX_NETWORK_PROBE = """
import sys
if sys.maxsize <= 2**32:
    raise SystemExit(2)
print("python", flush=True)
import _socket
print("winsock", flush=True)
import socket
print("socket", flush=True)
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
    listener.settimeout(3)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    print("listening", flush=True)
    with socket.create_connection(listener.getsockname(), timeout=3) as client:
        with listener.accept()[0] as peer:
            peer.settimeout(3)
            client.sendall(b"x")
            if peer.recv(1) != b"x":
                raise SystemExit(3)
print("received", flush=True)
"""


def finish_fex_trial(contents, candidate, workspace, log):
    # No interactive clients are allowed in the trial. Let Wine finish its
    # services and flush the registry before starting another session.
    verify_seal(contents)
    try:
        run(contents, candidate, ["-w"], log, server=True, runtime="fex",
            workspace=workspace, timeout=30)
    except subprocess.SubprocessError as error:
        raise RuntimeError(f"FEX 试运行会话未正常退出（{type(error).__name__}），未切换容器。") from error
    require_idle(candidate)


def probe_fex_network(contents, candidate, workspace, log):
    finish_fex_trial(contents, candidate, workspace, log)
    # Match App startup: a native Wine registry query initializes the fresh
    # session before its first emulated client. Share the original deadline.
    deadline = time.monotonic() + 30
    try:
        run(contents, candidate, [r"C:\windows\system32\reg.exe", "query",
                                  r"HKCR\SldWorks.Application\CLSID"], log,
            runtime="fex", workspace=workspace, timeout=30)
    except subprocess.SubprocessError as error:
        raise RuntimeError(f"FEX 原生会话启动失败（{type(error).__name__}），未切换容器。") from error
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeError("FEX 原生会话启动超时，未切换容器。")
    output = workspace / "network-probe.log"
    output.unlink(missing_ok=True)
    markers = (b"python", b"winsock", b"socket", b"listening", b"received")
    try:
        run(contents, candidate, windows_python_probe(FEX_NETWORK_PROBE, isolated=True),
            output, runtime="fex", workspace=workspace, timeout=remaining)
    except subprocess.SubprocessError as error:
        reason = type(error).__name__
    else:
        reason = None
    lines = output.read_bytes().splitlines() if output.is_file() else []
    stages = [line for line in lines if line in markers]
    last = stages[-1].decode() if stages else "start"
    if reason or tuple(stages) != markers:
        reason = reason or "missing marker"
        raise RuntimeError(f"FEX x64 本机网络自检失败（{reason}，最后阶段 {last}），未切换容器。")
    print("FEX x64 TCP loopback passed", flush=True)


# SOLIDWORKS 2025 SP5.0 PreReqs/VCRedist17, not the stripped Burn cache.
VC_REDIST_SHA256 = "3642e3f95d50cc193e4b5a0b0ffbf7fe2c08801517758b4c8aeb7105a091208a"
VC_X64 = ("concrt140", "msvcp140", "msvcp140_1", "msvcp140_2", "msvcp140_atomic_wait",
          "msvcp140_codecvt_ids", "vcruntime140", "vcruntime140_1", "vcomp140", "mfc140u")


def ensure_rosetta_vc(contents, candidate, workspace, log):
    system = candidate / "drive_c/windows/system32"
    if system.resolve() != system:
        raise RuntimeError("VC++ 系统目录不安全。")

    def incompatible():
        result = []
        for name in VC_X64:
            path = system / (name + ".dll")
            if path.is_symlink():
                raise RuntimeError(f"VC++ 模块路径不安全：{path.name}")
            if not path.is_file() or pe_machine(path) != 0x8664:
                result.append(path.name)
        return result

    missing = incompatible()
    if not missing:
        return
    installer = candidate / "drive_c/MacSW/VC_redist.x64.exe"
    if installer.resolve() != installer or not installer.is_file():
        raise RuntimeError(f"需要 x64 VC++ 运行库（{missing[0]}）。请先用 FEX 版本和原安装介质修复安装。")
    with installer.open("rb") as stream:
        bundle = stream.read(32 * 1024 * 1024)
    if hashlib.sha256(bundle).hexdigest() != VC_REDIST_SHA256:
        raise RuntimeError(f"无法修复 {missing[0]}：VC++ 安装包与受支持的 2025 SP5.0 介质不匹配。")
    # Burn cannot uninstall its ARM64 MSI under x64 Wine (0x80070661).
    # This exact bundle contains the x64 CRT and MFC cabinets as a12/a13.
    print("正在迁移副本中补齐 x64 VC++ 运行库…", flush=True)
    folder = workspace / "vc-x64"
    folder.mkdir(mode=0o700)
    cabinet = folder / "payload.cab"
    # The second MSCF cabinet follows Burn's UI resources. cbCabinet is a
    # little-endian DWORD at offset 8. Read only from the verified bytes.
    offset = bundle.index(b"MSCF\0\0\0\0", bundle.index(b"MSCF\0\0\0\0") + 8)
    length = struct.unpack_from("<I", bundle, offset + 8)[0]
    cabinet.write_bytes(bundle[offset:offset + length])
    tool = contents / "MacOS/7zz"
    for archive, names in ((cabinet, ["a12", "a13"]),
                           (folder / "a12", ["*.dll_amd64"]),
                           (folder / "a13", ["*.dll_amd64"])):
        with log.open("ab") as out:
            subprocess.run([tool, "e", "-tCab", "-y", archive, *names], cwd=folder,
                           stdout=out, stderr=out, check=True, timeout=45)
    for name in missing:
        source = folder / (name + "_amd64")
        if pe_machine(source) != 0x8664:
            raise RuntimeError(f"VC++ 文件不是 x64 模块：{name}")
        stage_file(source, system / name)
    missing = incompatible()
    if missing:
        raise RuntimeError("x64 VC++ 运行库校验失败：" + ", ".join(missing))


def probe_switch(contents, candidate, target, workspace, log):
    # The fallback must still work if the user installed a MacSW release
    # containing only Rosetta. Its bundled Windows Python is also a real x64 PE.
    runtime = receipt_runtime(target)
    if runtime == "fex":
        path = runtime_root(contents, runtime) / "probe-x64.exe"
        arguments = [str(path)]
    else:
        ensure_rosetta_vc(contents, candidate, workspace, log)
        path = candidate / "drive_c/MacSW/Python311/python.exe"
        if not path.resolve().is_relative_to(candidate):
            raise RuntimeError("Windows x64 探针路径指向容器外部。")
        query = ("import ctypes; info = ctypes.create_string_buffer(64); "
                 "ctypes.windll.kernel32.GetSystemInfo(info); "
                 "print('Reported architecture:', ctypes.c_ushort.from_buffer(info).value); "
                 "print('MacSW Windows x64 probe passed')")
        arguments = windows_python_probe(query, isolated=True)
    if pe_machine(path) != 0x8664:
        raise RuntimeError("运行时探针的 PE 架构不是 x64。")
    probe_log = workspace / "probe.log"
    try:
        run(contents, candidate, arguments, probe_log, runtime=runtime, workspace=workspace, trace=True)
    finally:
        if probe_log.is_file():
            with log.open("ab") as output, probe_log.open("rb") as source:
                shutil.copyfileobj(source, output)
    output = probe_log.read_bytes().lower()
    if (not re.search(rb"(?m)^reported architecture: 9\r?$", output)
            or not re.search(rb"(?m)^macsw windows x64 probe passed\r?$", output)
            or (runtime == "fex" and not re.search(rb"(?m)^.*loaded .*libarm64ecfex\.dll", output))
            or (runtime == "rosetta" and b"libarm64ecfex.dll" in output)):
        raise RuntimeError("Windows x64 探针未证实目标运行时。")
    if runtime == "fex":
        probe_fex_network(contents, candidate, workspace, log)


def remove_workspace(path, volume):
    # Never recurse into a mounted volume. The recursive deletion itself must
    # use openat-based symlink protection.
    if not shutil.rmtree.avoids_symlink_attacks:
        raise RuntimeError("无法安全清理迁移副本。")
    for directory, subdirs, _ in os.walk(path, followlinks=False):
        for name in subdirs:
            info = (Path(directory) / name).lstat()
            if not stat.S_ISLNK(info.st_mode) and info.st_dev != volume:
                raise RuntimeError(f"迁移副本包含其他卷，保留现场：{path}")
    shutil.rmtree(path)
    sync_directory(path.parent)


def recover_switch_locked(prefix, root, journal):
    """Resolve a prepared, swapped, or partially cleaned transaction safely."""
    marker = journal["runtime_switch"]
    if (journal.get("format") != 3 or marker.get("prefix") != str(prefix)
            or not re.fullmatch(r"switch-[a-f0-9]{32}", marker.get("workspace", ""))):
        raise RuntimeError("运行时切换恢复记录无效；已保留现场。")
    source, target = marker["source"], marker["target"]
    if source["prefix_id"] != target["prefix_id"]:
        raise RuntimeError("切换记录的容器身份不一致；已保留现场。")
    receipt = read_metadata(root / "receipt.json")
    # A normal mode change has different receipts. An FEX-to-FEX relocation
    # also differs (App path and/or identity). Equal receipts are rejected.
    if source == target or receipt not in (source, target) or not prefix_matches(prefix, receipt):
        raise RuntimeError("当前容器与切换记录不一致；已保留现场。")
    committed = receipt == target
    state = safe_directory(prefix)
    workspace = root / marker["workspace"]
    candidate = workspace / "candidate"
    started = marker["source_inode"]
    prepared = marker["candidate_inode"]
    live, discard = (prepared, started) if committed else (started, prepared)
    if workspace.exists() or workspace.is_symlink():
        info = safe_directory(workspace, private=True)
        if info.st_ino != marker["workspace_inode"] or info.st_dev != state.st_dev:
            raise RuntimeError("临时副本目录身份不匹配；已保留现场。")
        if candidate.exists() or candidate.is_symlink():
            other = safe_directory(candidate)
            before_inode_written = not committed and prepared is None and prefix_matches(candidate, source)
            if (other.st_dev != state.st_dev or other.st_ino == state.st_ino
                    or (other.st_ino not in (started, prepared) and not before_inode_written)):
                raise RuntimeError("迁移副本身份不匹配；已保留现场。")
            if state.st_ino != live:
                if committed or state.st_ino != prepared or other.st_ino != started:
                    raise RuntimeError("无法确认容器所在目录；已保留现场。")
                require_idle(prefix)
                require_idle(candidate)
                exchange_prefix(prefix, candidate)
                other = safe_directory(candidate)
                state = safe_directory(prefix)
            if other.st_ino != discard and not before_inode_written:
                raise RuntimeError("待清理目录身份不匹配；已保留现场。")
            require_idle(candidate)
        if state.st_ino != live:
            raise RuntimeError("有效容器目录身份不匹配；已保留现场。")
        remove_workspace(workspace, state.st_dev)
    elif state.st_ino != live:
        raise RuntimeError("当前容器的目录身份不匹配；已保留现场。")
    (root / "pending.json").unlink()
    sync_directory(root)
    return committed


def switch_runtime_locked(contents, prefix, runtime, *, update=False):
    if runtime == "rosetta" and is_fex_only(contents):
        raise RuntimeError("此 MacSW 安装包仅包含 FEX。")
    if runtime == "fex":
        check_switch_host()
    prefix = prefix.parent.resolve() / prefix.name
    root = state_root(prefix)
    original = safe_directory(prefix)
    if safe_directory(root).st_dev != original.st_dev or prefix.parent.stat().st_dev != original.st_dev:
        raise RuntimeError("容器和临时目录必须在同一个 APFS 卷。")
    pending = root / "pending.json"
    if pending.exists() or pending.is_symlink():
        raise RuntimeError("容器有未完成的迁移，请在维护中恢复。")
    source = read_metadata(root / "receipt.json")
    previous_runtime = receipt_runtime(source)
    if source.get("installation_pending") is True:
        raise RuntimeError("请先完成或清理 FEX 首装。")
    if not prefix_matches(prefix, source):
        raise RuntimeError("请先为当前容器记录已知可用的 Wine 基线。")
    if previous_runtime == runtime and not update:
        print(f"当前容器已选择 {runtime}。", flush=True)
        return
    if previous_runtime == "rosetta" and status(contents, prefix) not in ("ready", "requires-fex-migration"):
        raise RuntimeError("请先使用本 App 完成 Rosetta Wine 升级。")
    inspect_bottle(prefix)
    values = identity(contents, runtime)
    verify_switch_app(contents, values, runtime)
    require_idle(prefix)
    target = {"format": 3 if runtime == "fex" else 2, "prefix_id": source["prefix_id"],
              "identity": values, "active_app": str(contents.parent.resolve())}
    if runtime == "fex":
        target["runtime"] = runtime
        target["rosetta_wow64"] = (saved_wow64(source) if previous_runtime == "fex"
                                 else wow64_registry(prefix / "system.reg"))
        saved_wow64(target)
    if previous_runtime == "fex" and runtime == "rosetta" and (
            prefix / "drive_c/windows/mono/mono-2.0/bin/libmono-2.0-arm64.dll").is_file():
        target["parked_fex_mono"] = source["identity"]["FEXMonoDLLSHA256"]
    if source == target:
        print(f"{runtime} 运行时已是当前版本。", flush=True)
        return

    workspace = root / ("switch-" + uuid.uuid4().hex)
    workspace.mkdir(mode=0o700)
    candidate = workspace / "candidate"
    details = {"prefix": str(prefix), "workspace": workspace.name, "workspace_inode": workspace.stat().st_ino,
               "source_inode": original.st_ino, "candidate_inode": None,
               "source": source, "target": target}
    journal = {"format": 3, "runtime_switch": details}
    log = root / ("migration-" + workspace.name + ".log")
    write_json(pending, journal)
    try:
        print(f"正在创建写时复制副本并检查 {runtime} 运行时…", flush=True)
        darwin_clone(prefix, candidate)
        details["candidate_inode"] = safe_directory(candidate).st_ino
        write_json(pending, journal)
        if not prefix_matches(candidate, source):
            raise RuntimeError("临时副本的容器身份不匹配。")
        c_drive = candidate / "dosdevices/c:"
        if c_drive.is_symlink() and os.readlink(c_drive) != "../drive_c":
            c_drive.unlink()
            c_drive.symlink_to("../drive_c")
        inspect_bottle(candidate)
        (workspace / "tmp").mkdir(mode=0o700)
        socket_root = wine_server_path(candidate).parent
        socket_root.mkdir(mode=0o700, exist_ok=True)
        safe_directory(socket_root, private=True)
        stage_runtime(contents, candidate, source, target)
        try:
            boot(contents, candidate, log, runtime=runtime, workspace=workspace)
            probe_switch(contents, candidate, target, workspace, log)
            if runtime == "fex":
                finish_fex_trial(contents, candidate, workspace, log)
                verify_fex_builtins(candidate, values)
        except Exception as error:
            try:
                stop(contents, candidate, log, runtime=runtime, workspace=workspace)
            except Exception as cleanup:
                raise RuntimeError(f"{error}；临时 Wine 会话清理失败：{cleanup}") from error
            raise
        if runtime != "fex":
            stop(contents, candidate, log, runtime=runtime, workspace=workspace)
            require_idle(candidate)
        if runtime == "fex" and wow64_registry(candidate / "system.reg") != fex_registry_entries():
            raise RuntimeError("探针结束后，FEX Wow64 注册项未按预期写入。")
        os.sync()
        require_idle(prefix)
        exchange_prefix(prefix, candidate)
        write_json(root / "receipt.json", target)
        recover_switch_locked(prefix, root, journal)
        print(f"已切换到 {runtime}，原容器路径保持可用。日志：{log}", flush=True)
    except Exception as error:
        try:
            committed = recover_switch_locked(prefix, root, read_metadata(pending))
        except Exception as recovery:
            raise RuntimeError(f"运行时切换需要恢复；日志：{log}。原因：{error}；恢复：{recovery}") from error
        if committed:
            print(f"已切换到 {runtime} 并完成清理。日志：{log}", flush=True)
            return
        raise RuntimeError(f"运行时切换失败，已恢复原容器。日志：{log}。原因：{error}") from error


def switch_runtime(contents, prefix, runtime):
    if not managed(prefix):
        raise RuntimeError("运行时切换仅适用于 MacSW 管理的容器。请先记录 Wine 基线。")
    with launch_lock(prefix, exclusive=True):
        switch_runtime_locked(contents, prefix, runtime)


def recover(contents, prefix):
    prefix = prefix.parent.resolve() / prefix.name
    with launch_lock(prefix, exclusive=True) as root:
        path = root / "pending.json"
        pending = read_metadata(path) if path.exists() or path.is_symlink() else {}
        if "runtime_switch" in pending:
            committed = recover_switch_locked(prefix, root, pending)
            print("已完成运行时切换清理。" if committed else "已恢复切换前的容器。", flush=True)
            return
    migrate(contents, prefix, retry=True)


def migrate(contents, prefix, *, retry=False):
    with launch_lock(prefix, exclusive=True) as root:
        current = status(contents, prefix)
        if current == "ready":
            print("Wine/Mono 未变化，无需迁移。")
            return
        if current != ("recovery" if retry else "upgrade"):
            raise RuntimeError("请先记录已知可用版本，或重试未完成的升级。")
        old = read_metadata(root / "receipt.json")
        if receipt_runtime(old) == "fex":
            if retry:
                raise RuntimeError("请先从维护中恢复未完成的 FEX 迁移。")
            switch_runtime_locked(contents, prefix, "fex", update=True)
            return
        marker = prefix / PREFIX_MARKER
        if (old.get("format") not in (1, 2) or marker.is_symlink()
                or marker.read_text().strip() != old.get("prefix_id")):
            raise RuntimeError("容器身份不匹配，拒绝升级。")
        verify_seal(contents)
        values = identity(contents)
        verify_app(contents, values)
        active_app = str(contents.parent.resolve())
        journal = {"format": 2, "mode": "in-place", "prefix_id": old["prefix_id"],
                   "identity": values, "active_app": active_app}
        if retry and read_json(root / "pending.json") != journal:
            raise RuntimeError("未完成升级的版本或容器不匹配；旧版备份记录请用旧版处理，或重新安装。")
        log = root / "migration.log"
        print("正在停止选定容器…", flush=True)
        # Wine 11.16 -k/-w operate only on this prefix's server lock; they do
        # not start a server, run wineboot, or load old container DLLs. Use the
        # current verified bundle, never an old archived executable.
        stop(contents, prefix, log)
        write_json(root / "pending.json", journal)
        try:
            print("正在更新 Wine、Mono 和 COM 注册工具并检查依赖…", flush=True)
            enable_theme = needs_aero_upgrade(prefix, old["identity"], values)
            # 0.3.2 could leave its FEX MSI in a Rosetta bottle. Park only
            # the known engine before wineboot. A retry after rename is a no-op.
            physical = prefix.resolve()  # macOS /var and /tmp can be aliases
            arm = local_arm_mono(physical)
            if arm.is_file():
                move_local_mono(arm.parent.parent, physical / "drive_c/MacSW/FEXMono",
                                leaving=True, expected={LEGACY_MONO_ARM64})
                print("已隔离旧版 FEX Mono，保留供回切使用。", flush=True)
            boot(contents, prefix, log)
            if enable_theme:
                enable_aero(contents, prefix, log)
            stop(contents, prefix, log)
            write_json(root / "last-upgrade.json", journal)
            write_json(root / "receipt.json", {"format": 2, "prefix_id": old["prefix_id"],
                                               "identity": values, "active_app": active_app,
                                               **{k: old[k] for k in ("parked_fex_mono",) if k in old}})
            (root / "pending.json").unlink()
            print("升级及依赖检查完成；请启动 SOLIDWORKS 验收。", flush=True)
        except Exception as error:
            raise RuntimeError(f"原地升级失败，未备份且未自动回退。请重试升级或重新安装；日志：{log}；原因：{error}") from error


def reset_after_removal(prefix):
    root = state_root(prefix)
    if not root.exists() and not root.is_symlink():
        return
    with launch_lock(prefix, exclusive=True) as root:
        pending = root / "pending.json"
        if pending.exists() or pending.is_symlink():
            raise RuntimeError("容器仍有待恢复的迁移记录，请先在维护中处理。")
        if prefix.exists() or prefix.is_symlink():
            raise RuntimeError("仅在容器已删除后才可清除 Wine 运行时记录。")
        receipt = root / "receipt.json"
        if receipt.is_symlink() or (receipt.exists() and not receipt.is_file()):
            raise RuntimeError("Wine 运行时记录路径不安全。")
        receipt.unlink(missing_ok=True)
        sync_directory(root)


def shutdown(contents, prefix):
    with launch_lock(prefix, exclusive=True) as root:
        if is_fex_only(contents) and not prefix.exists() and not prefix.is_symlink():
            return
        runtime = selected_runtime(prefix)
        values = identity(contents, runtime)
        verify_app(contents, values)
        # Only wineserver: shutting down must not boot the new runtime.
        if runtime == "fex":
            verify_switch_app(contents, values, runtime)
            stop(contents, prefix, root / "migration.log", runtime=runtime)
        else:
            stop(contents, prefix, root / "migration.log")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "daemon-preflight", "baseline", "upgrade", "recover", "rollback",
                                           "stop", "launch", "selected-runtime", "switch-fex", "switch-rosetta",
                                           "reset-after-removal", "begin-fex-install", "prepare-fex-install",
                                           "finish-fex-install"))
    parser.add_argument("--contents", type=Path, required=True)
    parser.add_argument("--prefix", type=Path, required=True)
    args, command = parser.parse_known_args()
    if command and args.command != "launch":
        parser.error("unexpected arguments: " + " ".join(command))
    contents, prefix = args.contents.absolute(), args.prefix.absolute()
    try:
        if args.command == "daemon-preflight":
            return daemon_preflight(contents, prefix)
        if args.command == "check":
            require_ready(contents, prefix)
        elif args.command == "baseline":
            baseline(contents, prefix)
        elif args.command == "begin-fex-install":
            begin_fex_install(contents, prefix)
        elif args.command == "prepare-fex-install":
            prepare_fex_install(contents, prefix)
        elif args.command == "finish-fex-install":
            finish_fex_install(contents, prefix)
        elif args.command == "upgrade":
            migrate(contents, prefix)
        elif args.command == "rollback":
            raise RuntimeError("已取消自动备份与回退；请重试升级或重新安装。旧备份未删除。")
        elif args.command == "stop":
            shutdown(contents, prefix)
        elif args.command == "recover":
            recover(contents, prefix)
        elif args.command == "selected-runtime":
            print(selected_runtime(prefix))
        elif args.command == "reset-after-removal":
            reset_after_removal(prefix)
        elif args.command in ("switch-fex", "switch-rosetta"):
            switch_runtime(contents, prefix, args.command.removeprefix("switch-"))
        else:
            return launch(contents, prefix, command[1:] if command[:1] == ["--"] else command)
    except Exception as error:
        print(str(error), file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
