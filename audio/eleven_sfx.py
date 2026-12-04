#!/usr/bin/env python3
"""Generate budgeted ElevenLabs SFX from a JSON spec; safe, resumable call ledger.

Usage: eleven_sfx.py SPEC.json [id ...]
Key comes from ELEVENLABS_API_KEY; never logs authentication or raw API errors.
No automatic network retries: timeout results require explicit reconciliation.
"""
import argparse
import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.request


def validate_audio(path):
    """Decode before accepting/reusing an original; malformed responses never count as ready."""
    result = subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', str(path),
        '-map', '0:a:0', '-ar', '22050', '-ac', '1', '-f', 's16le', '-'], capture_output=True)
    if result.returncode or len(result.stdout) < 1000:
        raise ValueError('Original does not decode to usable audio')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('ids', nargs='*')
    parser.add_argument('--confirm-not-sent', metavar='ID', help='Record verified pre-request failure; performs no API call')
    args = parser.parse_args()
    spec = json.loads(args.spec.read_text())
    root = args.spec.parent
    names = [s['id'] for s in spec['sounds']]
    if len(names) != len(set(names)) or any(not re.fullmatch(r'[a-z][a-z0-9_]*', n) for n in names):
        sys.exit('Sound IDs must be unique safe lowercase identifiers')
    if set(args.ids) - set(names):
        sys.exit('Unknown sound ID requested')
    # Hold an advisory lock for the complete run, including budget reads and paid calls.
    # A second process must never race a first one into duplicate charges.
    ledger_lock = (root / 'calls.lock').open('a')
    try:
        fcntl.flock(ledger_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        ledger_lock.close()
        sys.exit('Another SFX generator owns this ledger; no request sent')
    try:
        run_locked(args, spec, root)
    finally:
        ledger_lock.close()


def run_locked(args, spec, root):
    ledger = root / 'calls.jsonl'
    calls = [json.loads(l) for l in ledger.read_text().splitlines()] if ledger.exists() else []
    starts = [l for l in calls if l['status'] == 'started']
    if args.confirm_not_sent:
        name = args.confirm_not_sent
        matches = [l for l in calls if l['id'] == name]
        if not matches or matches[-1]['status'] != 'transport_error':
            sys.exit('Only a verified transport failure can be reconciled this way')
        with ledger.open('a') as f:
            f.write(json.dumps({'id': name, 'status': 'verified_not_sent',
                'time': datetime.datetime.now(datetime.timezone.utc).isoformat()}) + '\n')
        print(name + ': recorded operator verification that request was not sent; no API call')
        return
    key = os.environ.get('ELEVENLABS_API_KEY')
    if not key:
        sys.exit('ELEVENLABS_API_KEY is not loaded')

    def log(value):
        value['time'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with ledger.open('a') as f:
            f.write(json.dumps(value) + '\n')

    for item in spec['sounds']:
        name = item['id']
        if args.ids and name not in args.ids:
            continue
        dest = root / 'originals' / (name + '.mp3')
        if dest.exists():
            try:
                validate_audio(dest)
            except (OSError, ValueError):
                sys.exit(name + ': existing original failed decode; preserve/recover it, do not regenerate automatically')
            print(name + ': existing original, no paid call', flush=True)
            continue
        previous = [l for l in calls if l['id'] == name]
        if previous and previous[-1]['status'] != 'verified_not_sent':
            sys.exit(name + ': prior request unresolved; do not repeat automatically')
        if len(starts) >= spec['max_calls']:
            sys.exit('Paid-call cap reached')
        payload = {'text': item['prompt'], 'duration_seconds': item['generation_seconds'],
                   'prompt_influence': 0.65, 'model_id': 'eleven_text_to_sound_v2', 'loop': bool(item.get('loop', False))}
        record = {'id': name, 'status': 'started', 'request': payload}
        log(record)
        starts.append(record)
        req = urllib.request.Request('https://api.elevenlabs.io/v1/sound-generation?output_format=mp3_44100_128',
            data=json.dumps(payload).encode(), headers={'xi-api-key': key, 'Content-Type': 'application/json'}, method='POST')
        response_received = False
        safe_headers = {}
        try:
            with urllib.request.urlopen(req, timeout=180) as response:
                response_received = True
                safe_headers = {h: response.headers[h] for h in ('character-cost', 'request-id') if h in response.headers}
                data = response.read()
            dest.parent.mkdir(parents=True, exist_ok=True)
            temp = dest.with_suffix('.tmp')
            temp.write_bytes(data)
            validate_audio(temp)
            temp.replace(dest)
            log({'id': name, 'status': 'success', 'bytes': len(data), 'response': safe_headers})
            print(name + ': generated (' + str(len(data)) + ' bytes), billing ' + str(safe_headers.get('character-cost', 'not returned')), flush=True)
        except urllib.error.HTTPError as err:
            # Never echo server errors, which can contain authentication context.
            log({'id': name, 'status': 'http_error', 'http_status': err.code})
            sys.exit(name + ': HTTP ' + str(err.code) + ', stopped without retry')
        except Exception as err:
            status = 'response_received_error' if response_received else (
                'transport_error' if isinstance(err, urllib.error.URLError) else 'local_error')
            record = {'id': name, 'status': status, 'error_type': type(err).__name__}
            if safe_headers:
                record['response'] = safe_headers
            if isinstance(err, urllib.error.URLError):
                record['reason_type'] = type(err.reason).__name__
            log(record)
            sys.exit(name + ': ' + type(err).__name__ + ', stopped without retry')


if __name__ == '__main__':
    main()
