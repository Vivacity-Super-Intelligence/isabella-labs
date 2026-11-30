"""Poll and fulfill bounded firmware jobs using a locally installed ESP-IDF 5.5.4.

Run as a dedicated non-root user without serial device access. The installed
toolchain and this worker's checked-out source must be trusted by the operator.
"""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'firmware' / 'commissioning'
VERSION = 'v5.5.4'


def run(args, cwd):
    compiler_env = os.environ.copy()
    compiler_env.pop('VIVACITY_FIRMWARE_WORKER_SECRET', None)
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True,
                          timeout=420, env=compiler_env | {
        'LC_ALL': 'C.UTF-8', 'TZ': 'UTC', 'CCACHE_DISABLE': '1',
        'IDF_COMPONENT_MANAGER': '0', 'SOURCE_DATE_EPOCH': '0',
    }).stdout


def check_toolchain():
    # ESP-IDF probes the working directory with Git, which may be a large
    # Windows checkout when this worker is launched from WSL.
    with tempfile.TemporaryDirectory(prefix='viva-idf-version-') as directory:
        version = run(['idf.py', '--version'], directory)
    if version.strip() != f'ESP-IDF {VERSION}':
        raise RuntimeError(f'Firmware builds require ESP-IDF {VERSION}.')


def build(target, evidence, notify=lambda: None):
    if target not in ('esp32', 'esp32s3') or not re.fullmatch(r'[a-f0-9]{64}', evidence):
        raise ValueError('Invalid target or evidence digest.')
    with tempfile.TemporaryDirectory(prefix='viva-esp-') as temporary:
        project = Path(temporary) / 'project'
        shutil.copytree(SOURCE, project)
        (project / 'main' / 'evidence.h').write_text(
            f'#define VIVACITY_EVIDENCE_SHA256 "{evidence}"\n', encoding='ascii')
        # Both profiles use the same source and separate SDK configurations.
        run(['idf.py', '-D', f'IDF_TARGET={target}', 'build'], project)
        notify()
        layout = json.loads((project / 'build' / 'flasher_args.json').read_text())
        flash_files = {int(offset, 0): file for offset, file in layout['flash_files'].items()}
        bootloader = 0x1000 if target == 'esp32' else 0
        if set(flash_files) != {bootloader, 0x8000, 0x10000}:
            raise RuntimeError('Unexpected ESP-IDF flash layout.')
        for offset in (bootloader, 0x10000):
            output = run([sys.executable, '-m', 'esptool', '--chip', target, 'image_info',
                          str(project / 'build' / flash_files[offset])], project)
            if 'Checksum:' not in output or '(valid)' not in output:
                raise RuntimeError('Espressif image checksum verification failed.')
        merged = project / 'vivacity.bin'
        # Use the ESP-IDF-generated flash arguments for the merged raw image.
        run(['idf.py', 'merge-bin', '-f', 'raw', '-o', str(merged)], project)
        image = merged.read_bytes()
        if len(image) > 2 * 1024 * 1024:
            raise RuntimeError('Image exceeded the firmware artifact bound.')
        return image


class RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(endpoint, secret, path, payload=None):
    req = Request(endpoint + '/v1/firmware-worker/' + path, method='PUT' if payload else 'POST',
                  data=json.dumps(payload).encode() if payload else None,
                  headers={'Authorization': 'Bearer ' + secret, 'Content-Type': 'application/json'})
    with build_opener(RejectRedirect()).open(req, timeout=25) as response:
        return json.load(response)


def poll(endpoint, secret):
    parsed = urlsplit(endpoint)
    if not (parsed.scheme == 'https' or (parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1'))):
        raise ValueError('The worker requires HTTPS for remote runtime access.')
    if len(secret) < 32:
        raise ValueError('Set VIVACITY_FIRMWARE_WORKER_SECRET to the matching worker secret (32+ characters).')
    while True:
        try:
            job = request(endpoint, secret, 'claim')
            if job:
                def report(status, **payload):
                    return request(endpoint, secret, job['id'], {'lease': job['lease'], 'status': status} | payload)
                try:
                    image = build(job['target'], job['source_sha256'], lambda: report('verifying'))
                    report('ready', image_base64=base64.b64encode(image).decode())
                except (subprocess.SubprocessError, RuntimeError, ValueError, OSError) as exc:
                    print(str(exc), file=sys.stderr, flush=True)
                    if isinstance(exc, subprocess.CalledProcessError):
                        print((exc.stdout or '')[-4000:], (exc.stderr or '')[-4000:], file=sys.stderr, flush=True)
                    report('failed')
        except (HTTPError, URLError, TimeoutError) as exc:
            print(f'Firmware worker request failed: {type(exc).__name__}', file=sys.stderr, flush=True)
        time.sleep(4)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--runtime')
    cli.add_argument('--target', choices=('esp32', 'esp32s3'))
    cli.add_argument('--evidence')
    cli.add_argument('--output', type=Path)
    args = cli.parse_args()
    check_toolchain()
    if args.runtime and not (args.target or args.evidence or args.output):
        poll(args.runtime.rstrip('/'), os.getenv('VIVACITY_FIRMWARE_WORKER_SECRET', ''))
    elif not args.runtime and args.target and args.evidence and args.output:
        try:
            args.output.write_bytes(build(args.target, args.evidence))
        except subprocess.CalledProcessError as exc:
            print((exc.stdout or '')[-8000:], (exc.stderr or '')[-8000:], file=sys.stderr)
            raise
    else:
        cli.error('Use --runtime, or use --target, --evidence and --output for a local verification build.')
