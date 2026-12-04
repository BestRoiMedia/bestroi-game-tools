using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

/// Batch: Unity -batchmode -quit -projectPath SCRATCH -importPackage PKG -executeMethod PackAudit.Run -auditPackage PKG -auditOut OUT.json
/// Reports per-prefab triangle counts, LODGroups, texture sizes and material shaders.
public static class PackAudit
{
    static string Arg(string name)
    {
        var a = System.Environment.GetCommandLineArgs();
        int i = System.Array.IndexOf(a, name);
        return i >= 0 && i + 1 < a.Length ? a[i + 1] : null;
    }

    public static void Run()
    {
        string pkg = Arg("-auditPackage"), outPath = Arg("-auditOut");
        // the package itself is imported by Unity's -importPackage flag before this method runs (ImportPackage() is async)
        var only = new[] { "Assets" };
        var r = new Dictionary<string, object>();
        var prefabs = AssetDatabase.FindAssets("t:Prefab", only).Select(AssetDatabase.GUIDToAssetPath).ToList();
        var rows = new List<string>();
        int withLod = 0; long trisTotal = 0; int maxTris = 0;
        foreach (var p in prefabs)
        {
            var go = AssetDatabase.LoadAssetAtPath<GameObject>(p);
            if (go == null) continue;
            bool lod = go.GetComponentInChildren<LODGroup>(true) != null;
            if (lod) withLod++;
            int tris = 0;
            // with a LODGroup only LOD0 counts (what you see up close)
            var lodGroup = go.GetComponentInChildren<LODGroup>(true);
            IEnumerable<Renderer> rs = lodGroup != null && lodGroup.GetLODs().Length > 0
                ? lodGroup.GetLODs()[0].renderers.Where(x => x != null)
                : go.GetComponentsInChildren<Renderer>(true);
            foreach (var rd in rs)
            {
                // Unity fake-null: never use ?. on components
                Mesh m = null;
                if (rd is SkinnedMeshRenderer s) m = s.sharedMesh;
                else { var mf = rd.GetComponent<MeshFilter>(); if (mf != null) m = mf.sharedMesh; }
                if (m == null) continue;
                for (int i = 0; i < m.subMeshCount; i++) tris += (int)m.GetIndexCount(i) / 3;
            }
            trisTotal += tris; maxTris = Mathf.Max(maxTris, tris);
            rows.Add($"{tris}\t{(lod ? "LOD" : "-")}\t{p}");
        }
        var shaders = new Dictionary<string, int>();
        foreach (var g in AssetDatabase.FindAssets("t:Material", only))
        {
            var m = AssetDatabase.LoadAssetAtPath<Material>(AssetDatabase.GUIDToAssetPath(g));
            string s = m && m.shader ? m.shader.name : "missing";
            shaders[s] = shaders.TryGetValue(s, out int c) ? c + 1 : 1;
        }
        var texSizes = new Dictionary<int, int>(); long texPixels = 0;
        foreach (var g in AssetDatabase.FindAssets("t:Texture2D", only))
        {
            var t = AssetDatabase.LoadAssetAtPath<Texture2D>(AssetDatabase.GUIDToAssetPath(g));
            if (!t) continue;
            int k = Mathf.Max(t.width, t.height);
            texSizes[k] = texSizes.TryGetValue(k, out int c) ? c + 1 : 1; texPixels += (long)t.width * t.height;
        }
        rows.Sort((a, b) => int.Parse(b.Split('\t')[0]).CompareTo(int.Parse(a.Split('\t')[0])));
        string Json(Dictionary<string, int> d) => "{" + string.Join(",", d.OrderByDescending(kv => kv.Value).Select(kv => $"\"{kv.Key.Replace("\"", "'")}\":{kv.Value}")) + "}";
        string Json2(Dictionary<int, int> d) => "{" + string.Join(",", d.OrderByDescending(kv => kv.Key).Select(kv => $"\"{kv.Key}\":{kv.Value}")) + "}";
        string top = string.Join(",", rows.Take(25).Select(x => "\"" + x.Replace("\\", "/").Replace("\"", "'").Replace("\t", " | ") + "\""));
        string json = "{\n" +
            $" \"package\": \"{(pkg ?? "").Replace("\\", "/")}\",\n" +
            $" \"prefabs\": {rows.Count}, \"prefabs_with_lod\": {withLod},\n" +
            $" \"tris_max_prefab\": {maxTris}, \"tris_mean_prefab\": {(rows.Count > 0 ? trisTotal / rows.Count : 0)},\n" +
            $" \"material_shaders\": {Json(shaders)},\n" +
            $" \"texture_sizes\": {Json2(texSizes)}, \"texture_megapixels\": {texPixels / 1000000},\n" +
            $" \"heaviest_prefabs\": [{top}]\n}}";
        File.WriteAllText(outPath ?? "pack_audit.json", json);
        Debug.Log("[PackAudit] wrote " + outPath);
    }
}
