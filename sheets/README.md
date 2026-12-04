# sheets: cutting and reviewing generated art

```sh
python3 ../_tools/sheets/slice_sheet.py SHEET.png OUT_DIR a,b,c [--size 256] [--tol 36]    # items on a flat bg -> PNGs
python3 ../_tools/sheets/key_colour.py art/_raw/paint/*.png [--key magenta|green|#RRGGBB] [--out-dir DIR]
python3 ../_tools/sheets/contact_sheet.py --out X.png --title T --row "Pets=art/pets/*.png:200" [--checker]
```
- `slice_sheet.py` = Paw Stack/Block Paw `slice_sheet.py` (identical) + JSON output; re-runs with a scipy python.
- `key_colour.py` = Go Commando `key_magenta.py`, any key colour, numpy speed; output verified byte-identical on
  `Go Commando/art/_raw/paint/h_doc.png`.
- `contact_sheet.py`: generic rows-of-thumbnails sheet (the layout of Paw Stack/Chess Worlds `make_contact_sheet.py`;
  their mock-gameplay panels stay game-specific). Use it for side-by-side reviews and moodboards.
