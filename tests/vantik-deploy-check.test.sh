#!/bin/sh
set -eu

repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
script="$repo_root/skills/vantik-prod-verify/scripts/deploy_check.sh"
FIXTURE=$(mktemp -d "${TMPDIR:-/tmp}/vantik-deploy-check.XXXXXX")
export FIXTURE
trap 'rm -rf "$FIXTURE"' EXIT HUP INT TERM

old=1111111111111111111111111111111111111111
new=2222222222222222222222222222222222222222

mkdir "$FIXTURE/bin"
# Each call answers with the next line of "live": a revision, or "down". The last line repeats.
cat > "$FIXTURE/bin/ssh" <<'EOF'
#!/bin/sh
read -r revision < "$FIXTURE/live"
sed 1d "$FIXTURE/live" > "$FIXTURE/rest"
[ ! -s "$FIXTURE/rest" ] || mv "$FIXTURE/rest" "$FIXTURE/live"
[ "$revision" != down ] || exit 1
echo "healthy image $revision"
echo "{\"status\":\"ok\",\"revision\":\"$revision\"}"
EOF
# Answers only the question about the expected commit.
cat > "$FIXTURE/bin/gh" <<'EOF'
#!/bin/sh
case "$*" in *--commit*) cat "$FIXTURE/ci" ;; esac
EOF
# Costs no time, and ends a check that would wait for ever.
cat > "$FIXTURE/bin/sleep" <<'EOF'
#!/bin/sh
echo >> "$FIXTURE/sleeps"
[ "$(wc -l < "$FIXTURE/sleeps")" -lt 6 ] || kill "$PPID"
EOF
chmod +x "$FIXTURE/bin/ssh" "$FIXTURE/bin/gh" "$FIXTURE/bin/sleep"

failed=0
# check <name> <live answers> <CI conclusion> <exit code> <text in the output> <arguments...>
check() {
  name=$1 want=$4 text=$5
  printf '%s\n' $2 > "$FIXTURE/live"
  printf '%s' "$3" > "$FIXTURE/ci"
  : > "$FIXTURE/sleeps"
  shift 5
  got=0
  PATH="$FIXTURE/bin:$PATH" bash "$script" --expect "$new" "$@" > "$FIXTURE/out" 2>&1 || got=$?
  if [ "$got" -eq "$want" ] && grep -q "$text" "$FIXTURE/out"; then
    echo "ok: $name"
  else
    echo "FAIL: $name (exit $got, want $want with \"$text\")" >&2
    failed=1
  fi
}

check "stops waiting when CI failed" "$old" failure 4 "will not be deployed" --wait 45
check "stops waiting when CI was cancelled" "$old" cancelled 4 "will not be deployed" --wait 45
check "waits while CI runs" "$old $old $new" "" 0 MATCH: --wait 45
check "waits while the container is being replaced" "$old down $new" success 0 MATCH: --wait 45
check "reports an unreachable container at once without --wait" down "" 3 "cannot reach"
check "reports an older revision at once without --wait" "$old" success 1 MISMATCH:

exit "$failed"
