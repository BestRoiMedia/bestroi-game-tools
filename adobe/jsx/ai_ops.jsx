// Illustrator 2026 ops for the adobe bridge. Run by adobe.py via osascript; never call directly.
// Job: {input, ops: [{op: ...}], close: true}. The input file is never saved over; the document is always closed
// without saving at the end (also on errors), and alerts are suppressed so no dialog is left open.
#include "common.jsxinc"
var job = parseJob(JOB_PATH);
var prevUIL = app.userInteractionLevel;
app.userInteractionLevel = UserInteractionLevel.DONTDISPLAYALERTS;
var doc = null, opened = [];

function allPaths(d) { var out = []; for (var i = 0; i < d.pathItems.length; i++) out.push(d.pathItems[i]); return out; }
function selectAll(d) { d.selection = null; app.executeMenuCommand("selectall"); return d.selection ? d.selection.length : 0; }

function loadBrush(d, name, library) {
    try { return d.brushes.getByName(name); } catch (e) {}
    if (!library) throw new Error("brush '" + name + "' not in the document; pass library: <path to a brush library .ai>");
    var lib = app.open(new File(library)); opened.push(lib);
    var b = lib.brushes.getByName(name);
    var tmp = lib.pathItems.add(); tmp.setEntirePath([[0, 0], [50, 0]]); tmp.stroked = true; tmp.filled = false;
    b.applyTo(tmp);
    app.activeDocument = d;
    var dup = tmp.duplicate(d.layers[0], ElementPlacement.PLACEATEND); dup.remove();   // brush travels with the art
    lib.close(SaveOptions.DONOTSAVECHANGES); opened.pop(); app.activeDocument = d;
    return d.brushes.getByName(name);
}

function offsetXML(dist, joins, miter) {
    return '<LiveEffect name="Adobe Offset Path"><Dict data="R mlim ' + (miter || 4) + ' R ofst ' + dist + ' I jntp ' + (joins === undefined ? 2 : joins) + ' "/></LiveEffect>';
}

var OPS = {
    list_brushes: function (o) { var n = []; for (var i = 0; i < doc.brushes.length; i++) n.push(doc.brushes[i].name); RESULT.info.brushes = n; log(n.length + " brushes"); },
    info: function (o) {
        RESULT.info.pathItems = doc.pathItems.length; RESULT.info.pageItems = doc.pageItems.length;
        RESULT.info.rasterItems = doc.rasterItems.length; RESULT.info.placedItems = doc.placedItems.length;
        RESULT.info.artboard = doc.artboards[0].artboardRect; RESULT.info.layers = doc.layers.length;
    },
    brush: function (o) {   // apply a REAL Illustrator brush (art/calligraphic/bristle) to paths
        var b = loadBrush(doc, o.name, o.library), ps = allPaths(doc), n = 0;
        for (var i = 0; i < ps.length; i++) {
            var p = ps[i];
            if (o.only_stroked && !p.stroked) continue;
            if (o.min_area && Math.abs(p.area) < o.min_area) continue;
            if (o.stroke_width) { p.stroked = true; p.strokeWidth = o.stroke_width; }
            if (o.stroke_color === "fill" && p.filled) { p.stroked = true; p.strokeColor = p.fillColor; }
            else if (o.stroke_color && o.stroke_color.charAt(0) === "#") {
                var c = new RGBColor(), h = o.stroke_color;
                c.red = parseInt(h.substr(1, 2), 16); c.green = parseInt(h.substr(3, 2), 16); c.blue = parseInt(h.substr(5, 2), 16);
                p.stroked = true; p.strokeColor = c;
            }
            b.applyTo(p); n++;
        }
        log("brush '" + o.name + "' on " + n + " paths");
    },
    trace: function (o) {   // Image Trace every raster/placed image, then expand to paths
        var items = [], i;
        for (i = 0; i < doc.rasterItems.length; i++) items.push(doc.rasterItems[i]);
        for (i = 0; i < doc.placedItems.length; i++) items.push(doc.placedItems[i]);
        if (!items.length) throw new Error("trace: no raster/placed image in the document");
        for (i = 0; i < items.length; i++) {
            var t = items[i].trace();
            if (o.preset) t.tracing.tracingOptions.loadFromPreset(o.preset);
            if (o.max_colors) t.tracing.tracingOptions.maxColors = o.max_colors;
            if (o.path_fidelity !== undefined) t.tracing.tracingOptions.pathFidelity = o.path_fidelity;
            if (o.corner_fidelity !== undefined) t.tracing.tracingOptions.cornerFidelity = o.corner_fidelity;
            if (o.noise_fidelity !== undefined) t.tracing.tracingOptions.noiseFidelity = o.noise_fidelity;
            app.redraw();
            if (o.expand !== false) t.tracing.expandTracing();
        }
        log("traced " + items.length + " image(s)" + (o.preset ? " with preset " + o.preset : ""));
    },
    offset: function (o) {   // Offset Path as a live effect on each item, expanded right away (no dialog)
        var xml = offsetXML(o.distance, o.joins, o.miter), n = 0;
        var items = []; for (var i = 0; i < doc.pageItems.length; i++) if (doc.pageItems[i].parent.typename === "Layer") items.push(doc.pageItems[i]);
        for (i = 0; i < items.length; i++) { items[i].applyEffect(xml); n++; }
        selectAll(doc); app.executeMenuCommand("expandStyle"); doc.selection = null;
        log("offset " + o.distance + " on " + n + " top-level items (expanded)");
    },
    outline_stroke: function (o) { selectAll(doc); app.executeMenuCommand("OffsetPath v23"); doc.selection = null; log("outline stroke"); },
    expand_appearance: function (o) { selectAll(doc); app.executeMenuCommand("expandStyle"); doc.selection = null; log("expand appearance"); },
    effect: function (o) {   // any LiveEffect XML (e.g. Roughen, Zig Zag, Pucker & Bloat), then expand
        var items = []; for (var i = 0; i < doc.pageItems.length; i++) if (doc.pageItems[i].parent.typename === "Layer") items.push(doc.pageItems[i]);
        for (i = 0; i < items.length; i++) items[i].applyEffect(o.xml);
        if (o.expand !== false) { selectAll(doc); app.executeMenuCommand("expandStyle"); doc.selection = null; }
        log("effect on " + items.length + " items");
    },
    menu: function (o) { if (o.select_all) selectAll(doc); app.executeMenuCommand(o.command); doc.selection = null; log("menu " + o.command); },
    export_svg: function (o) {
        var e = new ExportOptionsSVG();
        e.embedRasterImages = true; e.fontType = SVGFontType.OUTLINEFONT; e.coordinatePrecision = o.precision || 2;
        e.cssProperties = SVGCSSPropertyLocation.PRESENTATIONATTRIBUTES; e.documentEncoding = SVGDocumentEncoding.UTF8;
        e.preserveEditability = false;
        doc.exportFile(new File(o.path), ExportType.SVG, e); RESULT.outputs.push(o.path); log("svg -> " + o.path);
    },
    export_png: function (o) {
        var e = new ExportOptionsPNG24(); e.antiAliasing = true; e.transparency = o.transparent !== false;
        e.artBoardClipping = true; e.horizontalScale = 100 * (o.scale || 1); e.verticalScale = 100 * (o.scale || 1);
        doc.exportFile(new File(o.path), ExportType.PNG24, e); RESULT.outputs.push(o.path); log("png -> " + o.path);
    },
    save_ai: function (o) {
        var s = new IllustratorSaveOptions(); s.pdfCompatible = true;
        doc.saveAs(new File(o.path), s); RESULT.outputs.push(o.path); log("ai copy -> " + o.path);
    }
};

try {
    doc = app.open(new File(job.input)); opened.push(doc);
    RESULT.info.app = app.name + " " + app.version;
    for (var k = 0; k < job.ops.length; k++) {
        var o = job.ops[k];
        if (!OPS[o.op]) throw new Error("unknown op '" + o.op + "'");
        app.activeDocument = doc;
        OPS[o.op](o);
    }
    RESULT.ok = true;
} catch (e) {
    RESULT.error = String(e) + (e.line ? " (line " + e.line + ")" : "");
} finally {
    for (var j = opened.length - 1; j >= 0; j--) { try { opened[j].close(SaveOptions.DONOTSAVECHANGES); } catch (e2) {} }
    app.userInteractionLevel = prevUIL;
    finish();
}
