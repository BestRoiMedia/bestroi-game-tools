# ElevenLabs game audio helpers

Python 3, ffmpeg and ffprobe are required. `process_sfx.py` additionally needs NumPy. All paid audio is requested from ElevenLabs; local processing only edits provider originals. Tests use temporary fixtures and mocked APIs; fixtures never enter runtime.

## Music

`eleven_music.py generate PLAN TRACK --source-dir ORIGINALS --key-file ENV` makes at most one paid request. PLAN has `model_id`, `output_format`, `max_generation_attempts`, and `tracks` with `id`, `prompt`, `music_length_ms`. Credentials are read privately; never print ENV or pass the key itself on the command line.

The source directory's parent owns the exclusive generation lock, `calls.jsonl`, and per-track provenance. Every dispatched request consumes the attempt cap, including failures. DNS failures before dispatch do not consume it. Existing originals, partial files and **any prior ledger record for the same track** block reissue. Preserve and reconcile/recover ambiguous responses instead of clearing the ledger or blindly retrying. There is deliberately no automatic retry or music override flag.

`eleven_music.py prepare SOURCE OUTPUT --report REPORT` preserves SOURCE, applies a circular endpoint crossfade and loudness normalization, then decodes/measures OUTPUT. `eleven_music.py qa FILE` measures an existing file without a paid call. Waveform checks do not certify musical seams, style, absence of voices or an in-game mix; listen before approval.

## Sound effects

`eleven_sfx.py SPEC [ID ...]` uses `ELEVENLABS_API_KEY` from the environment. SPEC has `max_calls` and `sounds` with `id`, `prompt`, `generation_seconds` and optional `loop` (true requests a seamless loop from the API). Originals and call ledger live beside SPEC. Runs are locked; valid originals skip calls, invalid originals require recovery, and previous unresolved requests block reissue. No automatic retries.

`--confirm-not-sent ID` is an operator assertion for a **verified** pre-dispatch transport failure only. Do not use it for timeouts or potentially billed requests. The record preserves the earlier attempt, which still counts toward the cap. Read failures after response headers preserve billing metadata and cannot use that reconciliation path.

`process_sfx.py SPEC --runtime DIR` converts originals into mono PCM16 44.1kHz one-shots, trims padding, caps durations, applies anti-click fades, peak-normalizes by cue, and writes technical `qa.json`. Processing SPEC entries additionally need `max_seconds` and `peak_dbfs`. Subjective loudness/quality review remains required.

## Music loops and analysis (offline)

`loopfind.py loop ORIGINAL OUT.wav` finds a bar-aligned seamless loop (soft intro and fade-out skipped, equal-power crossfade, seam-scored candidates); `analyze FILE [--loop]` gives bpm, tempo stability, loudness and motif score; `seam FILE` checks an existing loop; `selftest` uses synthetic audio. Extracted from Go Commando's `gen_audio.py` (reproduces its stored `mus_beach` loop: 66.46 s, 35.93 bars). Never write OUT over the original; listen before approval.

## Offline checks

```sh
python3 -m unittest discover -s audio -p 'test_*.py' -v
python3 audio/process_sfx.py --self-test
```

Run from the shared tools repository. Billing safety tests cover prior dispatches and ambiguous errors, budget exhaustion, concurrent lock ownership, original/partial preservation, DNS preflight, paid-response provenance and SFX validation/reconciliation. No live credentials or provider calls are used by tests.
