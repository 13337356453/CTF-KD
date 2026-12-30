#!/bin/sh
# Restore a CTF-KD online backup without overwriting the running service or its data.
set -eu
here=$(CDPATH='' cd -P "$(dirname "$0")" && pwd)
if [ "$#" -ne 2 ]; then
    printf '%s\n' 'Usage: sh ROLLBACK.sh BACKUP.sqlite3 NEW_DATA_DIRECTORY' >&2
    exit 2
fi
app="$here/server.py"
if [ ! -f "$app" ]; then
    app="$here/CTF-KD.pyz"
fi
if [ ! -f "$app" ]; then
    printf '%s\n' 'Place ROLLBACK.sh next to server.py or CTF-KD.pyz.' >&2
    exit 2
fi
if [ -z "$1" ] || [ -z "$2" ] || [ ! -f "$1" ] || [ -e "$2/knowledge.sqlite3" ]; then
    printf '%s\n' 'Expected an existing backup and a fresh destination.' >&2
    exit 2
fi
exec "${PYTHON:-python3}" "$app" --data-dir "$2" --restore "$1"
