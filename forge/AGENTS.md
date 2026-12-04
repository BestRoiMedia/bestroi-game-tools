# Forge

Read ../../AGENTS.md and ../../CLAUDE.md. Forge is a reusable tool in the shared _tools repository.

- User direction: native C++20/23 and GPU, replacing Blender. No Python, Blender, Unreal or Unity execution inside Forge. Metal shading runs on the GPU; thin Objective-C++ files bridge Apple's Metal, image and video APIs behind C++ interfaces.
- `.forge` files are the agent authoring interface. Keep the grammar documented and versioned; deterministic recipes, source diagnostics, units, named sockets, immutable bindings and measurable spatial constraints are central.
- Core geometry and semantic metadata stay generic. Game formats belong in adapter targets. Preserve concepts, purchased/generated source assets, provider dispatches and credit records.
- Cloud generation is explicit. Compilation and inspection do not submit paid jobs. New paid provider stages require the explicit submission budget; ambiguous dispatches must never be resent automatically.
- Tests: CMake/CTest geometry and language pipeline contracts, plus actual Metal inspection/video evidence for renderer or animation changes. Numeric checks do not establish final 3D animation or art approval. Report limitations and paid calls honestly.
- Commit only forge paths and push the shared tool repository; preserve other agents' files.
