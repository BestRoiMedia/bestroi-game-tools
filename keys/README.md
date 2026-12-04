# keys: one key loader for every game

Values live only in `Games/api.env` (+ `AuthKey_*.p8`, `play-service-account.json`). These helpers never print them.
Use `../_tools/keys.sh` to see which names exist.

```sh
source ../_tools/keys/load_keys.sh                                   # every NAME=value in Games/api.env
LOAD_KEYS_ONLY="OPENAI_API_KEY" source ../_tools/keys/load_keys.sh   # just these
python3 ../_tools/keys/keyenv.py names | check TRIPO_API_KEY | selftest   # names only, never values
```
- Works in bash and zsh, from any folder (path is relative to this file). Prints one stderr line with the COUNT only.
- Also exports `PLAY_SA_KEY` and `ASC_KEY_FILE` (file paths) when those files exist next to the env file.
- Python: `sys.path.insert(0, "../_tools/keys"); import keyenv; keyenv.load(["MESHY_API_KEY"])`. The shared
  imagegen/models3d tools call this themselves when the variable is not already set.
- Replaces each game's `tools/load_keys.sh` (fixed list of six names) and Fly Another Day's `set -a; source ...`.
