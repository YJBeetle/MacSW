import os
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
    if engine == "fex":
        for key, folder in [("FEXWinebootARM64SHA256", "system32"),
                            ("FEXDnsapiARM64SHA256", "system32"), ("FEXDnsapiX86SHA256", "syswow64")]:
            mod = root / wine.FEX_MODULES[key]
            wine.stage_file(mod, system / folder / mod.name)




import ipaddress, socket, tempfile, platform

def interfaces():
    result={}
    for line in sp.check_output(['/sbin/ifconfig','-a'],text=True).splitlines():
        if line and not line[0].isspace():
            iface=line.split(':')[0]
        elif line.strip().startswith(('inet ','inet6 ')):
            addr=str(ipaddress.ip_address(line.split()[1].split('%')[0]))
            result.setdefault(addr,[]).append([iface,socket.if_nametoindex(iface)])
    return result

def collect(label,cmd,env):
    before=interfaces()
    p=sp.run(cmd,env=env,capture_output=True,timeout=420,check=True)
    after=interfaces()
    queries={}
    for line in p.stdout.decode().splitlines():
        k,*values=line.split('\t')
        if k=='H':
            host,=values
        elif k=='D':
            print(label, 'DnsQuery_A AAAA', values[0], values[1], flush=True)
        elif k=='Q':
            key,ms,rc=values
            queries[key]={'ms':float(ms),'rc':int(rc),'answers':[]}
        elif k=='A':
            addr,scope,flags,typ,proto,canonical=values
            addr=str(ipaddress.ip_address(addr))
            queries[key]['answers'].append(dict(addr=addr,scope=int(scope),flags=int(flags),type=int(typ),
                proto=int(proto),canon=canonical,interfaces=before.get(addr,[])))
    assert host.lower()==socket.gethostname().lower() and len(queries)==9
    for k,q in queries.items():
        print(label,k,q['ms'],q['rc'],[sum(ipaddress.ip_address(a['addr']).version==v for a in q['answers']) for v in (4,6)],flush=True)
    report[label]=dict(host=host,before=before,after=after,queries=queries,
                       wine_local_fallback=p.stderr.count(b'Failed to resolve your host name IP'))
    return queries


tmp = Path(sys.argv[1]).resolve()
contents = tmp/'preview/MacSW.app/Contents'
runtime = wine.runtime_root(contents, 'fex')
report = {}
native = collect('native', [tmp/'native'], os.environ)
with tempfile.TemporaryDirectory(prefix='resolver-', dir=tmp) as work:
    prefix = Path(work)/'bottle'
    os.environ.update(USERPROFILE=work, TMPDIR=work)
    initialize(contents,prefix,'rosetta')
    initialize(contents,prefix,'fex')
    env = wine.environment(contents,prefix,'fex')
    env['WINEDLLOVERRIDES'] += ';mshtml,mscoree='
    env['WINEDEBUG'] = '-all,err+winediag'
    shutil.copyfile(tmp/'probe.exe',prefix/'drive_c/resolver.exe')
    resolution = {}
    for variant in ('baseline','helper','without-0034','without-0035'):
        if variant=='helper':
            for name in ('ws2_32.so','dnsapi.so','macsw-resolver'):
                shutil.copy2(tmp/'helper'/name, runtime/'lib/wine/aarch64-unix'/name)
        elif variant=='without-0034':
            target = runtime/'lib/wine/aarch64-windows/wineboot.exe'
            shutil.copy2(target,tmp/'wineboot-0034.exe')
            shutil.copy2(tmp/'unmodified/aarch64-windows/wineboot.exe',target)
            wine.stage_file(target,prefix/'drive_c/windows/system32/wineboot.exe')
        elif variant=='without-0035':
            target = runtime/'lib/wine/aarch64-windows/wineboot.exe'
            shutil.copy2(tmp/'wineboot-0034.exe',target)
            wine.stage_file(target,prefix/'drive_c/windows/system32/wineboot.exe')
            for arch,folder in (('aarch64-windows','system32'),('i386-windows','syswow64')):
                target = runtime/'lib/wine'/arch/'dnsapi.dll'
                shutil.copy2(tmp/'unmodified'/arch/'dnsapi.dll',target)
                wine.stage_file(target,prefix/'drive_c/windows'/folder/'dnsapi.dll')
        started = time.monotonic()
        try:
            if variant != 'baseline':
                sp.run([wine.loader_path(contents,'fex'), runtime/'lib/wine/aarch64-windows/wineboot.exe','-u'],
                       env=env,timeout=100,check=True,capture_output=True)
                print(variant,'wineboot -u seconds',round(time.monotonic()-started,3),flush=True)
            resolution[variant] = collect(variant,[wine.loader_path(contents,'fex'),'C:' + chr(92) + 'resolver.exe'],env)
            print(variant,'boot and probe seconds',round(time.monotonic()-started,3),flush=True)
        except (sp.TimeoutExpired,sp.CalledProcessError) as error:
            print(variant,type(error).__name__,flush=True)
        finally:
            sp.run([env['WINESERVER'],'-k'],env=env,timeout=15)
            sp.run([env['WINESERVER'],'-w'],env=env,timeout=30,check=True)
            wine.require_server_idle(prefix)

def addresses(query):
    return {(answer['addr'],answer['scope']) for answer in query['answers']}

for variant,result in resolution.items():
    for key in ('self','canon4','ipv4','ipv6','repeat'):
        print(variant,key,'native-address-match',addresses(native[key])==addresses(result[key]),flush=True)
assert 'helper' in resolution
assert all(addresses(native[key]) == addresses(resolution['helper'][key])
           and resolution['helper'][key]['ms'] < 5000
           for key in ('self','ipv4','ipv6','repeat'))
