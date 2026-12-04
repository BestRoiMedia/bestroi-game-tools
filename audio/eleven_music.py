#!/usr/bin/env python3
"""Budgeted ElevenLabs music generation, loop preparation and free audio QA.

No automatic retries. Originals and sanitized provenance stay outside runtime.
Only the generate subcommand can make a paid call; plan/prepare/qa are offline.
"""
import argparse
from array import array
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
from pathlib import Path
import socket
import subprocess
import sys
import urllib.error
import urllib.request

ENDPOINT = "https://api.elevenlabs.io/v1/music"


def stamp():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n")


def append(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(value) + "\n")


def load_key(path):
    for line in path.read_text().splitlines():
        name, sep, value = line.partition("=")
        if sep and name.strip() == "ELEVENLABS_API_KEY":
            return value.strip().strip("\"'")
    raise SystemExit("ELEVENLABS_API_KEY is missing; no request made")


def generate(args):
    # Hold one lock through the request and final provenance writes: two CLI
    # processes must not both pass the budget/original checks before either logs.
    ledger_dir = args.source_dir.parent
    ledger_dir.mkdir(parents=True, exist_ok=True)
    with (ledger_dir / ".generation.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another music generation holds this ledger lock; no request made")
        generate_locked(args)


def generate_locked(args):
    plan = json.loads(args.plan.read_text())
    track = next((t for t in plan["tracks"] if t["id"] == args.track), None)
    if track is None:
        raise SystemExit("Unknown track id")
    dest = args.source_dir / (args.track + ".mp3")
    if dest.exists():
        raise SystemExit("Original already exists; refusing to regenerate")
    ledger = args.source_dir.parent / "calls.jsonl"
    records = [json.loads(s) for s in ledger.read_text().splitlines()] if ledger.exists() else []
    # A prior dispatch may have billed even when transport failed. Preserve the
    # ledger and any partial response for recovery; no CLI invocation is a retry
    # authorization. Even a succeeded record without its original needs recovery.
    if any(r.get("track") == args.track for r in records):
        raise SystemExit("Prior request exists for this track; recover/reconcile it before any new paid call")
    if dest.with_suffix(".partial").exists():
        raise SystemExit("Partial response exists; preserve/recover it, no request made")
    attempts = sum(r.get("status") == "started" for r in records)
    if attempts >= plan["max_generation_attempts"]:
        raise SystemExit("Generation-attempt budget exhausted")
    key = load_key(args.key_file)
    try:
        socket.getaddrinfo("api.elevenlabs.io", 443)
    except OSError:
        raise SystemExit("Network DNS unavailable; zero generation requests made")
    payload = {"prompt": track["prompt"], "music_length_ms": track["music_length_ms"],
               "force_instrumental": True, "model_id": plan["model_id"]}
    record = {"utc": stamp(), "track": args.track, "status": "started",
              "endpoint": ENDPOINT, "request": payload,
              "output_format": plan["output_format"], "attempt": attempts + 1}
    append(ledger, record)
    req = urllib.request.Request(ENDPOINT + "?output_format=" + plan["output_format"],
        data=json.dumps(payload).encode(),
        headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=600) as response:
            content_type = response.headers.get("Content-Type", "")
            if not (content_type.startswith("audio/") or content_type.startswith("application/octet-stream")):
                append(ledger, {"utc": stamp(), "track": args.track, "status": "invalid_content_type"})
                raise SystemExit("Unexpected response type; no retry made")
            dest.parent.mkdir(parents=True, exist_ok=True)
            temp = dest.with_suffix(".partial")
            with temp.open("wb") as f:
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
            temp.replace(dest)
            result = {"utc": stamp(), "track": args.track, "status": "succeeded",
                "bytes": dest.stat().st_size, "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
                "song_id": response.headers.get("song-id"),
                "request_id": response.headers.get("request-id"),
                "character_cost": response.headers.get("character-cost")}
            append(ledger, result)
            write_json(args.source_dir.parent / (args.track + ".provenance.json"),
                       {"provider": "ElevenLabs", "generation": record, "result": result})
            print(json.dumps(result))
    except urllib.error.HTTPError as exc:
        append(ledger, {"utc": stamp(), "track": args.track, "status": "http_error", "http_status": exc.code})
        raise SystemExit(f"ElevenLabs HTTP {exc.code}; no retry made")
    except (urllib.error.URLError, TimeoutError, OSError):
        append(ledger, {"utc": stamp(), "track": args.track, "status": "network_error", "billing": "unknown"})
        raise SystemExit("Generation transport failed; billing unknown; no retry made")


def probe(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
        "format=duration:stream=codec_name,sample_rate,channels", "-of", "json", str(path)],
        check=True, capture_output=True, text=True)
    return json.loads(p.stdout)


def decoded_duration(path):
    # MP3 container duration can include encoder padding. The decoder trims it,
    # so use its sample count when positioning atrim and crossfade boundaries.
    pcm = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path),
        "-f", "s16le", "-ac", "1", "-ar", "44100", "pipe:1"],
        check=True, capture_output=True).stdout
    if len(pcm) < 2:
        raise SystemExit("Source decoded audio is empty")
    return (len(pcm) // 2) / 44100


def prepare(args):
    # Circular 100 ms crossfade removes endpoint clicks, not a substitute for listening.
    # Rotate the loop so its stored end flows directly into its stored beginning.
    duration = decoded_duration(args.source)
    overlap = args.crossfade_ms / 1000
    if not 0 < overlap < duration / 4:
        raise SystemExit("Crossfade must be positive and below one-quarter of duration")
    end = duration - overlap
    edge_fade = getattr(args, "edge_fade_ms", 0) / 1000
    if not 0 <= edge_fade <= min(0.025, overlap / 2):
        raise SystemExit("Edge fade must be 0–25 ms and at most half the crossfade")
    envelope = (f",afade=t=in:st=0:d={edge_fade},afade=t=out:st={end-edge_fade}:d={edge_fade}"
                if edge_fade else "")
    filt = (f"[0:a]asplit=3[a][b][c];"
            f"[a]atrim=start={overlap}:end={end},asetpts=PTS-STARTPTS[mid];"
            f"[b]atrim=start={end},asetpts=PTS-STARTPTS[tail];"
            f"[c]atrim=end={overlap},asetpts=PTS-STARTPTS[head];"
            f"[tail][head]acrossfade=d={overlap}:c1=tri:c2=tri[blend];"
            "[mid][blend]concat=n=2:v=0:a=1,"
            f"loudnorm=I=-20:TP=-3:LRA=11,aresample=44100{envelope}[out]")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(args.source),
        "-filter_complex", filt, "-map", "[out]", "-ac", "2", "-c:a", "libmp3lame",
        "-b:a", "128k", "-map_metadata", "-1", str(args.output)], check=True)
    report = {"source": str(args.source), "output": str(args.output),
              "source_sha256": hashlib.sha256(args.source.read_bytes()).hexdigest(),
              "processing": {"circular_crossfade_ms": args.crossfade_ms, "edge_fade_ms": edge_fade * 1000,
                  "source_decoded_duration_s": duration,
                  "normalization_target_lufs": -20, "true_peak_target_db": -3,
                  "note": "Circular endpoint de-click only; musical phrase seam requires listening."},
              "qa": qa_file(args.output)}
    write_json(args.report, report)
    print(json.dumps(report))


def qa_file(path):
    info = probe(path)
    pcm = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path),
        "-f", "f32le", "-ac", "2", "-ar", "44100", "pipe:1"],
        check=True, capture_output=True).stdout
    samples = array("f")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        raise SystemExit("Decoded audio is empty")
    peak = max(abs(x) for x in samples)
    rms = math.sqrt(sum(x*x for x in samples) / len(samples))
    step = max(abs(samples[-2] - samples[0]), abs(samples[-1] - samples[1]))
    delta_rms = math.sqrt(sum((samples[i] - samples[i-2])**2 for i in range(2, len(samples))) / (len(samples)-2))
    loudness = subprocess.run(["ffmpeg", "-nostdin", "-v", "info", "-i", str(path),
        "-af", "loudnorm=I=-20:TP=-3:LRA=11:print_format=json", "-f", "null", "-"],
        check=True, capture_output=True, text=True).stderr
    measured, _ = json.JSONDecoder().raw_decode(loudness[loudness.rfind("{"):])
    db = lambda value: round(20 * math.log10(max(value, 1e-12)), 2)
    return {"decode": "PASS", "duration_s": round(len(samples)/88200, 3),
            "sample_peak_dbfs": db(peak), "rms_dbfs": db(rms),
            "integrated_lufs": measured["input_i"], "true_peak_dbtp": measured["input_tp"],
            "endpoint_step": round(step, 7), "endpoint_step_vs_typical_delta": round(step/max(delta_rms, 1e-12), 3),
            "clipping_samples": sum(abs(x) >= 1 for x in samples),
            "container": info, "listening_review": "PENDING"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    g = sub.add_parser("generate", help="PAID: one request, never automatically retried")
    g.add_argument("plan", type=Path)
    g.add_argument("track")
    g.add_argument("--source-dir", type=Path, required=True)
    g.add_argument("--key-file", type=Path, required=True)
    g.set_defaults(fn=generate)
    prep = sub.add_parser("prepare", help="Offline: preserve source, normalize, circular de-click")
    prep.add_argument("source", type=Path)
    prep.add_argument("output", type=Path)
    prep.add_argument("--report", type=Path, required=True)
    prep.add_argument("--crossfade-ms", type=float, default=100)
    prep.add_argument("--edge-fade-ms", type=float, default=0, help="Optional 0–25 ms endpoint envelope to reduce codec edge clicks")
    prep.set_defaults(fn=prepare)
    q = sub.add_parser("qa", help="Offline: decode and measure an existing audio file")
    q.add_argument("file", type=Path)
    q.set_defaults(fn=lambda a: print(json.dumps(qa_file(a.file), indent=2)))
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
