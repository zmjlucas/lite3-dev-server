#!/usr/bin/env bash
# Arguments: Python service manager source, action and inspection options.
set -e
manager=$1
shift
if [[ "$1" == restart || "$1" == prepare ]]; then
    exec 9>"$HOME/lite3-dev-server/.deployment.lock"
    flock -n 9 || { echo "Another deployment is in progress." >&2; exit 1; }
fi
exec python3 -c "$manager" "$@"
