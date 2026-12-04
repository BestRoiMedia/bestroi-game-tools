# Shared key loader for every game.  Usage (bash or zsh, from anywhere inside Games/):
#   source ../_tools/keys/load_keys.sh                 # export every NAME=value in Games/api.env
#   LOAD_KEYS_ONLY="OPENAI_API_KEY TRIPO_API_KEY" source ../_tools/keys/load_keys.sh   # just these names
#   GAMES_API_ENV=/path/api.env source ...             # other env file
# Never prints a value. Prints one line to stderr naming how many keys were exported (names only with LOAD_KEYS_VERBOSE=1).
# Also exports PLAY_SA_KEY / ASC_KEY_FILE (paths, not secrets) when those files exist next to api.env.
# Replaces the per-game tools/load_keys.sh copies (Paw Stack, Chess Worlds, Go Commando, Borough, Grimwood Manors,
# Clover Bottom Shooter: fixed list of 6 names; Fly Another Day: `set -a; source api.env`).
_lk_self="${BASH_SOURCE[0]:-${(%):-%x}}"
_lk_games="$(cd "$(dirname "$_lk_self")/../.." && pwd)"
_lk_file="${GAMES_API_ENV:-$_lk_games/api.env}"
if [ ! -f "$_lk_file" ]; then
  echo "load_keys: no env file at $_lk_file" >&2
else
  _lk_n=0; _lk_names=""
  while IFS= read -r _lk_line || [ -n "$_lk_line" ]; do
    case "$_lk_line" in ''|'#'*) continue ;; esac
    _lk_name="${_lk_line%%=*}"
    [ "$_lk_name" = "$_lk_line" ] && continue
    _lk_name="${_lk_name#export }"
    _lk_name="$(printf '%s' "$_lk_name" | tr -d '[:space:]')"
    case "$_lk_name" in ''|*[!A-Za-z0-9_]*|[0-9]*) continue ;; esac
    if [ -n "${LOAD_KEYS_ONLY:-}" ]; then
      case " $LOAD_KEYS_ONLY " in *" $_lk_name "*) ;; *) continue ;; esac
    fi
    _lk_val="${_lk_line#*=}"
    # strip surrounding whitespace and one layer of quotes (same result as the old per-game loader)
    _lk_val="$(printf '%s' "$_lk_val" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/")"
    export "$_lk_name=$_lk_val"
    _lk_n=$((_lk_n + 1)); _lk_names="$_lk_names $_lk_name"
  done < "$_lk_file"
  _lk_p="$(dirname "$_lk_file")/play-service-account.json"
  [ -f "$_lk_p" ] && export PLAY_SA_KEY="${PLAY_SA_KEY:-$_lk_p}"
  _lk_p="$(find "$(dirname "$_lk_file")" -maxdepth 1 -name 'AuthKey_*.p8' 2>/dev/null | head -1)"
  [ -n "$_lk_p" ] && export ASC_KEY_FILE="${ASC_KEY_FILE:-$_lk_p}"
  if [ -n "${LOAD_KEYS_VERBOSE:-}" ]; then echo "load_keys: exported$_lk_names" >&2
  else echo "load_keys: exported $_lk_n keys (values not shown)" >&2; fi
fi
unset _lk_self _lk_games _lk_file _lk_line _lk_name _lk_val _lk_n _lk_names _lk_p
