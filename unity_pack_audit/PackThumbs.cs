using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

/// Batch: Unity -batchmode -quit -projectPath SCRATCH -executeMethod PackThumbs.Run
///          -thumbOut DIR [-thumbFilter "House,Wall"] [-thumbMax 120] [-thumbConvert]
/// Renders each matching prefab (3/4 view, neutral light) to DIR/<n>.png plus DIR/index.txt (n <tab> tris <tab> path),
/// so packs can be judged by eye. -thumbConvert first runs URP's Built-in -> URP material converter (old packs).
public static class PackThumbs
{
    static string Arg(string name)
    {
        var a = System.Environment.GetCommandLineArgs();
        int i = System.Array.IndexOf(a, name);
        return i >= 0 && i + 1 < a.Length ? a[i + 1] : null;
    }

    public static void Run()
    {
        string outDir = Arg("-thumbOut") ?? "thumbs";
        var filters = (Arg("-thumbFilter") ?? "").Split(',').Where(s => s.Length > 0).ToArray();
        int max = int.TryParse(Arg("-thumbMax"), out int m) ? m : 120;
        // scratch projects have no pipeline asset: URP materials would render magenta. audit.sh copies urp/*.asset in.
        var urp = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/GameURP.asset");
        if (urp != null) { GraphicsSettings.defaultRenderPipeline = urp; QualitySettings.renderPipeline = urp; }
        else Debug.LogWarning("[PackThumbs] no Assets/Settings/GameURP.asset: URP materials will render magenta");
        if (System.Environment.GetCommandLineArgs().Contains("-thumbConvert")) ConvertMaterials();
        Directory.CreateDirectory(outDir);

        var paths = AssetDatabase.FindAssets("t:Prefab", new[] { "Assets" }).Select(AssetDatabase.GUIDToAssetPath)
            .Where(p => !p.Contains("/Demo") && !p.Contains("Example"))
            .Where(p => filters.Length == 0 || filters.Any(f => p.IndexOf(f, System.StringComparison.OrdinalIgnoreCase) >= 0))
            .OrderBy(p => p).Take(max).ToList();

        var scene = UnityEditor.SceneManagement.EditorSceneManager.NewScene(UnityEditor.SceneManagement.NewSceneSetup.EmptyScene);
        RenderSettings.ambientMode = AmbientMode.Flat; RenderSettings.ambientLight = new Color(0.55f, 0.55f, 0.6f);
        var sun = new GameObject("sun").AddComponent<Light>(); sun.type = LightType.Directional; sun.intensity = 1.2f;
        sun.transform.rotation = Quaternion.Euler(45, -35, 0);
        var cam = new GameObject("cam").AddComponent<Camera>();
        cam.clearFlags = CameraClearFlags.SolidColor; cam.backgroundColor = new Color(0.82f, 0.82f, 0.82f);
        cam.fieldOfView = 30f; cam.nearClipPlane = 0.01f; cam.farClipPlane = 5000f;
        var rt = new RenderTexture(256, 256, 24); cam.targetTexture = rt;
        var tex = new Texture2D(256, 256, TextureFormat.RGB24, false);
        var index = new List<string>();
        int n = 0;
        foreach (var p in paths)
        {
            var asset = AssetDatabase.LoadAssetAtPath<GameObject>(p);
            if (asset == null) continue;
            var go = (GameObject)Object.Instantiate(asset);
            var rs = go.GetComponentsInChildren<Renderer>().Where(r => !(r is ParticleSystemRenderer)).ToArray();
            if (rs.Length == 0) { Object.DestroyImmediate(go); continue; }
            var lod = go.GetComponentInChildren<LODGroup>();
            if (lod != null) lod.ForceLOD(0);
            var b = rs[0].bounds; foreach (var r in rs) b.Encapsulate(r.bounds);
            float dist = b.extents.magnitude / Mathf.Sin(cam.fieldOfView * 0.5f * Mathf.Deg2Rad) * 1.05f;
            cam.transform.position = b.center + new Vector3(1f, 0.7f, -1f).normalized * dist;
            cam.transform.LookAt(b.center);
            cam.Render(); cam.Render();   // warm-up frame: first batch-mode render can have textures not resident
            RenderTexture.active = rt; tex.ReadPixels(new Rect(0, 0, 256, 256), 0, 0); tex.Apply(); RenderTexture.active = null;
            File.WriteAllBytes(Path.Combine(outDir, $"{n:D3}.png"), tex.EncodeToPNG());
            int tris = 0;
            foreach (var r in rs)
            {
                Mesh mesh = null;
                if (r is SkinnedMeshRenderer s) mesh = s.sharedMesh;
                else { var mf = r.GetComponent<MeshFilter>(); if (mf != null) mesh = mf.sharedMesh; }
                if (mesh != null && (lod == null || lod.GetLODs()[0].renderers.Contains(r)))
                    for (int i = 0; i < mesh.subMeshCount; i++) tris += (int)mesh.GetIndexCount(i) / 3;
            }
            index.Add($"{n:D3}\t{tris}\t{b.size.x:F1}x{b.size.y:F1}x{b.size.z:F1}m\t{p}");
            Object.DestroyImmediate(go); n++;
        }
        File.WriteAllLines(Path.Combine(outDir, "index.txt"), index);
        Debug.Log($"[PackThumbs] {n} thumbnails -> {outDir}");
    }

    static void ConvertMaterials()
    {
        // URP's Render Pipeline Converter, Built-in -> URP materials only (no scene/prefab rewrites needed for thumbs).
        var t = System.Type.GetType("UnityEditor.Rendering.Universal.Converters, Unity.RenderPipelines.Universal.Editor");
        var mi = t?.GetMethods().FirstOrDefault(x => x.Name == "RunInBatchMode" && x.GetParameters().Length == 3);
        if (mi == null) { Debug.LogWarning("[PackThumbs] URP converter API not found; skipping conversion"); return; }
        var ps = mi.GetParameters();
        object container = System.Enum.Parse(ps[0].ParameterType, "BuiltInToURP");
        var listType = ps[1].ParameterType; var idType = listType.GetGenericArguments()[0];
        var list = (System.Collections.IList)System.Activator.CreateInstance(listType);
        list.Add(System.Enum.Parse(idType, "Material"));
        object filter = System.Enum.Parse(ps[2].ParameterType, "Inclusive");
        mi.Invoke(null, new[] { container, list, filter });
        AssetDatabase.SaveAssets();
        Debug.Log("[PackThumbs] converted Built-in materials to URP");
    }
}
