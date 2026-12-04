# light2d/light2d.py: lighting + readability checks for 2D painted rooms (AI-facing)

Mitch's lighting rule as checks: glows need a real painted source, lightning stays inside real window openings,
shadow figures only behind windows/doorways, hazards stay distinct from the background (also for colour-blind
players), and the playable route is not too dark to read. Uses the `scene2d/1` and `anchors/1` formats and the
Grimwood adapter from `../anchors` (see its README). One JSON object on stdout; exit 0 PASS/WARN, 1 FAIL, 2 bad input.

```
python3 ../_tools/light2d/light2d.py check --grimwood . --room ROOM_ID --anchors A.anchors.json --out OUT [--only lights,hazards,route]
python3 ../_tools/light2d/light2d.py check --grimwood . --room r01_foyer --bg r01_foyer --anchors A.json --out OUT   # legacy bg with lightning/shadow
python3 ../_tools/light2d/light2d.py check --scene scene.json --anchors A.json --out OUT
python3 ../_tools/light2d/light2d.py doctor | selftest
```
Anchors come from `anchors.py draft-room` + `confirm` on the same painting (`--bg` too for legacy backgrounds).

**Eyes:** `OUT/lights.png` (window/door/light-source anchors, each light outlined green/orange/red, red fill = light
outside its opening, circle = glow centre), `OUT/hazards.png` (each hazard telegraph over the room in normal,
protanopia, deuteranopia and tritanopia with its metrics), `OUT/route_heatmap.png` (blue = background darker than
the threshold; boxes = hero corridor over every standable cell with its median L*).

## Codes
| code | sev | rule |
|---|---|---|
| LIGHT_NO_SOURCE | FAIL | glow centre not on a candle/lantern/lamp/fireplace/window anchor, or on a candle/lantern/lamp/fireplace with no bright painted pixel (99.5th pct relative luminance >= surroundings + 0.10) under it (unlit) |
| LIGHT_SOURCE_DIM | WARN | nothing bright under the glow, but it sits on a window (moonlight) or there are no anchors |
| SOURCE_UNVERIFIED | WARN | no anchors file: only the brightness test ran |
| LIGHTNING_OUTSIDE_WINDOW | FAIL | > 3 % of lightning pixels outside window anchors (fails closed with no windows) |
| SHADOW_FIGURE_NO_OPENING | FAIL | > 5 % of the figure outside window/doorway anchors |
| HAZARD_UNREADABLE | FAIL | telegraph edge contrast < 10 dE AND < 12 % of its pixels far (> 20 dE) from the room's dominant nearby colours |
| HAZARD_LOW_CONTRAST | WARN | same, under 14 dE / 20 % |
| HAZARD_CVD_UNREADABLE | WARN | fail pair met only under a Machado-2009 colour-blind simulation |
| DARK_ROUTE | FAIL / WARN | >= 40 % / >= 15 % of hero corridor boxes on background with median L* < 8 |
| DARK_ROOM_INTENTIONAL | WARN | room flagged `dark` (veil + hero light): reported, not failed |

Thresholds are in `TH` at the top of `light2d.py` and echoed in every report. They were calibrated on the 42
Grimwood Manor 1/Glasshouse rooms against the Android captures (the paintings are deliberately dark: most route
backgrounds sit at L* 8-20 and still read because the hero is brightly coloured). Never loosen them to pass a room;
fix the art/data.

## Verified
- `selftest`: 14 cases on a procedural room: good glow/lightning/shadow clean; planted glow on a blank wall, lightning
  crossing the window frame, shadow on a wall, camouflaged hazard (FAIL), red-on-green hazard (deuteranopia WARN),
  lit route clean, near-black route FAIL, flagged dark room -> DARK_ROOM_INTENTIONAL, no-anchors fail-closed, CLI exit.
- Real data: all 42 rooms (final backgrounds, hazards + route + glow brightness) and legacy backgrounds
  r01_foyer / r15_armoury / r20_chapel for lightning + shadow-figure containment.
- Limits: hazard art for saw/dart/knight is not modelled; telegraph placement is approximate; glows are composited
  with normal alpha (runtime blend mode not modelled); route darkness ignores the hero's own light in dark rooms.
