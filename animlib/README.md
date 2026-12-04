# Purchased animation library tools

Mitch owns animation packs bought on Fab. They are exported from Unreal to FBX and kept in
one place, with a catalog, so that he and any agent can find and use them.

- **Library (Mac):** `Games/_library/animations/` — open `index.html` to browse and search.
- **Library (Windows PC, master copy):** `<PC_ANIM_LIB>\`
- **Catalog:** `catalog.json`, `CATALOG.md` and `README.md` in the library folder.

## Rules

- Use the clips in our games and tools. Retarget, edit and ship them inside a game.
- Do not train AI on them or build AI datasets from them. The listings say
  "Allows usage with AI: No".
- Do not commit or push them. The library is outside every git repository, and
  `_tools/.gitignore` rejects `*.fbx`, `*.uasset` and `*.bvh` as a second guard. Do not copy
  clips into a repository; refer to them by path.

## Find a clip

```sh
python3 Games/_tools/animlib/find.py sword slash
python3 Games/_tools/animlib/find.py reload --pack Rifle_01 --max 40
python3 Games/_tools/animlib/find.py --packs
python3 Games/_tools/animlib/find.py dodge --json      # for agents
```

## Use a clip in Forge

`retarget` reads FBX directly:

```
moving = retarget(my_rig, source: "<GAMES_DIR>/_library/animations/fbx/<pack>/<clip>.fbx")
```

`forge-ultimate fbx-to-glb CLIP.fbx OUT.glb` writes the skeleton and motion as a GLB.

## Refresh the library

1. On the PC, link any new pack's `data\Content\<folder>` from the Epic vault into
   `<PC_MOCAP_ROOT>\VaultExport\Content` (a directory link; nothing is copied or changed).
2. Run `<PC_ANIM_LIB>\scripts\export_all.ps1` (copies of the scripts are in
   `pc/`). It restarts Unreal and skips any clip that hangs.
3. Copy `<PC_ANIM_LIB>\fbx` and `index` to `Games/_library/animations/`.
4. `python3 Games/_tools/animlib/build_catalog.py`

Only third-party packs sold for use in any engine are exported. Epic's own sample content
(Game Animation Sample, mannequins) is licensed for Unreal Engine only and is left out.

## Motion matching index

`forge-ultimate motion-index ../../_library/animations/catalog.json ../../_library/animations/index/motion.fmm`
indexes every humanoid clip for Forge's `motion_match` op (about 3 seconds for the whole library). Rebuild it after
`build_catalog.py`. The index stays in `_library`, outside git, with the clips.
