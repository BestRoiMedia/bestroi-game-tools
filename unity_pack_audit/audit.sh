#!/bin/zsh
# Audit Asset Store packages in a throwaway URP project (never the game). AI-facing: writes one JSON per package.
#   ../_tools/unity_pack_audit/audit.sh OUTDIR PKG.unitypackage [PKG2 ...]
# Each package gets a fresh scratch project so reports don't mix. Scratch projects live in OUTDIR/_scratch (deletable).
set -e
U=${UNITY:-/Applications/Unity/Hub/Editor/6000.6.4f1/Unity.app/Contents/MacOS/Unity}
HERE=${0:A:h}
OUT=${1:A}; shift
mkdir -p "$OUT/_scratch"
for PKG in "$@"; do
  N=$(basename "$PKG" .unitypackage | tr ' /&' '___')
  P="$OUT/_scratch/$N"
  rm -rf "$P"; mkdir -p "$P/Assets/Editor" "$P/Packages" "$P/ProjectSettings"
  cp "$HERE/PackAudit.cs" "$HERE/PackThumbs.cs" "$P/Assets/Editor/"
  mkdir -p "$P/Assets/Settings" && cp "$HERE"/urp/* "$P/Assets/Settings/"
  printf '{"dependencies":{"com.unity.render-pipelines.universal":"17.6.0","com.unity.inputsystem":"1.20.0","com.unity.ugui":"2.6.0","com.unity.modules.physics":"1.0.0","com.unity.modules.animation":"1.0.0","com.unity.modules.audio":"1.0.0","com.unity.modules.particlesystem":"1.0.0","com.unity.modules.imageconversion":"1.0.0","com.unity.modules.terrain":"1.0.0","com.unity.modules.ui":"1.0.0","com.unity.modules.jsonserialize":"1.0.0"}}' > "$P/Packages/manifest.json"
  echo "auditing $N ..." >&2
  # two runs: -importPackage finishes after any -executeMethod in the same launch, so import first, audit second
  "$U" -batchmode -quit -projectPath "$P" -importPackage "${PKG:A}" -logFile "$OUT/$N.import.log" || echo "  import exit $? (see $OUT/$N.import.log)" >&2
  "$U" -batchmode -quit -projectPath "$P" -executeMethod PackAudit.Run -auditPackage "${PKG:A}" -auditOut "$OUT/$N.json" -logFile "$OUT/$N.log" || echo "  audit exit $? (see $OUT/$N.log)" >&2
  [ -f "$OUT/$N.json" ] && echo "  -> $OUT/$N.json" >&2
done
