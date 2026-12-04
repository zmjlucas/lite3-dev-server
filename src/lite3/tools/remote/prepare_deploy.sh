#!/usr/bin/env bash
set -e
mkdir -p "$HOME/lite3-dev-server"
for path in "$@"; do
    mkdir -p "$HOME/lite3-dev-server/$path"
done
