"""Verify packaged runtime primitives in a disposable Wine prefix, without SW.

This is not Toolbox GUI/CAD acceptance. Always require completion markers:
an unpatched Mono assertion can exit zero.
"""
import argparse
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import time

PROJECT = Path(__file__).resolve().parents[2]
BOOTSTRAP_PE_FILES = ('system32/wineboot.exe', 'system32/kernel32.dll',
                      'system32/cmd.exe', 'syswow64/cmd.exe')


def validate_output(output, marker, returncode):
    lines = output.replace('\r\n','\n').splitlines()
    failures = ('Assertion at', 'Unhandled Exception', 'Native Crash Reporting', 'noexec filesystem?')
    if returncode != 0 or marker not in lines or any(failure in output for failure in failures):
        raise RuntimeError('Native runtime probe did not complete: '+marker)


def initialize_prefix(run, prefix, loader):
    """Exercise the installer's exact command, not Shell/start.exe fallback."""
    if prefix.exists():
        raise RuntimeError('Bootstrap probe requires an absent, fresh Wine prefix')
    run('wineboot', [loader, r'C:\windows\system32\wineboot.exe', '-u'], timeout=240)
    for relative in BOOTSTRAP_PE_FILES:
        path = prefix/'drive_c/windows'/relative
        try:
            with path.open('rb') as stream:
                valid = stream.read(2) == b'MZ'
        except OSError:
            valid = False
        if not valid:
            raise RuntimeError('Wine bootstrap did not deploy a PE module: '+relative)
    for arch, directory in (('X64', 'system32'), ('X86', 'syswow64')):
        marker = 'WINE_BOOTSTRAP_'+arch+'_PASS'
        run('bootstrap-'+arch.lower(), [loader, 'C:\\windows\\'+directory+'\\cmd.exe',
                                       '/c', 'echo', marker], marker)


def verify(app, evidence, *, bootstrap_only=False, use_fex=False):
    app = app.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(PROJECT / 'scripts/swcli'))
    import wine_runtime
    fex = use_fex or wine_runtime.is_fex_only(app/'Contents')
    engine = 'fex' if fex else 'rosetta'
    wine = wine_runtime.runtime_root(app/'Contents', engine)
    loader = wine_runtime.loader_path(app/'Contents', engine)
    server = wine/'bin/wineserver'
    with (app/'Contents/Resources/BuildManifest.plist').open('rb') as stream:
        manifest = plistlib.load(stream)
    mono = wine/'share/wine/mono'/('wine-mono-'+manifest['FEXMonoVersion' if fex else 'MonoVersion'])
    with tempfile.TemporaryDirectory(prefix='MacSW toolbox primitives ') as directory:
        root = Path(directory)
        prefix = root/'bottle'
        env = dict(os.environ)
        for key in ('WINEDLLPATH','CX_ROOT','CX_BOTTLE','DYLD_LIBRARY_PATH','DYLD_FALLBACK_LIBRARY_PATH',
                    'WINEDLLOVERRIDES','MONO_ENV_OPTIONS','MONO_TLS_PROVIDER',
                    'MACSW_WINELOADER','MACSW_APP_NAME'):
            env.pop(key,None)
        env.update(WINEPREFIX=str(prefix),WINELOADER=str(loader),WINESERVER=str(server),
                   WINEDEBUG='err+all',WINE_MONO_AOT='interp',WINEDLLOVERRIDES='winemenubuilder.exe=d',
                   LANG='zh_CN.UTF-8',LC_ALL='zh_CN.UTF-8')
        if fex:
            env = wine_runtime.environment(app/'Contents', prefix, engine)
            env['WINEDEBUG'] = 'err+all'
            env['WINEDLLOVERRIDES'] += ';mscoree,mshtml='
        def windows(path):
            # A prefix created by Wine has its own Z: mapping; do not assume
            # that the user's main prefix has one.
            return 'Z:'+str(path).replace('/','\\')
        def run(name, arguments, marker=None, *, timeout=120):
            log = evidence/(name+'.log')
            started = time.monotonic()
            with log.open('xb') as output:
                result = subprocess.run(list(map(str,arguments)),env=env,cwd=root,
                                        stdin=subprocess.DEVNULL,stdout=output,stderr=output,timeout=timeout)
            text = log.read_text(errors='replace')
            if marker:
                validate_output(text,marker,result.returncode)
            elif result.returncode != 0:
                raise RuntimeError('Runtime probe command failed: '+name)
            print(name+' passed in '+str(round(time.monotonic()-started,2))+'s',flush=True)
        # Run before starting any server so dyld errors survive prefix cleanup.
        run('wineserver-version', [server, '--version'], 'Wine '+manifest['WineVersion'])
        try:
            initialize_prefix(run, prefix, loader)
            if bootstrap_only:
                return
            if fex:
                env['WINEDLLOVERRIDES'] = wine_runtime.environment(app/'Contents', prefix, engine)['WINEDLLOVERRIDES']
            env['WINE_MONO_AOT'] = 'none'
            run('mono-path',[loader,'reg','add',r'HKCU\Software\Wine\Mono','/v','RuntimePath',
                             '/t','REG_SZ','/d',windows(mono),'/f'])
            executable = root/'msxml-schema.exe'
            run('msxml-compile',['x86_64-w64-mingw32-gcc','-O2','-Wall',
                                PROJECT/'native/msxml_schema_namespace_probe.c','-o',executable,'-lole32','-loleaut32'])
            run('msxml',[loader,windows(executable)],'XML_NAMESPACE_PROBE_PASS')
            certificate = root/'btls-cert.pem'
            run('certificate',['openssl','req','-x509','-newkey','rsa:2048','-nodes',
                               '-subj','/CN=MacSW-CCW-Probe','-days','1',
                               '-keyout',root/'btls-key.pem','-out',certificate])
            probes = (
                ('mono_ccw_release_probe','CCW_RELEASE_PROBE_PASS',[]),
                ('mono_btls_probe','MONO_BTLS_PROBE_PASS',[windows(certificate)]),
            )
            for stem, marker, arguments in probes:
                executable = root/(stem+'.exe')
                run(stem+'-compile',[loader,windows(mono/'lib/mono/4.5/mcs.exe'),'-platform:x64',
                                    '-out:'+windows(executable),windows(PROJECT/'native'/(stem+'.cs'))])
                run(stem,[loader,windows(executable),*arguments],marker)
            if fex:
                executable = root/'ccw-x86.exe'
                run('ccw-x86-compile',[loader,windows(mono/'lib/mono/4.5/mcs.exe'),'-platform:x86',
                    '-out:'+windows(executable),windows(PROJECT/'native/mono_ccw_release_probe.cs')])
                run('ccw-x86',[loader,windows(executable)],'CCW_RELEASE_PROBE_PASS')
                # AnyCPU selects the x64 guest here. Require explicit ARM64
                # fixtures and verify the engine that actually loaded.
                cecil, = (mono/'lib/mono/gac/Mono.Cecil').glob('0.11.*/Mono.Cecil.dll')
                retarget = root/'retarget.exe'
                run('retarget-compile',[loader,windows(mono/'lib/mono/4.5/mcs.exe'),'-platform:x64',
                    '-r:'+windows(cecil),'-out:'+windows(retarget),windows(PROJECT/'native/mono_arm64_probe_target.cs')])
                run('retarget',[loader,windows(retarget),*[windows(root/(s+'.exe')) for s, _, _ in probes]])
                env['WINEDEBUG'] = '+loaddll'
                for stem, marker, arguments in probes:
                    name = stem+'-arm64'
                    run(name,[loader,windows(root/(stem+'.exe.arm64.exe')),*arguments],marker)
                    if not any('Loaded ' in line and 'libmono-2.0-arm64.dll' in line
                               for line in (evidence/(name+'.log')).read_text(errors='replace').splitlines()):
                        raise RuntimeError('Native ARM64 Mono engine not observed: '+name)
        finally:
            # Only this fresh prefix is stopped; never use inherited WINEPREFIX.
            failed = sys.exc_info()[0] is not None
            try:
                subprocess.run([str(server),'-k'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
                subprocess.run([str(server),'-w'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30,check=True)
            except Exception:
                if not failed:
                    raise
                print('Probe cleanup failed; original test failure preserved.',file=sys.stderr)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',required=True,type=Path)
    parser.add_argument('--evidence',required=True,type=Path)
    parser.add_argument('--bootstrap-only',action='store_true',
                        help='Only verify fresh installer initialization and x64/x86 PE execution')
    parser.add_argument('--fex',action='store_true',help='Probe FEX in a dual-runtime App')
    arguments = parser.parse_args()
    verify(arguments.app,arguments.evidence,bootstrap_only=arguments.bootstrap_only,use_fex=arguments.fex)
