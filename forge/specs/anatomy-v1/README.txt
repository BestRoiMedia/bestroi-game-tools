Forge anatomy handoff — native local briefing package

This package defines a proposed math/agent contract for Gemini to implement.
It does not implement an anatomy engine. SPEC.txt is authoritative over the images.
registry.fana is a proposed registry syntax, not an existing Forge engine command.
All subject-specific measurement bindings are UNBOUND. See GEMINI_TASK.txt.

Build/regenerate with native C++20 from this folder:
  mkdir -p .bin
  clang++ -std=c++20 -O2 BuildRegistry.cpp -o .bin/build-registry
  .bin/build-registry .
  clang++ -std=c++20 -O2 Serve.cpp -o .bin/serve
  .bin/serve "$PWD" 8827 --daemon
Open http://127.0.0.1:8827/ or give Gemini the raw /gemini and /spec URLs.
The server serves an explicit read-only document allowlist on loopback only.
It cannot browse arbitrary files or modify the engine. Runtime PID/log are ignored.
To stop YOUR running instance: kill the PID in this folder's .server.pid.
If the port is occupied, inspect it instead of killing an unrelated process.

The registry generator checks unique IDs, grammar-compatible paths, family lookup,
bilateral counterparts and the standard 206-bone blueprint instance count. Those
checks do not validate anatomy measurements, a renderer, animation or likeness.
The generated atlas is inferred guidance, not a numerical normal/depth field.
Imagegen: 2 calls, 1 successful output, 1 blocked; blocked-call billing not returned.
No paid judge/Tripo calls. Prompts and provenance are included.
