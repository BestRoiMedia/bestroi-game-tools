#!/bin/zsh
# Compile + run TerrainToolImport.cs in a throwaway built-in-pipeline Unity project (never a game project).
#   ../_tools/terrain/unity/test_import.sh TERRAIN_DIR [INSTANCES.json] [SCRATCH_DIR]
# Writes SCRATCH/report.json and SCRATCH/preview.png. First run creates the project Library (a few minutes).
set -e
U=${UNITY:-/Applications/Unity/Hub/Editor/6000.6.4f1/Unity.app/Contents/MacOS/Unity}
HERE=${0:A:h}
TDIR=${1:A}; INST=${2:-$TDIR/instances.json}; INST=${INST:A}
S=${3:-/private/tmp/claude-501/terrain/unity_scratch}; S=${S:A}
P=$S/TerrainToolTest
mkdir -p "$P/Assets/Editor" "$P/Packages" "$P/ProjectSettings"
cp "$HERE/TerrainToolImport.cs" "$P/Assets/Editor/"
[ -f "$P/Packages/manifest.json" ] || printf '{"dependencies":{"com.unity.modules.terrain":"1.0.0","com.unity.modules.imageconversion":"1.0.0","com.unity.modules.jsonserialize":"1.0.0","com.unity.modules.physics":"1.0.0","com.unity.modules.ui":"1.0.0"}}' > "$P/Packages/manifest.json"
rm -f "$S/report.json" "$S/preview.png"
"$U" -batchmode -quit -projectPath "$P" -logFile "$S/unity.log" \
  -executeMethod BestRoi.TerrainTool.TerrainToolImport.Batch -terrainDir "$TDIR" -instances "$INST" \
  -scene Assets/Scenes/Imported.unity -preview "$S/preview.png" -report "$S/report.json" || echo "unity exit $?" >&2
grep -E "error CS|warning CS" "$S/unity.log" | sort -u | head -20 >&2 || true
[ -f "$S/report.json" ] && cat "$S/report.json" || { echo '{"result":"ERROR","log":"'$S/unity.log'"}'; exit 1; }
