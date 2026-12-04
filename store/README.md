# store: Google Play listing, upload, products, screenshots

```sh
python3 ../_tools/store/check_assets.py design/playstore                    # Play size/aspect/alpha rules
python3 ../_tools/store/shots.py build design/playstore/shots_phone.json   # captioned framed screenshots (phone/tablet)
python3 ../_tools/store/storekit_products.py ios/App/Game.storekit --descriptions desc.json --package com.example.game
python3 ../_tools/store/play_api.py check | listing | upload | products [--dry-run]   # config: design/playstore/store.json
```
- `play_api.py` = Go Commando's helper with the package/paths/contact/release notes moved to `store.json`
  (`example-config`), JSON output and `--dry-run`. Never production, never sends for review, DRAFT releases, new
  `oneTimeProducts` API. Terms, declarations, app creation and review stay Mitch's clicks (CLAUDE.md).
- `shots.py`: the white-bezel caption framing shared by Paw Stack / Sudoku Paws / Word Paws / Block Paw (phone
  1080x1920 and tablet 2560x1440 presets, status-bar blanking, Game Center -> Play Games substitution); reproduces
  Paw Stack's shipped phone shot geometry.
- `check_assets.py` skips `*raw*` screenshot dirs and `_overview`-style review sheets. Feature graphics stay per game
  (each is bespoke art); check them with `check_assets.py`.
