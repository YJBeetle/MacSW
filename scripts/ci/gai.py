import ipaddress
import os
import socket
import tempfile
from pathlib import Path
import shutil
import subprocess as sp
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "swcli"))
import wine_runtime as wine


def initialize(contents, prefix, engine):
    if engine == "fex":
        wine.require_server_idle(prefix)
        wine.stage_runtime(contents, prefix, {"format": 2}, {"format": 3, "runtime": "fex"})
    root = wine.runtime_root(contents, engine)
    arch = "aarch64-windows" if engine == "fex" else "x86_64-windows"
    env = wine.environment(contents, prefix, engine)
    env["WINEDLLOVERRIDES"] += ";mshtml,mscoree="
    sp.run([wine.loader_path(contents, engine), root / "lib/wine" / arch / "wineboot.exe", "-u"],
           env=env, stdin=sp.DEVNULL, timeout=180, check=True)
    sp.run([env["WINESERVER"], "-w"], env=env, timeout=90, check=True)
    wine.require_server_idle(prefix)
    system = prefix / "drive_c/windows"
    if wine.pe_machine(system / "system32/ntdll.dll") != (0xaa64 if engine == "fex" else 0x8664):
        raise ValueError("Wrong Wine prefix architecture")
    return env


def collect(label, command, env):
    result = sp.run(command, env=env, capture_output=True, timeout=45, check=True)
    queries = {}
    dns = None
    hostname_verified = False
    for line in result.stdout.decode().splitlines():
        kind, *values = line.split(chr(9))
        if kind == 'H':
            hostname_verified = values[0].lower() == socket.gethostname().lower()
        elif kind == 'D':
            dns = float(values[0]), int(values[1])
        elif kind == 'Q':
            name, elapsed, error = values
            queries[name] = (float(elapsed), int(error), set())
        elif kind == 'A':
            address, scope, *_ = values
            queries[name][2].add((ipaddress.ip_address(address), int(scope)))
    assert hostname_verified and len(queries) == 9
    for name, (elapsed, code, addresses) in queries.items():
        print(label, name, f'{elapsed:.3f} ms', code,
              [sum(addr.version == version for addr, _ in addresses) for version in (4, 6)], flush=True)
    if dns:
        print(label, 'DnsQuery_A AAAA', f'{dns[0]:.3f} ms', dns[1], flush=True)
    if label == 'FEX':
        assert dns and dns[1] == 0 and dns[0] < 5000
    return queries


tmp = Path(sys.argv[1]).resolve()
contents = tmp / 'preview/MacSW.app/Contents'
runtime = wine.runtime_root(contents, 'fex')
payload = tmp / 'payload'
assert socket.gethostname().lower().endswith('.local')
native = collect('native', [tmp / 'native'], os.environ)
assert native['ipv6'][2], 'Native runner did not provide any IPv6 address'

for source in (payload / 'lib/wine').glob('*/*'):
    target = runtime / source.relative_to(payload)
    assert not target.is_symlink() and target.resolve().is_relative_to(runtime)
    shutil.copy2(source, target)
for module in ('macsw-resolver', 'ws2_32.so', 'dnsapi.so'):
    sp.run(['/usr/bin/codesign', '--verify', '--strict', runtime / 'lib/wine/aarch64-unix' / module], check=True)
values = {key: wine.file_digest(payload / relative) for key, relative in wine.FEX_PE_MODULES.items()}

with tempfile.TemporaryDirectory(prefix='resolver-', dir=tmp) as work:
    prefix = Path(work) / 'bottle'
    os.environ.update(USERPROFILE=work, TMPDIR=work)
    initialize(contents, prefix, 'rosetta')
    started = time.monotonic()
    env = wine.environment(contents, prefix, 'fex')
    try:
        env = initialize(contents, prefix, 'fex')
        print('FEX migration wineboot seconds', round(time.monotonic() - started, 3), flush=True)
        for key, target in wine.fex_builtin_targets(prefix):
            wine.stage_file(payload / wine.FEX_PE_MODULES[key], target)
        shutil.copyfile(tmp / 'probe.exe', prefix / 'drive_c/resolver.exe')
        start = time.monotonic()
        actual = collect('FEX', [wine.loader_path(contents, 'fex'), 'C:' + chr(92) + 'resolver.exe'], env)
        print('FEX cold x64 probe seconds', round(time.monotonic() - start, 3), flush=True)
        for key in ('self', 'canon4', 'ipv4', 'ipv6', 'repeat'):
            assert actual[key][0] < 5000 and actual[key][1] == 0, key
            assert actual[key][2] == native[key][2], key
        sp.run([env['WINESERVER'], '-w'], env=env, timeout=45, check=True)
        wine.require_server_idle(prefix)
        wine.verify_fex_builtins(prefix, values)
        print('Matched native address sets and IPv6 scopes. FEX shut down and kept the rebuilt PE files.', flush=True)
    finally:
        sp.run([env['WINESERVER'], '-k'], env=env, timeout=20)
        sp.run([env['WINESERVER'], '-w'], env=env, timeout=30, check=True)
