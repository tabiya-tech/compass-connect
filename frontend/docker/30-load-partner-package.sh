#!/bin/sh
# Serves the public files of the partner package, when one is mounted at $PARTNER_PUBLIC_DIR, under /partner/.
# Writes the list of files to $PARTNER_FILES_LIST for 40-generate-env-js.sh, so that the frontend knows which files the
# package has: a missing file would otherwise be answered with index.html. iac/frontend/partner_files.py does the same
# for the cloud deployment. Only the public/ folder is mounted into this container, never private/.
set -eu

PARTNER_PUBLIC_DIR="${PARTNER_PUBLIC_DIR:-/partner/public}"
HTML_PARTNER_DIR="${HTML_PARTNER_DIR:-/usr/share/nginx/html/partner}"
PARTNER_FILES_LIST="${PARTNER_FILES_LIST:-/tmp/partner-files.json}"

if [ ! -d "$PARTNER_PUBLIC_DIR" ]; then
    echo "No partner package at $PARTNER_PUBLIC_DIR, using the bundled content"
    rm -f "$PARTNER_FILES_LIST"
    exit 0
fi

rm -rf "${HTML_PARTNER_DIR:?}"/*
cp -R "$PARTNER_PUBLIC_DIR"/. "$HTML_PARTNER_DIR"/
(cd "$HTML_PARTNER_DIR" && find . -type f ! -name '.*' | sed 's|^\./||' | sort | jq -R . | jq -s -c .) > "$PARTNER_FILES_LIST"
echo "Loaded the partner package: $(jq length "$PARTNER_FILES_LIST") files"
