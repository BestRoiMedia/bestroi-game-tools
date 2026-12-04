#!/usr/bin/env python3
"""Trim, peak-normalize and verify ElevenLabs one-shots without synthesizing assets.

process_sfx.py SPEC.json --runtime DIR
process_sfx.py --self-test  # Temporary deterministic fixture, never a game asset.
Requires ffmpeg and numpy. Source originals are always preserved.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import wave

import numpy as np

RATE = 44100


def decode(path):
    data = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'f32le',
                           '-ar', str(RATE), '-ac', '1', '-'], check=True, capture_output=True).stdout
    return np.frombuffer(data, dtype='<f4').copy()


def prepare(samples, max_seconds, peak_dbfs):
    if not len(samples) or not np.isfinite(samples).all():
        raise ValueError('Empty or invalid audio')
    peak = float(np.max(np.abs(samples)))
    if peak < 1e-6:
        raise ValueError('Silent source')
    # Relative -40 dB onset: removes model padding, preserves a 3 ms attack margin.
    active = np.flatnonzero(np.abs(samples) > peak * 0.01)
    start = max(0, int(active[0]) - int(RATE * 0.003))
    end = min(len(samples), int(active[-1]) + int(RATE * 0.02))
    result = samples[start:min(end, start + round(max_seconds * RATE))].copy()
    if len(result) < int(0.03 * RATE):
        raise ValueError('Source has less than 30 ms usable audio')
    # Tiny attack and 20 ms release prevent click artifacts, including duration caps.
    attack, release = min(len(result), int(RATE * 0.002)), min(len(result), int(RATE * 0.02))
    result[:attack] *= np.linspace(0, 1, attack)
    result[-release:] *= np.linspace(1, 0, release)
    result *= (10 ** (peak_dbfs / 20)) / np.max(np.abs(result))
    return result, start / RATE


def write_wav(path, samples):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(np.round(np.clip(samples, -1, 1) * 32767).astype('<i2').tobytes())


def verify(path, max_seconds, target_dbfs):
    with wave.open(str(path), 'rb') as f:
        if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, RATE):
            raise ValueError('Expected mono PCM16 44100 Hz')
    samples = decode(path)
    peak = float(np.max(np.abs(samples)))
    peak_dbfs = 20 * np.log10(max(peak, 1e-12))
    active = np.flatnonzero(np.abs(samples) > peak * 0.01)
    onset = float(active[0]) / RATE if len(active) else 999
    if len(samples) / RATE > max_seconds + 1 / RATE:
        raise ValueError('Duration cap exceeded')
    if onset > 0.03:
        raise ValueError('Attack padding exceeds 30 ms')
    if peak >= 0.999 or abs(peak_dbfs - target_dbfs) > 0.15:
        raise ValueError('Clipping or peak level mismatch')
    return dict(duration_seconds=round(len(samples) / RATE, 4),
                peak_dbfs=round(float(peak_dbfs), 2), onset_ms=round(onset * 1000, 2),
                sample_rate=RATE, channels=1, codec='pcm_s16le', technical_result='PASS')


def self_test():
    # Self-contained temporary signal exercises trim, cap, fades, quantization, QA.
    with tempfile.TemporaryDirectory(prefix='sfx-processing-check-') as d:
        t = np.arange(RATE) / RATE
        signal = np.r_[np.zeros(RATE // 5), np.sin(2 * np.pi * 440 * t) * 0.5, np.zeros(RATE // 5)]
        processed, trimmed = prepare(signal, 0.32, -12)
        path = Path(d) / 'fixture.wav'
        write_wav(path, processed)
        result = verify(path, 0.32, -12)
        assert 0.19 < trimmed < 0.21, trimmed
        assert processed[0] == 0 and processed[-1] == 0
        for invalid in (np.zeros(10000), np.array([float('nan')])):
            try:
                prepare(invalid, 0.32, -12)
            except ValueError:
                continue
            raise AssertionError('Invalid audio accepted')
        print(json.dumps({'self_test': 'PASS', 'temporary_fixture': result}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path, nargs='?')
    parser.add_argument('--runtime', type=Path)
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.spec or not args.runtime:
        parser.error('SPEC and --runtime required')
    spec = json.loads(args.spec.read_text())
    results = {}
    for sound in spec['sounds']:
        name = sound['id']
        source = args.spec.parent / 'originals' / (name + '.mp3')
        if not source.exists():
            results[name] = {'technical_result': 'MISSING', 'source': str(source)}
            continue
        samples, trimmed = prepare(decode(source), sound['max_seconds'], sound['peak_dbfs'])
        output = args.runtime / (name + '.wav')
        write_wav(output, samples)
        results[name] = verify(output, sound['max_seconds'], sound['peak_dbfs'])
        results[name]['trimmed_head_seconds'] = round(trimmed, 4)
    complete = all(r['technical_result'] == 'PASS' for r in results.values())
    report = {'result': 'PASS' if complete else 'INCOMPLETE', 'sounds': results,
              'listening_review': 'Required: technical checks do not establish subjective quality.'}
    (args.spec.parent / 'qa.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'result': report['result'], 'ready': sum(r['technical_result'] == 'PASS' for r in results.values()),
                      'missing': sum(r['technical_result'] == 'MISSING' for r in results.values())}))


if __name__ == '__main__':
    main()
