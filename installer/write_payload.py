"""List every file setup installs, for setup itself: python write_payload.py STAGING

Setup reads payload.txt to check its own copy, to know which files are Uoink's, and
to remove exactly those when Uoink is uninstalled. topics.json is left out: Settings
edits it, so it belongs to the person using Uoink.
"""
import hashlib
from pathlib import Path
import sys

NOT_INSTALLED = {'payload.txt', 'upgrade_prep.ps1', 'topics.json'}


def listing(staging):
    staging = Path(staging)
    files = []
    for path in staging.rglob('*'):
        name = path.relative_to(staging)
        if path.is_file() and str(name) not in NOT_INSTALLED and name.parts[0] != 'installer-assets':
            files.append('\\'.join(name.parts) + f'|{path.stat().st_size}\r\n')
    body = ''.join(sorted(files)).encode()
    return body + b'end ' + hashlib.sha256(body).hexdigest().encode() + b'\r\n'


def write(staging):
    Path(staging, 'payload.txt').write_bytes(listing(staging))


if __name__ == '__main__':
    write(sys.argv[1])
