# imagegen: OpenAI image generation with spending guardrails (AI-facing JSON)

```sh
python3 ../_tools/imagegen/gen_image.py OUT.png "prompt" --size 1536x1024 --purpose "title key art" --budget 6
python3 ../_tools/imagegen/gen_image.py OUT.png "prompt" --ref style.png --ref hero.png [--mask m.png] [--transparent]
python3 ../_tools/imagegen/gen_image.py OUT.png "prompt" --dry-run      # request only: no key, no call, no ledger line
python3 ../_tools/imagegen/gen_image.py usage                           # exact paid calls so far (report after each job)
python3 ../_tools/imagegen/gen_image.py doctor | selftest
python3 ../_tools/imagegen/moodboards.py run art/moodboard/spec.json --dry-run | --max-calls N   # styles x shots
```
- Drop-in for every game's `tools/gen_image.py` (same `OUT PROMPT` + flags). `--ref` -> `/v1/images/edits`, else
  `/v1/images/generations`. `--background opaque|transparent` replaces Block Paw/Word Paws `gen_ref.sh`.
- **Cost rule:** default `--quality medium` (originals defaulted to high: pass `--quality high` on purpose), one image
  per call, every call appended to `art/calls.jsonl` (or `--ledger` / `$GEN_IMAGE_LEDGER`) BEFORE sending (Borough's
  `gen_logged.sh` behaviour), result line after. `--budget N` / `$GEN_IMAGE_BUDGET` refuses once N calls are logged.
- `moodboards.py`: JSON spec (`example` prints one) instead of Borough/Grimwood's hard-coded bash; skips existing
  files; a real run needs `--max-calls` >= the calls it would make.
- Exit 0 PASS, 1 FAIL (API error, budget), 2 bad input. Selftests mock HTTP: zero paid calls.
