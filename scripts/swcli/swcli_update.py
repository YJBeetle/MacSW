"""Verify and apply signed SWCLI releases to MacSW's managed runtime."""
import argparse
import base64
from contextlib import contextmanager, nullcontext
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import re
import runpy
import ssl
import stat
import sys
from urllib.error import HTTPError
from urllib.request import urlopen
from zipfile import ZipFile

if __name__ == "__main__":
    script_directory = Path(__file__).resolve().parent
    sys.path.append(str(script_directory))
    sys.path.append(str(script_directory.parent / "runtime/PythonNative/lib/python3.11/site-packages"))

import swcli_runtime

CATALOG = "https://raw.githubusercontent.com/YJBeetle/MacSW/swcli-updates/catalog.json"
WHEEL_URL = "https://github.com/YJBeetle/SWCLI/releases/download/v{version}/swcli-{version}-py3-none-any.whl"
WINDOWS_PACKAGE = "Lib/site-packages/swcli/"
RECEIPT = swcli_runtime.UPDATE_RECEIPT
MAX_CATALOG = 2 * 1024 * 1024
MAX_WHEEL = 8 * 1024 * 1024
STABLE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
DIGEST = re.compile(r"[0-9a-f]{64}")


def stable_version(version):
    if not isinstance(version, str) or not STABLE.fullmatch(version):
        raise ValueError("SWCLI 更新需要正式版本号。")
    return tuple(map(int, version.split(".")))


def resources(contents):
    return contents / "Resources/SWCLI"


def read_plist(path):
    with path.open("rb") as stream:
        return plistlib.load(stream)


def target(prefix):
    return prefix / "drive_c/MacSW/Python311"


def installed_root(prefix):
    path = target(prefix)
    if not path.resolve().is_relative_to(prefix.resolve()) or path.is_symlink() or path.parent.is_symlink():
        raise RuntimeError("SWCLI 托管目录不能是符号链接或位于容器外部。")
    return path


@contextmanager
def runtime_lock(prefix, *, exclusive=False):
    parent = installed_root(prefix).parent
    if not (prefix / "drive_c").is_dir():
        if exclusive:
            raise RuntimeError("请先初始化 MacSW 容器。")
        yield
        return
    parent.mkdir(exist_ok=True)
    descriptor = os.open(parent / ".swcli-update.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as lock:
        try:
            fcntl.flock(lock, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("SWCLI 正在执行命令或更新。请结束当前任务和 MCP 会话后重试。") from error
        yield


def bundled_version(contents):
    return read_plist(contents / "Resources/BuildManifest.plist")["SWCLIVersion"]


def package_path(name):
    parts = name.split("/")
    if any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part) or part.endswith(".") for part in parts):
        raise ValueError("SWCLI wheel 中存在不支持的包路径。")
    return name


def verify_catalog(contents, envelope):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        info = read_plist(contents / "Info.plist")
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(info["SUPublicEDKey"], validate=True))
        outer = json.loads(envelope)
        payload = base64.b64decode(outer["payload"], validate=True)
        key.verify(base64.b64decode(outer["signature"], validate=True), payload)
        catalog = json.loads(payload)
    except (KeyError, TypeError, ValueError, InvalidSignature) as error:
        raise RuntimeError("SWCLI 更新签名校验失败。") from error

    version = stable_version(catalog["version"])
    if (catalog["format"] != 1 or type(catalog["min_build"]) is not int
            or catalog["min_build"] < 1 or not DIGEST.fullmatch(catalog["wheel_sha256"])
            or not re.fullmatch(r"[0-9a-f]{40}", catalog["commit"])):
        raise ValueError("SWCLI 更新清单无效。")
    if (int(info["CFBundleVersion"]) < catalog["min_build"]
            or catalog["dependency_sha256"] != swcli_runtime.file_hash(resources(contents) / "wheels.tsv")
            or catalog["pywin32_sha256"] != read_plist(contents / "Resources/BuildManifest.plist")["SWCLIPyWin32WheelSHA256"]
            or version <= stable_version(bundled_version(contents))):
        return None

    files = catalog["files"]
    if (not isinstance(files, dict) or not {"__init__.py", "__main__.py"}.issubset(files)
            or len({name.casefold() for name in files}) != len(files)
            or any(not package_path(name) or not DIGEST.fullmatch(digest) for name, digest in files.items())):
        raise ValueError("SWCLI 更新文件清单无效。")
    return catalog


def active(contents, prefix):
    runtime = installed_root(prefix)
    receipt = runtime / RECEIPT
    if not receipt.exists():
        if not runtime.exists() and runtime.with_name(".Python311.previous").exists():
            raise RuntimeError("SWCLI 切换未完成，请在设置中恢复内置版本。")
        return None
    if receipt.is_symlink() or receipt.stat().st_size > MAX_CATALOG:
        raise RuntimeError("SWCLI 更新记录无效。请在设置中恢复内置版本。")
    catalog = verify_catalog(contents, receipt.read_bytes())
    if catalog is None:
        return None
    package = runtime / WINDOWS_PACKAGE
    if package.is_symlink() or not package.resolve().is_relative_to(runtime.resolve()):
        raise RuntimeError("SWCLI 更新包路径无效。请在设置中恢复内置版本。")
    if swcli_runtime.inventory(package, include_generated=True) != catalog["files"]:
        raise RuntimeError("SWCLI 更新包校验失败。请在设置中恢复内置版本。")
    return catalog


def unpack_wheel(data):
    files = {}
    used_names = set()
    total = 0
    with ZipFile(io.BytesIO(data)) as archive:
        for entry in archive.infolist():
            if not entry.filename.startswith("swcli/") or entry.is_dir():
                continue
            name = package_path(entry.filename.removeprefix("swcli/"))
            mode = stat.S_IFMT(entry.external_attr >> 16)
            total += entry.file_size
            if mode not in (0, stat.S_IFREG) or name.casefold() in used_names or total > 32 * 1024 * 1024:
                raise ValueError("SWCLI wheel 中存在重复、非普通或超限文件。")
            used_names.add(name.casefold())
            files[name] = archive.read(entry)
    if not {"__init__.py", "__main__.py"}.issubset(files):
        raise ValueError("SWCLI wheel 缺少入口。")
    return files


def file_hashes(files):
    return {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}


def download(url, limit):
    import certifi
    context = ssl.create_default_context(cafile=certifi.where())
    with urlopen(url, context=context, timeout=20) as response:
        payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("SWCLI 下载超过预期大小。")
    return payload


def check(contents):
    try:
        envelope = download(CATALOG, MAX_CATALOG)
    except HTTPError as error:
        if error.code == 404:
            return None, None
        raise
    return envelope, verify_catalog(contents, envelope)


def switch(contents, prefix, *, restore=False, expected=None):
    from wine_runtime import launch_lock, managed, require_ready

    update = None
    if not restore:
        envelope, catalog = check(contents)
        if catalog is None:
            raise RuntimeError("没有适用于此 MacSW 的新版 SWCLI。")
        if catalog["version"] != expected:
            raise RuntimeError("可用版本有变化，请重新检查更新。")
        wheel = download(WHEEL_URL.format(version=catalog["version"]), MAX_WHEEL)
        if hashlib.sha256(wheel).hexdigest() != catalog["wheel_sha256"]:
            raise RuntimeError("下载的 SWCLI wheel 校验失败。")
        files = unpack_wheel(wheel)
        if file_hashes(files) != catalog["files"]:
            raise RuntimeError("下载的 SWCLI 文件与签名清单不一致。")
        update = (catalog, envelope, files)

    with runtime_lock(prefix, exclusive=True):
        with launch_lock(prefix) if managed(prefix) else nullcontext():
            if managed(prefix):
                require_ready(contents, prefix)
            if not restore:
                previous = active(contents, prefix)
                if previous and stable_version(catalog["version"]) <= stable_version(previous["version"]):
                    return
            swcli_runtime.synchronize(contents, prefix, update=update, restore=restore)


def run_client(contents, prefix, arguments):
    # The Wine site-packages also contains Windows DLLs. Only load the signed
    # pure Python package, using the installed native dependencies.
    import importlib.util

    with runtime_lock(prefix):
        if active(contents, prefix):
            package = target(prefix) / WINDOWS_PACKAGE
            spec = importlib.util.spec_from_file_location("swcli", package / "__init__.py",
                                                         submodule_search_locations=[str(package)])
            module = importlib.util.module_from_spec(spec)
            sys.modules["swcli"] = module
            spec.loader.exec_module(module)
        if arguments[0] == "probe":
            # Fixed, sealed script supplied by the MacSW health probe.
            sys.argv = ["swcli-health", *arguments[2:]]
            exec(arguments[1], {"__name__": "__main__"})
        else:
            sys.argv = ["swcli", *arguments[1:]]
            runpy.run_module("swcli", run_name="__main__", alter_sys=True)


def status(contents, prefix):
    bundled = bundled_version(contents)
    try:
        selected = active(contents, prefix)
        return {"bundled": bundled, "installed": selected["version"] if selected else bundled,
                "restorable": (target(prefix) / RECEIPT).exists()}
    except (RuntimeError, ValueError, OSError, KeyError, TypeError) as error:
        return {"bundled": bundled, "installed": None, "restorable": True, "error": str(error)}


@contextmanager
def inspect_lock(path):
    """Observe existing leases without initializing a bottle or creating a lock."""
    if path.parent.is_symlink():
        raise RuntimeError("Unsafe lock directory")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        yield
        return
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise RuntimeError("Invalid lock")
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def container_diagnostics(contents, prefix):
    import wine_runtime

    result = {"prefix": str(prefix), "runtime": None, "state": "unknown",
              "client_version": None, "client_state": "unknown"}
    try:
        root = wine_runtime.state_root(prefix)
        with inspect_lock(root / "launch.lock"):
            state = wine_runtime.status(contents, prefix)
            result["state"] = state
            if state not in ("invalid", "interrupted-clean", "recovery", "fresh", "baseline", "unmanaged"):
                result["runtime"] = wine_runtime.selected_runtime(prefix)
            try:
                with inspect_lock(installed_root(prefix).parent / ".swcli-update.lock"):
                    client = status(contents, prefix)
                    result["client_version"] = client["installed"]
                    result["client_state"] = "invalid" if client.get("error") else "ready"
            except BlockingIOError:
                result["client_state"] = "busy"
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, plistlib.InvalidFileException):
                result["client_state"] = "invalid"
    except BlockingIOError:
        # Stop, restore and switch also use an exclusive lease. Only a journal
        # plus a live lease distinguishes migration from interrupted recovery.
        result["state"] = "upgrading" if (root / "pending.json").is_file() else "maintenance"
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, plistlib.InvalidFileException):
        result["state"] = "invalid"
    return result


def daemon_diagnostics():
    # Use the sealed native client, including SWCLI's configured TLS transport.
    # No lifecycle fallback. Never print raw peer errors, host data or paths.
    result = {"endpoint": None, "state": "unknown", "server_version": None,
              "host_revision": None, "worker_alive": None, "host_connected": None,
              "recovery_required": None, "operation_count": None}
    try:
        from swcli.daemon.client import DEFAULT_ENDPOINT, call_daemon, parse_endpoint

        endpoint = os.environ.get("SWCLI_ENDPOINT") or DEFAULT_ENDPOINT
        host, port = parse_endpoint(endpoint)
        if not re.fullmatch(r"[a-zA-Z0-9_.:%-]+", host):
            raise ValueError("Invalid endpoint")
        result["endpoint"] = f"{host}:{port}"
        response = call_daemon("daemon.capabilities", {}, endpoint=endpoint,
                               connect_timeout_seconds=2, timeout_seconds=3)
        if response.get("success") is False:
            if response.get("error", {}).get("code") == "Starting":
                result["state"] = "starting"
            return result
        data = response["result"]
        if response.get("success") is not True or not isinstance(data, dict):
            return result
        for key in ("worker_alive", "host_connected", "recovery_required"):
            if isinstance(data.get(key), bool):
                result[key] = data[key]
        if all(result[key] is not None for key in ("worker_alive", "host_connected", "recovery_required")):
            ready = (result["worker_alive"] and result["host_connected"]
                     and not result["recovery_required"] and isinstance(data.get("host"), dict))
            result["state"] = "ready" if ready else "degraded"
        host = data.get("host")
        revision = None
        if isinstance(host, dict):
            revision = host.get("solidworks_revision") or host.get("revision")
        for key, value in (("server_version", data.get("server_version")), ("host_revision", revision)):
            if isinstance(value, str) and re.fullmatch(r"[0-9]+(?:[.][0-9]+){1,4}", value):
                result[key] = value
        operations = data.get("operations")
        if isinstance(operations, list) and all(isinstance(op, str) for op in operations):
            result["operation_count"] = len(operations)
    except ConnectionRefusedError as error:
        if getattr(error, "_swcli_transport_phase", None) == "connect":
            result["state"] = "stopped"
    except Exception:
        # TLS, timeout or malformed response cannot prove that a daemon stopped.
        pass
    return result


def macsw_diagnostics(contents, prefix):
    try:
        manifest = read_plist(contents / "Resources/BuildManifest.plist")
    except (OSError, ValueError, plistlib.InvalidFileException):
        manifest = {}
    try:
        variant = read_plist(contents / "Info.plist").get("MacSWWineVariant", "standard")
    except (OSError, ValueError, plistlib.InvalidFileException):
        variant = None
    result = {"app_version": manifest.get("AppVersion"), "app_build": manifest.get("AppBuild"),
              "app_variant": variant if variant in ("fex", "rosetta", "standard") else None,
              "bundled_version": manifest.get("SWCLIVersion"),
              "container": container_diagnostics(contents, prefix),
              "daemon": daemon_diagnostics()}
    print(json.dumps({"success": True, "result": result}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contents", type=Path)
    parser.add_argument("prefix", type=Path)
    parser.add_argument("action", choices=("status", "check", "install", "restore", "client", "probe", "delegate"))
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    contents, prefix = args.contents, args.prefix.resolve()
    if args.action == "client" and args.arguments == ["macsw", "status", "--json"]:
        macsw_diagnostics(contents, prefix)
    elif args.action in ("client", "probe"):
        run_client(contents, prefix, [args.action, *args.arguments])
    elif args.action == "status":
        # Inspect the selected CLI without launching Wine or requiring a
        # current bottle. Keep migration and runtime swaps mutually exclusive.
        from wine_runtime import launch_lock
        with launch_lock(prefix), runtime_lock(prefix):
            print(json.dumps(status(contents, prefix)))
    elif args.action == "delegate":
        import subprocess
        from contextlib import ExitStack
        with ExitStack() as stack:
            try:
                stack.enter_context(runtime_lock(prefix))
            except (RuntimeError, OSError) as error:
                if args.arguments[:1] not in (["start"], ["restart"]) or "--json" not in args.arguments:
                    raise
                print(str(error), file=sys.stderr)
                print(json.dumps({
                    "success": False, "launch_attempted": False, "outcome_unknown": False,
                    "stage": "lock", "error": {"code": "MacSWHostPreparationFailed",
                    "message": "无法锁定 SWCLI 运行时，请检查容器状态及更新任务。"},
                }))
                return 1
            return subprocess.run([resources(contents) / "bin/swcli-daemon-utils", *args.arguments],
                                  env=dict(os.environ, MACSW_SWCLI_LOCKED="1")).returncode
    else:
        if args.action in ("install", "restore"):
            switch(contents, prefix, restore=args.action == "restore",
                   expected=args.arguments[0] if args.arguments else None)
        with runtime_lock(prefix):
            result = status(contents, prefix)
            if args.action == "check":
                _, catalog = check(contents)
                if catalog and (not result["installed"]
                                or stable_version(catalog["version"]) > stable_version(result["installed"])):
                    result["available"] = catalog["version"]
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"SWCLI：{error}", file=sys.stderr)
        raise SystemExit(1)
