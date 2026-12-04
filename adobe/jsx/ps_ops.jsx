// Photoshop 2026 ops for the adobe bridge. Run by adobe.py via osascript; never call directly.
// The input is never saved over; the document is closed without saving at the end (also on errors), dialogs off.
#include "common.jsxinc"
var job = parseJob(JOB_PATH);
var prevDlg = app.displayDialogs, prevUnits = app.preferences.rulerUnits;
app.displayDialogs = DialogModes.NO; app.preferences.rulerUnits = Units.PIXELS;
var doc = null;

function pngOpts() { var p = new PNGSaveOptions(); p.compression = 6; p.interlaced = false; return p; }
function savePNG(d, path) { d.saveAs(new File(path), pngOpts(), true, Extension.LOWERCASE); RESULT.outputs.push(path); }
function layersInfo(d) { var a = []; for (var i = 0; i < d.layers.length; i++) a.push({ name: d.layers[i].name, kind: d.layers[i].typename, visible: d.layers[i].visible }); return a; }

var OPS = {
    info: function (o) { RESULT.info.width = doc.width.as("px"); RESULT.info.height = doc.height.as("px"); RESULT.info.layers = layersInfo(doc); RESULT.info.mode = String(doc.mode); },
    gaussian_blur: function (o) { doc.activeLayer.applyGaussianBlur(o.radius || 2); log("gaussian blur " + (o.radius || 2)); },
    add_noise: function (o) { doc.activeLayer.applyAddNoise(o.amount || 3, NoiseDistribution.GAUSSIAN, o.mono !== false); log("noise " + (o.amount || 3)); },
    unsharp: function (o) { doc.activeLayer.applyUnSharpMask(o.amount || 80, o.radius || 1.2, o.threshold || 0); log("unsharp"); },
    median: function (o) { doc.activeLayer.applyMedianNoise(o.radius || 1); log("median " + (o.radius || 1)); },
    resize: function (o) { doc.resizeImage(UnitValue(o.width, "px"), o.height ? UnitValue(o.height, "px") : null, null, ResampleMethod.BICUBIC); log("resize " + o.width); },
    action: function (o) { app.doAction(o.name, o.set); log("action " + o.set + "/" + o.name); },
    select_layer: function (o) { doc.activeLayer = doc.layers.getByName(o.name); log("active layer " + o.name); },
    flatten: function (o) { doc.flatten(); log("flatten"); },
    export_png: function (o) { savePNG(doc, o.path); log("png -> " + o.path); },
    export_layers: function (o) {   // each top-level layer alone -> DIR/<index>_<name>.png
        var vis = [], i, n = doc.layers.length;
        for (i = 0; i < n; i++) vis.push(doc.layers[i].visible);
        for (i = 0; i < n; i++) {
            for (var j = 0; j < n; j++) doc.layers[j].visible = (j === i);
            var nm = doc.layers[i].name.replace(/[^A-Za-z0-9_\-]+/g, "_");
            savePNG(doc, o.dir + "/" + (i < 10 ? "0" : "") + i + "_" + nm + ".png");
        }
        for (i = 0; i < n; i++) doc.layers[i].visible = vis[i];
        log(n + " layers -> " + o.dir);
    }
};

try {
    doc = app.open(new File(job.input));
    RESULT.info.app = app.name + " " + app.version;
    for (var k = 0; k < job.ops.length; k++) {
        var o = job.ops[k];
        if (!OPS[o.op]) throw new Error("unknown op '" + o.op + "'");
        app.activeDocument = doc; OPS[o.op](o);
    }
    RESULT.ok = true;
} catch (e) {
    RESULT.error = String(e) + (e.line ? " (line " + e.line + ")" : "");
} finally {
    try { if (doc) doc.close(SaveOptions.DONOTSAVECHANGES); } catch (e2) {}
    app.displayDialogs = prevDlg; app.preferences.rulerUnits = prevUnits;
    finish();
}
