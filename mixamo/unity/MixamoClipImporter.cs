// Installed by `_tools/mixamo/mixamo.py unity`. Any FBX inside a folder named "Mixamo" imports as a Humanoid
// animation clip, named after the file, with loop and root-motion settings read from that folder's manifest.json
// (written by mixamo.py receive/inspect):
//   loop     = manifest "loopable" or tag "loop"
//   inPlace  = bake root XZ into the pose (the NavMeshAgent moves the creature, not the clip)
//   always   = bake root rotation and height, so clips never spin or sink the character
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

public class MixamoClipImporter : AssetPostprocessor
{
    static bool IsMixamo(string path) => path.Replace('\\', '/').Split('/').Any(p => p == "Mixamo") && path.ToLower().EndsWith(".fbx");

    [System.Serializable] class Entry { public string file; public bool loopable, inPlace; public string[] tags; }

    static Entry Find(string assetPath)
    {
        string dir = Path.GetDirectoryName(assetPath), mf = Path.Combine(dir, "manifest.json");
        var e = new Entry { file = Path.GetFileName(assetPath) };
        if (!File.Exists(mf)) return e;
        // minimal parse: find this file's object in {"clips": {"name.fbx": {...}}}
        string json = File.ReadAllText(mf); int i = json.IndexOf("\"" + e.file + "\"");
        if (i < 0) return e;
        int start = json.IndexOf('{', i), depth = 0, end = start;
        for (; end < json.Length; end++) { if (json[end] == '{') depth++; else if (json[end] == '}' && --depth == 0) break; }
        var parsed = JsonUtility.FromJson<Entry>(json.Substring(start, end - start + 1));
        return parsed ?? e;
    }

    void OnPreprocessModel()
    {
        if (!IsMixamo(assetPath)) return;
        var mi = (ModelImporter)assetImporter;
        mi.animationType = ModelImporterAnimationType.Human;
        mi.avatarSetup = ModelImporterAvatarSetup.CreateFromThisModel;
        mi.importAnimation = true; mi.materialImportMode = ModelImporterMaterialImportMode.None;
        mi.importBlendShapes = false; mi.importCameras = false; mi.importLights = false;
    }

    void OnPreprocessAnimation()
    {
        if (!IsMixamo(assetPath)) return;
        var mi = (ModelImporter)assetImporter;
        var e = Find(assetPath);
        bool loop = e.loopable || (e.tags != null && e.tags.Contains("loop"));
        var clips = mi.defaultClipAnimations;
        foreach (var c in clips)
        {
            c.name = Path.GetFileNameWithoutExtension(assetPath);
            c.loopTime = loop; c.loopPose = loop;
            c.lockRootRotation = true; c.keepOriginalOrientation = true;
            c.lockRootHeightY = true; c.keepOriginalPositionY = true;
            c.lockRootPositionXZ = e.inPlace; c.keepOriginalPositionXZ = true;
        }
        mi.clipAnimations = clips;
    }
}
