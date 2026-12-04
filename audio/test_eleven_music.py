"""Offline music billing safety: real temporary ledgers; no live network calls."""
from contextlib import redirect_stdout
import argparse
import fcntl
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

import eleven_music


class Response:
    headers = {"Content-Type": "audio/mpeg", "song-id": "offline-song"}
    def __init__(self):
        self.remaining = b"offline-response-bytes"
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self, size):
        data, self.remaining = self.remaining, b""
        return data


class MusicBillingSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="eleven-music-offline-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.plan = self.root / "plan.json"
        self.plan.write_text(json.dumps({"max_generation_attempts": 4,
            "model_id": "music_v1", "output_format": "mp3_44100_128",
            "tracks": [{"id": "menu", "prompt": "Offline fixture", "music_length_ms": 60000}]}))
        self.args = argparse.Namespace(plan=self.plan, track="menu",
            source_dir=self.root / "originals", key_file=self.root / "absent.env")
        self.ledger = self.root / "calls.jsonl"
        self.key = patch.object(eleven_music, "load_key", return_value="offline-not-a-key").start()
        self.addCleanup(patch.stopall)
        self.dns = patch.object(eleven_music.socket, "getaddrinfo", return_value=[]).start()
        self.api = patch.object(eleven_music.urllib.request, "urlopen", return_value=Response()).start()

    def run_generator(self):
        with redirect_stdout(io.StringIO()):
            eleven_music.generate(self.args)

    def seed(self, records):
        self.ledger.write_text("".join(json.dumps(r) + "\n" for r in records))

    def records(self):
        return [json.loads(l) for l in self.ledger.read_text().splitlines()]

    def test_every_prior_track_status_blocks_reissue_before_key_or_dns(self):
        for status in ("started", "network_error", "http_error", "invalid_content_type", "succeeded", "unknown"):
            with self.subTest(status=status):
                self.seed([{"track": "menu", "status": status}])
                with self.assertRaisesRegex(SystemExit, "Prior request"):
                    self.run_generator()
                self.key.assert_not_called()
                self.dns.assert_not_called()
                self.api.assert_not_called()
                self.assertEqual(self.records(), [{"track": "menu", "status": status}])

    def test_budget_counts_other_track_dispatches_and_never_makes_request(self):
        self.seed([{"track": "other", "status": "started"}] * 4)
        with self.assertRaisesRegex(SystemExit, "budget"):
            self.run_generator()
        self.key.assert_not_called()
        self.api.assert_not_called()
        self.assertEqual(len(self.records()), 4)

    def test_lock_blocks_before_key_ledger_or_dispatch(self):
        with (self.root / ".generation.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(SystemExit, "lock"):
                self.run_generator()
        self.key.assert_not_called()
        self.api.assert_not_called()
        self.assertFalse(self.ledger.exists())

    def test_existing_original_is_never_overwritten(self):
        self.args.source_dir.mkdir()
        original = self.args.source_dir / "menu.mp3"
        original.write_bytes(b"preserve-paid-original")
        with self.assertRaisesRegex(SystemExit, "already exists"):
            self.run_generator()
        self.assertEqual(original.read_bytes(), b"preserve-paid-original")
        self.key.assert_not_called()
        self.api.assert_not_called()

    def test_partial_response_without_ledger_is_preserved(self):
        self.args.source_dir.mkdir()
        partial = self.args.source_dir / "menu.partial"
        partial.write_bytes(b"preserve-possibly-billed-response")
        with self.assertRaisesRegex(SystemExit, "Partial response"):
            self.run_generator()
        self.assertEqual(partial.read_bytes(), b"preserve-possibly-billed-response")
        self.key.assert_not_called()
        self.api.assert_not_called()

    def test_transport_failure_logs_once_and_blocks_next_invocation(self):
        self.api.side_effect = urllib.error.URLError("offline")
        with self.assertRaisesRegex(SystemExit, "billing unknown"):
            self.run_generator()
        with self.assertRaisesRegex(SystemExit, "Prior request"):
            self.run_generator()
        self.assertEqual(self.api.call_count, 1)
        self.assertEqual([r["status"] for r in self.records()], ["started", "network_error"])

    def test_http_failure_logs_once_and_blocks_next_invocation(self):
        self.api.side_effect = urllib.error.HTTPError("https://offline.invalid", 403, "offline", {}, None)
        with self.assertRaisesRegex(SystemExit, "HTTP 403"):
            self.run_generator()
        with self.assertRaisesRegex(SystemExit, "Prior request"):
            self.run_generator()
        self.assertEqual(self.api.call_count, 1)
        self.assertEqual([r["status"] for r in self.records()], ["started", "http_error"])

    def test_dns_failure_does_not_create_dispatch_or_spend_budget(self):
        self.dns.side_effect = OSError("offline DNS")
        with self.assertRaisesRegex(SystemExit, "zero generation requests"):
            self.run_generator()
        self.api.assert_not_called()
        self.assertFalse(self.ledger.exists())

    def test_success_preserves_request_provenance_and_prevents_second_charge(self):
        self.run_generator()
        original = self.args.source_dir / "menu.mp3"
        self.assertEqual(original.read_bytes(), b"offline-response-bytes")
        provenance = json.loads((self.root / "menu.provenance.json").read_text())
        self.assertEqual(provenance["generation"]["request"]["force_instrumental"], True)
        self.assertEqual(provenance["result"]["song_id"], "offline-song")
        self.assertEqual([r["status"] for r in self.records()], ["started", "succeeded"])
        with self.assertRaisesRegex(SystemExit, "already exists"):
            self.run_generator()
        self.assertEqual(self.api.call_count, 1)


class MusicEndpointEnvelopeTests(unittest.TestCase):
    def test_optional_fade_reduces_codec_boundary_energy_and_preserves_original(self):
        import array, hashlib, math, subprocess, wave
        with tempfile.TemporaryDirectory(prefix="eleven-loop-envelope-") as tmp:
            root = Path(tmp); source = root / "original.wav"
            samples = array.array("h", (int(10000 * math.sin(2 * math.pi * 220 * i / 44100 + .9)) for i in range(88200)))
            with wave.open(str(source), "wb") as f:
                f.setnchannels(1); f.setsampwidth(2); f.setframerate(44100); f.writeframes(samples.tobytes())
            original = hashlib.sha256(source.read_bytes()).hexdigest()
            args = argparse.Namespace(source=source, output=root / "loop.mp3", report=root / "qa.json", crossfade_ms=100, edge_fade_ms=8)
            with redirect_stdout(io.StringIO()): eleven_music.prepare(args)
            report = json.loads(args.report.read_text())
            self.assertEqual(report["processing"]["edge_fade_ms"], 8)
            self.assertEqual(report["qa"]["clipping_samples"], 0)
            self.assertAlmostEqual(report["qa"]["duration_s"], 1.9, places=2)
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), original)
            raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(args.output), "-f", "f32le", "-ac", "1", "pipe:1"], capture_output=True, check=True).stdout
            pcm = array.array("f"); pcm.frombytes(raw)
            rms = lambda segment: math.sqrt(sum(x*x for x in segment) / len(segment))
            self.assertLess(rms(pcm[:88]), rms(pcm[4410:8820]) * .5)
            self.assertLess(rms(pcm[-88:]), rms(pcm[4410:8820]) * .5)

    def test_excessive_envelope_is_rejected_without_creating_output(self):
        with tempfile.TemporaryDirectory(prefix="eleven-loop-invalid-") as tmp:
            root = Path(tmp)
            args = argparse.Namespace(source=root / "original.wav", output=root / "loop.mp3", report=root / "qa.json", crossfade_ms=100, edge_fade_ms=40)
            with patch.object(eleven_music, "decoded_duration", return_value=2):
                with self.assertRaisesRegex(SystemExit, "Edge fade"):
                    eleven_music.prepare(args)
            self.assertFalse(args.output.exists())


if __name__ == "__main__":
    unittest.main()
