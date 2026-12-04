// TerrainToolImport.cs - Unity editor glue for _tools/terrain (terrain.py gen / scatter output).
// Drop into any Unity project's Assets/Editor/ folder (or reference it from a package). Built-in, URP and HDRP all work:
// it only uses TerrainData / TerrainLayer / PrefabUtility.
//
// Menu:   Tools > Terrain Tool > Import Terrain Folder...   (pick the terrain.py gen output folder)
// Batch:  Unity -batchmode -quit -projectPath P -executeMethod BestRoi.TerrainTool.TerrainToolImport.Batch
//           -terrainDir DIR [-instances DIR/instances.json] [-prefabRoot Assets/Prefabs] [-out Assets/TerrainTool]
//           [-scene Assets/Scenes/Imported.unity] [-preview /abs/preview.png] [-report /abs/report.json] [-trees oak,hemlock]
//
// What it does:
//  * heightmap.raw (uint16 little-endian, (2^n+1)^2, row 0 = z 0) -> TerrainData heights; size = (world_m, height_m, world_m).
//  * splat_control*.png (RGBA, 4 layers each, north-up) -> alphamaps. TerrainLayers are reused from
//    <out>/Layers/<name>.terrainlayer (or any asset named <name> of type TerrainLayer); otherwise created with a flat
//    colour texture from terrain.json so the result is readable until real textures are assigned.
//  * instances.json -> prefabs: <prefabRoot>/<prefab>.prefab, else any prefab named like the last path part, else a
//    grey placeholder (cube for houses/boxes, cylinder otherwise) named MISSING_<prefab>. Position/rotation are already
//    in Unity space (terrain origin at the Terrain GameObject). Kinds listed in -trees become Terrain tree instances
//    (needs tree prototypes = the prefabs; only for prefabs with LODGroup/simple meshes, as Unity requires).
//  * Writes a JSON report (counts, missing prefabs, heights) and optionally saves the scene and a preview PNG.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace BestRoi.TerrainTool
{
    [Serializable] public class LayerMeta { public string name; public float[] color; public string texture; }
    [Serializable] public class FilesMeta { public string raw; public string png16; public string[] splat_control; public string albedo; }
    [Serializable] public class TerrainMeta
    {
        public string name; public int size; public float world_m; public float height_m; public float cell_m;
        public int splat_resolution; public LayerMeta[] splat_layers; public FilesMeta files;
    }
    [Serializable] public class Instance
    {
        public string kind; public string prefab; public float[] position; public float[] rotation; public float[] scale;
        public float height_m; public float radius_m; public float[] size_m;
    }
    [Serializable] public class InstanceDoc { public Instance[] instances; }
    [Serializable] public class KindCount { public string kind; public int placed; public int placeholders; }
    [Serializable] public class Report
    {
        public string result = "PASS"; public string terrain; public string terrainData; public int heightmapResolution;
        public Vector3 size; public float minHeight01; public float maxHeight01; public int alphamapResolution; public string[] layers; public float[] layerCoverage;
        public int instances; public int placeholders; public int treeInstances; public List<KindCount> kinds = new List<KindCount>();
        public List<string> missingPrefabs = new List<string>(); public List<string> problems = new List<string>();
        public string scene; public string preview;
    }

    public static class TerrainToolImport
    {
        [MenuItem("Tools/Terrain Tool/Import Terrain Folder...")]
        public static void Menu()
        {
            string dir = EditorUtility.OpenFolderPanel("terrain.py gen output folder", "", "");
            if (string.IsNullOrEmpty(dir)) return;
            string inst = Path.Combine(dir, "instances.json");
            var rep = Import(dir, File.Exists(inst) ? inst : null, "Assets/Prefabs", "Assets/TerrainTool", new HashSet<string>());
            Debug.Log("[TerrainTool] " + JsonUtility.ToJson(rep, true));
        }

        public static void Batch()
        {
            var a = Environment.GetCommandLineArgs();
            Func<string, string, string> arg = (k, d) => { int i = Array.IndexOf(a, k); return i >= 0 && i + 1 < a.Length ? a[i + 1] : d; };
            string dir = arg("-terrainDir", null);
            string report = arg("-report", null);
            Report rep;
            try
            {
                if (dir == null) throw new ArgumentException("-terrainDir is required");
                EditorSceneManager.NewScene(NewSceneSetup.DefaultGameObjects, NewSceneMode.Single);
                var trees = new HashSet<string>((arg("-trees", "") ?? "").Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries));
                rep = Import(dir, arg("-instances", null), arg("-prefabRoot", "Assets/Prefabs"), arg("-out", "Assets/TerrainTool"), trees);
                string scene = arg("-scene", null);
                if (scene != null)
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(scene));
                    EditorSceneManager.SaveScene(EditorSceneManager.GetActiveScene(), scene);
                    rep.scene = scene;
                }
                string preview = arg("-preview", null);
                if (preview != null) { RenderPreview(rep, preview); rep.preview = preview; }
            }
            catch (Exception e)
            {
                rep = new Report { result = "ERROR" }; rep.problems.Add(e.ToString());
                Debug.LogError("[TerrainTool] " + e);
            }
            if (report != null) File.WriteAllText(report, JsonUtility.ToJson(rep, true));
            EditorApplication.Exit(rep.result == "ERROR" ? 2 : 0);
        }

        public static Report Import(string dir, string instancesPath, string prefabRoot, string outFolder, HashSet<string> treeKinds)
        {
            var rep = new Report { terrain = dir };
            var meta = JsonUtility.FromJson<TerrainMeta>(File.ReadAllText(Path.Combine(dir, "terrain.json")));
            int n = meta.size;
            if (n < 33 || ((n - 1) & (n - 2)) != 0) throw new Exception("terrain size " + n + " is not 2^n+1");
            EnsureFolder(outFolder); EnsureFolder(outFolder + "/Layers");

            // ---- heights
            byte[] raw = File.ReadAllBytes(Path.Combine(dir, meta.files != null && !string.IsNullOrEmpty(meta.files.raw) ? meta.files.raw : "heightmap.raw"));
            if (raw.Length != n * n * 2) throw new Exception("heightmap.raw has " + raw.Length + " bytes, expected " + (n * n * 2));
            var h = new float[n, n]; float mn = 1, mx = 0;
            for (int y = 0; y < n; y++)
                for (int x = 0; x < n; x++)
                {
                    int i = (y * n + x) * 2;
                    float v = (raw[i] | (raw[i + 1] << 8)) / 65535f;   // little-endian
                    h[y, x] = v; mn = Mathf.Min(mn, v); mx = Mathf.Max(mx, v);
                }
            var td = new TerrainData();
            td.heightmapResolution = n;
            td.size = new Vector3(meta.world_m, meta.height_m, meta.world_m);
            td.SetHeights(0, 0, h);
            rep.heightmapResolution = td.heightmapResolution; rep.size = td.size; rep.minHeight01 = mn; rep.maxHeight01 = mx;

            // ---- layers + alphamaps
            var lm = meta.splat_layers ?? new LayerMeta[0];
            var layers = new TerrainLayer[lm.Length];
            for (int l = 0; l < lm.Length; l++) layers[l] = GetOrCreateLayer(lm[l], dir, outFolder);
            td.terrainLayers = layers;
            rep.layers = lm.Select(x => x.name).ToArray();
            int res = Mathf.ClosestPowerOfTwo(Mathf.Clamp(meta.splat_resolution > 0 ? meta.splat_resolution : n - 1, 16, 4096));
            td.alphamapResolution = res;
            rep.alphamapResolution = td.alphamapResolution;
            if (lm.Length > 0 && meta.files != null && meta.files.splat_control != null)
            {
                var am = new float[res, res, lm.Length];
                for (int c = 0; c < meta.files.splat_control.Length; c++)
                {
                    var tex = new Texture2D(2, 2, TextureFormat.RGBA32, false, true);
                    tex.LoadImage(File.ReadAllBytes(Path.Combine(dir, meta.files.splat_control[c])));   // y = 0 is the bottom row = z 0
                    var px = tex.GetPixels32(); int tw = tex.width, th = tex.height;
                    for (int y = 0; y < res; y++)
                        for (int x = 0; x < res; x++)
                        {
                            var p = px[Mathf.Min(th - 1, y * th / res) * tw + Mathf.Min(tw - 1, x * tw / res)];
                            byte[] ch = { p.r, p.g, p.b, p.a };
                            for (int k = 0; k < 4; k++) { int l = c * 4 + k; if (l < lm.Length) am[y, x, l] = ch[k] / 255f; }
                        }
                    UnityEngine.Object.DestroyImmediate(tex);
                }
                for (int y = 0; y < res; y++)
                    for (int x = 0; x < res; x++)
                    {
                        float s = 0; for (int l = 0; l < lm.Length; l++) s += am[y, x, l];
                        if (s <= 1e-5f) { am[y, x, 0] = 1; continue; }
                        for (int l = 0; l < lm.Length; l++) am[y, x, l] /= s;
                    }
                td.SetAlphamaps(0, 0, am);
                var back = td.GetAlphamaps(0, 0, res, res);            // read back: proves the maps landed
                rep.layerCoverage = new float[lm.Length];
                for (int y = 0; y < res; y++)
                    for (int x = 0; x < res; x++)
                        for (int l = 0; l < lm.Length; l++) rep.layerCoverage[l] += back[y, x, l] / (res * res);
            }
            string tdPath = AssetDatabase.GenerateUniqueAssetPath(outFolder + "/" + (string.IsNullOrEmpty(meta.name) ? "Terrain" : meta.name) + ".asset");
            AssetDatabase.CreateAsset(td, tdPath);
            rep.terrainData = tdPath;
            var go = Terrain.CreateTerrainGameObject(td);
            go.name = "Terrain_" + (meta.name ?? "imported");
            var terrain = go.GetComponent<Terrain>();
            terrain.heightmapPixelError = 4; terrain.basemapDistance = 400;

            // ---- instances
            if (!string.IsNullOrEmpty(instancesPath) && File.Exists(instancesPath))
                PlaceInstances(JsonUtility.FromJson<InstanceDoc>(File.ReadAllText(instancesPath)), go.transform, terrain, prefabRoot, treeKinds, rep);
            AssetDatabase.SaveAssets();
            if (rep.placeholders > 0 && rep.result == "PASS") rep.result = "WARN";
            return rep;
        }

        static TerrainLayer GetOrCreateLayer(LayerMeta m, string dir, string outFolder)
        {
            string p = outFolder + "/Layers/" + m.name + ".terrainlayer";
            var existing = AssetDatabase.LoadAssetAtPath<TerrainLayer>(p);
            if (existing != null) return existing;
            foreach (var guid in AssetDatabase.FindAssets(m.name + " t:TerrainLayer"))
            {
                var tl = AssetDatabase.LoadAssetAtPath<TerrainLayer>(AssetDatabase.GUIDToAssetPath(guid));
                if (tl != null && tl.name == m.name) return tl;
            }
            Texture2D tex = null;
            if (!string.IsNullOrEmpty(m.texture))
                tex = AssetDatabase.LoadAssetAtPath<Texture2D>(m.texture);
            if (tex == null)
            {
                // terrain.json colours are linear (Blender); store them as an sRGB texture
                var c = m.color != null && m.color.Length >= 3 ? new Color(m.color[0], m.color[1], m.color[2]).gamma : Color.gray;
                tex = new Texture2D(4, 4, TextureFormat.RGBA32, false, false) { name = m.name + "_flat" };
                tex.SetPixels(Enumerable.Repeat(c, 16).ToArray()); tex.Apply();
                AssetDatabase.CreateAsset(tex, outFolder + "/Layers/" + m.name + "_flat.asset");
            }
            var layer = new TerrainLayer { diffuseTexture = tex, tileSize = new Vector2(4, 4), name = m.name };
            AssetDatabase.CreateAsset(layer, p);
            return layer;
        }

        static GameObject FindPrefab(string prefabRoot, string prefab, Dictionary<string, GameObject> cache)
        {
            if (cache.TryGetValue(prefab, out var hit)) return hit;
            GameObject go = AssetDatabase.LoadAssetAtPath<GameObject>(prefabRoot.TrimEnd('/') + "/" + prefab + ".prefab");
            if (go == null)
            {
                string leaf = Path.GetFileName(prefab);
                foreach (var guid in AssetDatabase.FindAssets(leaf + " t:Prefab"))
                {
                    var path = AssetDatabase.GUIDToAssetPath(guid);
                    if (Path.GetFileNameWithoutExtension(path) == leaf) { go = AssetDatabase.LoadAssetAtPath<GameObject>(path); break; }
                }
            }
            cache[prefab] = go;
            return go;
        }

        static void PlaceInstances(InstanceDoc doc, Transform terrainRoot, Terrain terrain, string prefabRoot, HashSet<string> treeKinds, Report rep)
        {
            if (doc == null || doc.instances == null) return;
            var root = new GameObject("TerrainInstances").transform;
            root.position = terrainRoot.position;
            var groups = new Dictionary<string, Transform>();
            var cache = new Dictionary<string, GameObject>();
            var counts = new Dictionary<string, KindCount>();
            var protos = new List<TreePrototype>(); var protoIndex = new Dictionary<GameObject, int>();
            var trees = new List<TreeInstance>();
            Vector3 size = terrain.terrainData.size;
            foreach (var it in doc.instances)
            {
                if (it.position == null || it.position.Length < 3) continue;
                if (!counts.TryGetValue(it.kind, out var kc)) { kc = new KindCount { kind = it.kind }; counts[it.kind] = kc; rep.kinds.Add(kc); }
                var pos = new Vector3(it.position[0], it.position[1], it.position[2]);
                var rot = it.rotation != null && it.rotation.Length == 4 ? new Quaternion(it.rotation[0], it.rotation[1], it.rotation[2], it.rotation[3]) : Quaternion.identity;
                var scl = it.scale != null && it.scale.Length == 3 ? new Vector3(it.scale[0], it.scale[1], it.scale[2]) : Vector3.one;
                var prefab = FindPrefab(prefabRoot, it.prefab ?? it.kind, cache);
                if (prefab != null && treeKinds.Contains(it.kind))
                {
                    if (!protoIndex.TryGetValue(prefab, out int pi)) { pi = protos.Count; protos.Add(new TreePrototype { prefab = prefab }); protoIndex[prefab] = pi; }
                    trees.Add(new TreeInstance
                    {
                        prototypeIndex = pi, position = new Vector3(pos.x / size.x, 0, pos.z / size.z),
                        widthScale = scl.x, heightScale = scl.y, rotation = rot.eulerAngles.y * Mathf.Deg2Rad,
                        color = Color.white, lightmapColor = Color.white
                    });
                    kc.placed++; continue;
                }
                if (!groups.TryGetValue(it.kind, out var g)) { g = new GameObject(it.kind).transform; g.SetParent(root, false); groups[it.kind] = g; }
                GameObject inst;
                if (prefab != null)
                {
                    inst = (GameObject)PrefabUtility.InstantiatePrefab(prefab, g);
                    inst.transform.localScale = Vector3.Scale(prefab.transform.localScale, scl);
                }
                else
                {
                    bool box = it.size_m != null && it.size_m.Length == 2;
                    inst = GameObject.CreatePrimitive(box ? PrimitiveType.Cube : PrimitiveType.Cylinder);
                    inst.name = "MISSING_" + (it.prefab ?? it.kind);
                    inst.transform.SetParent(g, false);
                    float hgt = Mathf.Max(0.1f, it.height_m), r = Mathf.Max(0.05f, it.radius_m);
                    // placeholder pivots at the base like the real prefab should
                    var mesh = inst.transform; mesh.localScale = box ? new Vector3(it.size_m[0], hgt, it.size_m[1]) : new Vector3(2 * r, hgt / 2, 2 * r);
                    pos += rot * Vector3.up * (hgt / 2);
                    if (!rep.missingPrefabs.Contains(it.prefab)) rep.missingPrefabs.Add(it.prefab);
                    rep.placeholders++; kc.placeholders++;
                }
                inst.transform.localPosition = pos;
                inst.transform.localRotation = rot;
                kc.placed++; rep.instances++;
            }
            if (trees.Count > 0)
            {
                terrain.terrainData.treePrototypes = protos.ToArray();
                terrain.terrainData.SetTreeInstances(trees.ToArray(), false);
                rep.treeInstances = trees.Count;
            }
        }

        static void RenderPreview(Report rep, string png)
        {
            var size = rep.size;
            var camGo = new GameObject("TerrainToolPreviewCam");
            var cam = camGo.AddComponent<Camera>();
            cam.transform.position = new Vector3(size.x * 0.62f, size.y * 1.1f + size.x * 0.12f, -size.z * 0.15f);
            cam.transform.LookAt(new Vector3(size.x * 0.5f, size.y * 0.2f, size.z * 0.5f));
            cam.fieldOfView = 50; cam.farClipPlane = size.x * 4; cam.clearFlags = CameraClearFlags.Skybox;
            var rt = new RenderTexture(1280, 720, 24);
            cam.targetTexture = rt; cam.Render();
            RenderTexture.active = rt;
            var tex = new Texture2D(1280, 720, TextureFormat.RGB24, false);
            tex.ReadPixels(new Rect(0, 0, 1280, 720), 0, 0); tex.Apply();
            Directory.CreateDirectory(Path.GetDirectoryName(png));
            File.WriteAllBytes(png, tex.EncodeToPNG());
            RenderTexture.active = null; cam.targetTexture = null;
            UnityEngine.Object.DestroyImmediate(rt); UnityEngine.Object.DestroyImmediate(camGo);
        }

        static void EnsureFolder(string assetPath)
        {
            if (AssetDatabase.IsValidFolder(assetPath)) return;
            string parent = Path.GetDirectoryName(assetPath).Replace('\\', '/');
            EnsureFolder(parent);
            AssetDatabase.CreateFolder(parent, Path.GetFileName(assetPath));
        }
    }
}
