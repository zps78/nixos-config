# study-rename <plan.tsv> [--go]: move/delete files under /srv/trading from a plan,
# one per line: old<TAB>new, or old<TAB>DELETE (absolute paths).
# Without --go it only checks. With it: ZFS snapshot first, then the changes (as zp),
# and a reverse map (new<TAB>old) next to the plan.
plan=${1:-}; go=${2:-}; root=/srv/trading
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
[ -f "$plan" ] || { echo "usage: sudo study-rename <plan.tsv> [--go]"; exit 1; }
plan=$(realpath "$plan"); bad=0; moves=0; dels=0
inside() { case "$(realpath -m -- "$1")" in "$root"/*) ;; *) echo "OUTSIDE $root: $1"; bad=1 ;; esac; }
while IFS=$'\t' read -r old new || [ -n "$old" ]; do
  if [ -z "$old" ] || [ -z "$new" ]; then echo "BAD LINE: $old"; bad=1; continue; fi
  inside "$old"; [ -e "$old" ] || { echo "MISSING: $old"; bad=1; }
  if [ "$new" = DELETE ]; then dels=$((dels + 1)); continue; fi
  moves=$((moves + 1)); inside "$new"; [ ! -e "$new" ] || { echo "TARGET EXISTS: $new"; bad=1; }
done < "$plan"
dup=$(cut -f2 "$plan" | grep -vx DELETE | sort | uniq -d || true)
[ -z "$dup" ] || { echo "DUPLICATE TARGET: $dup"; bad=1; }
[ $bad = 0 ] || { echo "check failed - nothing changed"; exit 1; }
echo "check ok: $moves moves, $dels deletions"
[ "$go" = --go ] || { echo "(check only - add --go to apply)"; exit 0; }
stamp=$(date +%Y%m%d-%H%M%S); snap="vault/trading@rename-$stamp"; rev="${plan%.tsv}-reverse-$stamp.tsv"
zfs snapshot "$snap"; echo "snapshot: $snap"
while IFS=$'\t' read -r old new || [ -n "$old" ]; do
  if [ "$new" = DELETE ]; then runuser -u zp -- rm -f -- "$old" || echo "FAILED: $old"; continue; fi
  if runuser -u zp -- mkdir -p -- "$(dirname -- "$new")" && runuser -u zp -- mv -n -- "$old" "$new" && [ ! -e "$old" ]
  then printf '%s\t%s\n' "$new" "$old" >> "$rev"; else echo "FAILED: $old"; fi
done < "$plan"
[ ! -e "$rev" ] || chown zp:users "$rev"
echo "done - reverse map: $rev (empty old folders are left for you to remove)"
