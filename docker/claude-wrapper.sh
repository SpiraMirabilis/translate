#!/bin/sh
# docker compose exec bypasses the entrypoint. Keep Claude's login app-owned.
set -e
BIN=/data/harnesses/claude
[ -x "$BIN" ] || { echo "Install Claude Code in T9 Settings → Providers first." >&2; exit 1; }
if [ "$(id -u)" = "0" ]; then
    uid=$(stat -c %u "$CLAUDE_CONFIG_DIR")
    gid=$(stat -c %g "$CLAUDE_CONFIG_DIR")
    [ "$uid" != "0" ] || exit 1
    exec setpriv --reuid="$uid" --regid="$gid" --clear-groups env HOME="$CLAUDE_CONFIG_DIR" "$BIN" "$@"
fi
exec "$BIN" "$@"
