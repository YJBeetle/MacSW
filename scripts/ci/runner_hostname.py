"""Use the runner's existing local short name for the signed Wine smoke."""
from contextlib import contextmanager
from ipaddress import ip_address
import os
from pathlib import Path
import re
import socket
import subprocess
import sys


def local_alias(host, hosts):
    match = re.fullmatch(r'([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)\.local', host, re.I)
    if not match:
        return None
    short = match.group(1)
    for line in hosts.splitlines():
        fields = line.split('#', 1)[0].lower().split()
        if short.lower() in fields[1:]:
            try:
                address = ip_address(fields[0])
            except ValueError:
                continue
            if not address.is_unspecified and not address.is_multicast:
                return short
    return None


def set_name(name):
    subprocess.run(['sudo', '-n', '/bin/hostname', name], check=True, timeout=10)
    if socket.gethostname() != name:
        raise RuntimeError('Runner hostname transition failed')


@contextmanager
def local_runner_name():
    if (sys.platform != 'darwin' or os.getenv('GITHUB_ACTIONS') != 'true'
            or os.getenv('RUNNER_ENVIRONMENT') != 'github-hosted'):
        yield
        return
    original = socket.gethostname()
    short = local_alias(original, Path('/etc/hosts').read_text())
    if not short:
        print('No matching local short alias; retaining runner hostname.', flush=True)
        yield
        return
    try:
        set_name(short)
        print('Using runner-local short hostname for Wine.', flush=True)
        yield
    finally:
        if socket.gethostname() == short:
            set_name(original)
        if socket.gethostname() != original:
            raise RuntimeError('Unexpected concurrent runner hostname change')
        print('Runner hostname restored.', flush=True)


if __name__ == '__main__':
    with local_runner_name():
        sys.exit(subprocess.run(sys.argv[1:]).returncode)
