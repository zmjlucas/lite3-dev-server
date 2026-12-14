#!/usr/bin/env bash
# Arguments: Python installer source, upload name, checksum, build, dev server options.
set -e
installer=$1
shift
exec 9>"$HOME/lite3-dev-server/.deployment.lock"
flock -n 9 || { echo "Another deployment is in progress." >&2; exit 1; }
exec python3 -B -c "$installer" "$@"
