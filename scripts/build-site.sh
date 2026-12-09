#!/bin/sh
# Build the static distribution site into dist/site/ (or --out DIR).
#
#   sh scripts/build-site.sh [--out DIR]
#   SITE_URL=https://example.test PREVIEW_IMAGE=https://example.test/og.png sh scripts/build-site.sh
#
# SITE_URL       base URL the site is served from (default https://acceptance-optimizer.launchpa.dev)
# PREVIEW_IMAGE  absolute URL of the social preview image; without it the og:image tag is dropped
# SOURCE_DATE_EPOCH  timestamp stored in the archives (default: the last commit's time)
#
# Re-runnable: the output directory is replaced, and the same tree gives the same bytes.
# Publish by uploading the contents of dist/site/ to the site root.
set -eu
exec python3 "$(dirname "$0")/build_site.py" "$@"
