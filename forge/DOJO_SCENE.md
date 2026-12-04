# Dojo scene adapter

`forge_dojo_adapter` is an optional game adapter. Forge Core and the `.forge`
language remain independent of Dojo's runtime and material IDs.

`writeDojoAssembly` exports native meshes plus part colors, damage strength,
support indices, and optional rigid decorative attachments. Default assemblies
retain the `DOJOSC02` header. Extended materials, flags, or attachments select
`DOJOSC03`; consumers must explicitly support that version.

Both formats are little-endian, using IEEE float32 and fixed-width integers.
The current native Mac writer assumes a little-endian host. File layout:

- Eight ASCII header bytes, then uint32 part count.
- For each part: 19 float32 values: center position (3), local half extents (3),
  color (3), damage strength (1), and identity basis axes (9).
- uint32 material, uint32 rooted flag, uint32 support count, then int32 indices.
- Version 03 only: uint32 flags and int32 parent index (`-1` for none).
- uint32 vertex count, then expanded triangle vertices. Each vertex has twelve
  float32 values: local position, color, normal, UV, material selector.

Flag bit 0 marks decoration without collision; bit 1 requires every listed
support. A parent attachment is independent of the structural support list.
Parent indices are validated for range and cycles before writing.

The game owns these material IDs: 0 timber, 1 paper, 2 tatami, 3 roof,
4 emissive, 5 wet stone, 6 bamboo, 7 foliage, 8 earth, 9 plaster, 10 moss, 11 cloth.
The adapter supplies rest-space planar UVs, timber grain along the longest
axis, visible per-face weathering colors (worn edges, dirt, dust and moss), and averaged normals on bamboo and crease-aware rock surfaces. Sharp stone/slab edges retain their face normals. Material selectors
are `-1-material`; cut faces use selector 7 and fresh-cut wood color.

This format stores a destruction assembly, not a general skeletal character
or interchange scene. Use Forge's generic mesh exporters for interchange.
Run the `dojo_scene_codec` CTest for compatibility and metadata checks.
