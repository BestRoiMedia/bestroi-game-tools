# Third-Party Notices

This repository contains original MIT-licensed code by Best ROI Media. Several tools
wrap or integrate with optional third-party tools, runtimes, or APIs installed separately:

1. **Blender** (`GPL-3.0-or-later`) — used externally as a headless CLI for `refstudio/` and `forge/`.
2. **MakeHuman** (`CC0`) & **MPFB 2.0** (`GPL-3.0-or-later`) — downloaded separately by `refstudio/refstudio.py setup` into git-ignored `vendor/`.
3. **Mixamo** — `mixamo/` contains metadata/helper scripts only; Mixamo `.fbx` clips are not redistributed.
4. **Tiled** (`GPL-2.0` / `BSD`) — `tiledjs/` reads/writes Tiled JSON maps.
5. **FMOD Studio** — `fmod/` generates FMOD project/bank automation scripts (proprietary SDK not bundled).
6. **Laigter** (`GPL-3.0`) — `laigter/` wraps Laigter CLI for 2D normal/specular maps.
7. **ComfyUI** (`GPL-3.0`) & **Wan 2.2** — `wan/` and `director/` drive a local/remote ComfyUI server over SSH.
8. **Cloud APIs** — `imagegen/`, `audio/`, `models3d/`, `worldlabs/`, `refsheet/` call OpenAI, ElevenLabs, Tripo, Meshy, and World Labs APIs using user-supplied keys.
