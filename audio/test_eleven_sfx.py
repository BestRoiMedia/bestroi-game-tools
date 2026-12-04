"""Offline billing-safety checks; urllib is always mocked and fixtures are temporary."""
import array
from contextlib import redirect_stdout
import io
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import wave

import eleven_sfx


class FakeResponse:
    headers = {'character-cost': '8', 'request-id': 'offline-fixture'}
    def __init__(self, content=None, error=None):
        self.content, self.error = content, error
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self):
        if self.error:
            raise self.error
        return self.content


class BillingSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = tempfile.TemporaryDirectory(prefix='eleven-offline-fixture-')
        wav = Path(cls.fixture.name) / 'fixture.wav'
        with wave.open(str(wav), 'wb') as f:
            f.setnchannels(1); f.setsampwidth(2); f.setframerate(44100)
            samples = array.array('h', (int(8000 * math.sin(2 * math.pi * 440 * n / 44100)) for n in range(22050)))
            f.writeframes(samples.tobytes())
        cls.valid_mp3 = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(wav),
            '-f', 'mp3', '-'], check=True, capture_output=True).stdout

    @classmethod
    def tearDownClass(cls):
        cls.fixture.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='eleven-sfx-offline-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.spec = self.root / 'spec.json'
        self.sound = {'id': 'jump', 'prompt': 'Temporary test only', 'generation_seconds': 0.5}
        self.spec.write_text(json.dumps({'max_calls': 2, 'sounds': [self.sound]}))

    def run_main(self, *args):
        with patch.object(sys, 'argv', ['eleven_sfx.py', str(self.spec), *args]), \
             patch.dict(os.environ, {'ELEVENLABS_API_KEY': 'offline-test-not-a-real-key'}), \
             redirect_stdout(io.StringIO()):
            eleven_sfx.main()

    def records(self):
        return [json.loads(l) for l in (self.root / 'calls.jsonl').read_text().splitlines()]

    def test_duplicate_ids_rejected_before_request(self):
        self.spec.write_text(json.dumps({'max_calls': 2, 'sounds': [self.sound, self.sound]}))
        with patch.object(eleven_sfx.urllib.request, 'urlopen') as api:
            with self.assertRaises(SystemExit):
                self.run_main()
            api.assert_not_called()

    def test_existing_corrupt_original_never_regenerated(self):
        (self.root / 'originals').mkdir()
        (self.root / 'originals/jump.mp3').write_bytes(b'not audio')
        with patch.object(eleven_sfx.urllib.request, 'urlopen') as api:
            with self.assertRaises(SystemExit):
                self.run_main()
            api.assert_not_called()

    def test_valid_existing_original_skips_request(self):
        (self.root / 'originals').mkdir()
        (self.root / 'originals/jump.mp3').write_bytes(self.valid_mp3)
        with patch.object(eleven_sfx.urllib.request, 'urlopen') as api:
            self.run_main()
            api.assert_not_called()

    def test_transport_failure_blocks_automatic_retry(self):
        with patch.object(eleven_sfx.urllib.request, 'urlopen', side_effect=urllib.error.URLError('offline')) as api:
            with self.assertRaises(SystemExit):
                self.run_main()
            self.assertEqual(self.records()[-1]['status'], 'transport_error')
            with self.assertRaises(SystemExit):
                self.run_main()
            self.assertEqual(api.call_count, 1)

    def test_invalid_response_cannot_be_marked_not_sent(self):
        with patch.object(eleven_sfx.urllib.request, 'urlopen', return_value=FakeResponse(b'invalid audio')):
            with self.assertRaises(SystemExit):
                self.run_main()
        record = self.records()[-1]
        self.assertEqual(record['status'], 'response_received_error')
        self.assertEqual(record['response']['character-cost'], '8')
        self.assertTrue((self.root / 'originals/jump.tmp').exists(), 'Preserve billed response bytes for recovery')
        with self.assertRaises(SystemExit):
            self.run_main('--confirm-not-sent', 'jump')

    def test_read_failure_after_headers_is_not_a_transport_reconciliation(self):
        with patch.object(eleven_sfx.urllib.request, 'urlopen', return_value=FakeResponse(error=OSError('offline read failure'))):
            with self.assertRaises(SystemExit):
                self.run_main()
        self.assertEqual(self.records()[-1]['status'], 'response_received_error')

    def test_success_is_preserved_and_not_billed_twice(self):
        with patch.object(eleven_sfx.urllib.request, 'urlopen', return_value=FakeResponse(self.valid_mp3)) as api:
            self.run_main()
            self.run_main()
            self.assertEqual(api.call_count, 1)
        self.assertEqual([r['status'] for r in self.records()], ['started', 'success'])


if __name__ == '__main__':
    unittest.main()
