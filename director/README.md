# director: from a short script to a finished video

Status: **Testing** (first real scene: Grimwood Manors, Drowned Chapel intro, 2026-11-09).

You write a short script: who is in it, what they say, and what happens. director turns it into a video in five steps.
You can stop after any step, look, change the script, and carry on from there.

| Step | What it does | Costs |
|---|---|---|
| 1. storyboard | Turns the script into a shot list: which picture, how wide, how the camera moves, how long, who speaks. Draws `board.png`. | Free |
| 2. animatic | Still pictures with rough voices (the Mac's own voice until real lines exist), so you can judge the timing before anything slow or paid. | Free |
| 3. shots | Makes each shot. Moving characters come from Wan 2.2 on the desktop PC. Quiet shots are slow camera moves over a still picture. | Free |
| 4. assemble | Puts shots, voices, music, ambience and sound effects together. Makes a preview video with real captions, and builds the same edit as a **DaVinci Resolve project on the desktop** so it can be finished by hand. | Free |
| 5. check | Looks for bad cuts, flashes, black or frozen picture, audio problems, the wrong length and missing captions. Makes a contact sheet of every shot. | Free |

The only paid step is recording voices, and director does not do it by itself: it writes a voice plan and the existing
ElevenLabs helper (`audio/eleven_voice.py`) records it, with its own call log and a hard cap.

## Commands (run from the game folder)

```
P=../_tools/.venv/bin/python; D=../_tools/director/director.py
$P $D storyboard path/to/script.json        # step 1
$P $D animatic   path/to/script.json        # step 2
$P $D voiceplan  path/to/script.json        # writes the voice plan; then record with audio/eleven_voice.py (paid)
$P $D shots      path/to/script.json        # step 3 (add --only s03 to remake one shot, --redo to force it)
$P $D review     path/to/script.json s03 --verdict ok --note "both hands on the camera, face on model"
$P $D assemble   path/to/script.json        # step 4 (add --no-resolve to skip the desktop)
$P $D check      path/to/script.json        # step 5
$P $D run        path/to/script.json --from shots   # several steps in order, starting anywhere
$P $D status     path/to/script.json
$P $D doctor     # tools and the desktop
$P $D selftest   # 17 tests on a tiny made-up scene, no network
```

Every command prints one JSON report: `result` (PASS, WARN or FAIL), `problems` (each with a fix) and `next_actions`.

## What goes in a script

See the docstring at the top of `director.py`, or the working example
`Grimwood Manors/review/story_m5_intro/script.json`. In short:
- `cast`: each character's `look` (the features that must never change), `refs` (approved art), and their stock `voice_id`.
- `beats`: one per shot, with `action`, `characters`, `speaker`, `line` (the caption and the words spoken),
  `delivery` (the same words with ElevenLabs tags such as `[nervous]`), and a `shot` with a `keyframe` picture and a `move`.
- `audio`: music, looping ambience and sound effects placed on shots.

Moves: `still`, `push` (slow move in), `pan`, `wan_i2v` (motion from one picture), `wan_flf` (motion between two
pictures; pins the end so nothing wanders), `wan_control` (follows a rough stick-figure animation, for big moves).

## Rules it follows

- Captions are real text in the video's caption track and in `captions.srt`. Nothing is written into pictures.
- Keeping characters consistent: every visible character's `look` goes into the Wan prompt, and their approved art is
  recorded per shot. Keyframes should come from approved art, or free Qwen (`anim/inkers/comfy_qwen.py`) when a new pose is needed.
- Every Wan shot with a character goes through `wan.py cutout` and then `onion.py frames`. Onion cannot see an extra arm or
  swapped hands, so `check` FAILs a character shot until someone has read its frames up close and recorded `review ... --verdict ok`.
  A shot that is off model gets redone or replaced by a slow camera move over its still. Never ship it.
- One Wan clip is about 5 seconds. Longer shots slow the clip a little (up to 1.45x) and then hold the last frame; `check`
  reports that hold as a planned WARN.
- Heavy work runs on the desktop, one GPU job at a time. Mac-side work runs at low priority.

## Resolve on the desktop

`assemble` copies the media to `<PC_ROOT>\<id>\` on the PC, starts Resolve in the desktop session if it is not
running (an Interactive scheduled task called `DirectorResolve`), and runs a small Python script there that makes a
project with the shots on video track 1, voices, music, ambience and sound effects on audio tracks 1 to 4, and the captions
on a subtitle track. It saves the project, exports a `.drp` copy next to the preview, and reports how many clips landed on
each track. If Resolve is stuck on a dialog the script times out and says so. Re-running replaces the project of the same name.

## Reused tools

`wan/wan.py` (shots and cutouts), `anim/multiplane` (camera maths for moves over stills), `anim/onion.py` (motion check),
`anim/lipsync` (speech timing for captions, and a mouth track per line kept in `assemble/mouth/` for later),
`motioneyes` (flashes), `ears` (audio), `audio/eleven_voice.py` (the paid voices), PySceneDetect (cuts), ffmpeg.
ViMax (HKUDS) gave the shape: script to storyboard to shots, with a step that keeps characters consistent. None of its code
or paid services are used.

## Not done yet

- Mouth movement on talking characters. The lipsync tracks are saved but nothing swaps mouths.
- Shots longer than one Wan clip (chaining clips goes muddy; see `ART_PROCESS.md`).
- Rendering the final video inside Resolve. The preview is made with ffmpeg; Resolve holds the editable version.
