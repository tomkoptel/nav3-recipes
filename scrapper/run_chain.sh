#!/usr/bin/env bash
set -euo pipefail

# Chain: discover manifests with headless browser, then optionally download with ffmpeg via downloader.py
# Legal: Use only where you have rights and permission. This script does not bypass DRM.

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$SCRIPT_DIR/.venv"
PY_BIN="$VENV_DIR/bin/python"

URL=""
REFERER=""
COOKIE=""
LANG_HDR="ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"
OUT_DIR="$SCRIPT_DIR/output"
DOWNLOAD=0
TRANSCODE=0
SNIFF_ONLY=0

usage() {
  cat <<USAGE
Usage: $(basename "$0") --url URL [options]

Options:
  --referer VALUE          Referer header to send (recommended: page or embed origin)
  --cookie VALUE           Cookie header value (e.g., "k=v; k2=v2")
  --lang VALUE             Accept-Language header (default: $LANG_HDR)
  --output-dir PATH        Output directory (default: $OUT_DIR)
  --download               Actually download each discovered manifest (default: dry-run)
  --transcode              Transcode instead of stream-copy in ffmpeg
  --sniff-only             Only discover manifests, do not attempt to download (overrides --download)
  -h, --help               Show this help

Examples:
  $(basename "$0") \
    --url "https://kinogo-go.tv/44549-chuzhoj-zemlja.html" \
    --referer "https://kinogo-go.tv/" \
    --cookie "PHPSESSID=...; _ym_uid=..." \
    --download
USAGE
}

# Parse args
while (( "$#" )); do
  case "$1" in
    --url) URL=${2:-}; shift 2;;
    --referer) REFERER=${2:-}; shift 2;;
    --cookie) COOKIE=${2:-}; shift 2;;
    --lang) LANG_HDR=${2:-}; shift 2;;
    --output-dir) OUT_DIR=${2:-}; shift 2;;
    --download) DOWNLOAD=1; shift;;
    --transcode) TRANSCODE=1; shift;;
    --sniff-only) SNIFF_ONLY=1; shift;;
    -h|--help) usage; exit 0;;
    *) echo "Unknown option: $1" >&2; usage; exit 2;;
  esac
done

if [[ -z "$URL" ]]; then
  echo "--url is required" >&2
  usage
  exit 2
fi

# Ensure venv
if [[ ! -x "$PY_BIN" ]]; then
  echo "Setting up venv..."
  bash "$SCRIPT_DIR/setup.sh" >/dev/null
fi
# shellcheck disable=SC1090
source "$VENV_DIR/bin/activate"

mkdir -p "$OUT_DIR"
SCAN_TXT="$SCRIPT_DIR/last_scan.txt"
MANIFESTS_TXT="$SCRIPT_DIR/last_manifests.txt"

# Build headers
HDR_ARGS=("--header" "Accept-Language: $LANG_HDR")
if [[ -n "$REFERER" ]]; then
  HDR_ARGS+=("--referer" "$REFERER")
fi

COOKIE_ARGS=()
if [[ -n "$COOKIE" ]]; then
  COOKIE_ARGS+=("--cookie" "$COOKIE")
fi

# Discover manifests with headless browser
echo "Discovering manifests from: $URL"
set +e
CMD=(
  "$PY_BIN" "$SCRIPT_DIR/scrape_site.py"
  --url "$URL"
  --use-browser --find-manifests
  "${HDR_ARGS[@]}"
)
if (( ${#COOKIE_ARGS[@]:-0} > 0 )); then
  CMD+=("${COOKIE_ARGS[@]}")
fi
CMD+=(
  --save-html "$SCRIPT_DIR/last_page.html"
  --check-status
)
"${CMD[@]}" > "$SCAN_TXT" 2>&1
DISCOVER_RC=$?
set -e

if [[ $DISCOVER_RC -ne 0 ]]; then
  echo "Discovery failed (exit $DISCOVER_RC). See $SCAN_TXT" >&2
  exit $DISCOVER_RC
fi

# Extract manifest URLs from scan output (strip leading numbering like "  01. ")
awk '
  BEGIN { OFS=""; inlist=0 }
  /^Detected [0-9]+ manifest URL\(s\):/ { inlist=1; next }
  {
    if (inlist) {
      if ($0 ~ /^[[:space:]]*[0-9]+\./) {
        line=$0
        sub(/^[[:space:]]*[0-9]+\.[[:space:]]+/, "", line)
        print line
        next
      } else {
        inlist=0
      }
    }
  }
' "$SCAN_TXT" > "$MANIFESTS_TXT" || true

# Fallback: also scan any plain https URLs on numbered lines
if [[ ! -s "$MANIFESTS_TXT" ]]; then
  awk '
    BEGIN { OFS="" }
    /^[[:space:]]*[0-9]+\.[[:space:]]+https?:\/\// {
      line=$0; sub(/^[[:space:]]*[0-9]+\.[[:space:]]+/, "", line); print line
    }
  ' "$SCAN_TXT" > "$MANIFESTS_TXT" || true
fi

# Trim whitespace and drop empties
if [[ -s "$MANIFESTS_TXT" ]]; then
  awk '{ gsub(/^\s+|\s+$/, ""); if (length($0)>0) print }' "$MANIFESTS_TXT" > "$MANIFESTS_TXT.tmp" && mv "$MANIFESTS_TXT.tmp" "$MANIFESTS_TXT"
fi

if [[ ! -s "$MANIFESTS_TXT" ]]; then
  echo "No manifests found. See $SCAN_TXT and $SCRIPT_DIR/last_page.html for details."
  exit 0
fi

COUNT=$(wc -l < "$MANIFESTS_TXT" | tr -d ' ')
echo "Found $COUNT manifest(s). See $MANIFESTS_TXT"

if [[ $SNIFF_ONLY -eq 1 ]]; then
  echo "Sniff-only mode: not downloading. Manifests saved to $MANIFESTS_TXT"
  exit 0
fi

# Compute Origin header from the page URL's origin (more reliable for embed players)
ORIGIN=$( "$PY_BIN" - "$URL" <<'PY'
import sys
from urllib.parse import urlparse
page = sys.argv[1]
p = urlparse(page)
print(f"{p.scheme}://{p.hostname}" if p.scheme and p.hostname else "")
PY
)

DL_ARGS=( )
if [[ -n "$ORIGIN" ]]; then
  DL_ARGS+=("--header" "Origin: $ORIGIN")
fi
DL_ARGS+=("--header" "Accept-Language: $LANG_HDR")
if [[ -n "$REFERER" ]]; then
  DL_ARGS+=("--referer" "$REFERER")
else
  # Default Referer to the page URL when not provided
  DL_ARGS+=("--referer" "$URL")
fi
if [[ -n "$COOKIE" ]]; then
  DL_ARGS+=("--cookie" "$COOKIE")
fi
if [[ $TRANSCODE -eq 1 ]]; then
  DL_ARGS+=("--transcode")
fi
DL_ARGS+=("--header" "Accept: */*")
DL_ARGS+=("--header" "Sec-Fetch-Site: cross-site")
DL_ARGS+=("--header" "Sec-Fetch-Mode: cors")
DL_ARGS+=("--header" "Sec-Fetch-Dest: empty")

if [[ $DOWNLOAD -ne 1 ]]; then
  echo "Dry-run: showing planned download commands (pass --download to execute):"
  i=1
  while IFS= read -r MURL; do
    OUT_FILE="$OUT_DIR/video_$(printf '%02d' "$i").mp4"
    echo "$PY_BIN $SCRIPT_DIR/downloader.py --url \"$MURL\" --output \"$OUT_FILE\" ${DL_ARGS[*]}"
    i=$((i+1))
  done < "$MANIFESTS_TXT"
  exit 0
fi

# Download each manifest
i=1
while IFS= read -r MURL; do
  OUT_FILE="$OUT_DIR/video_$(printf '%02d' "$i").mp4"
  echo "Downloading ($i/$COUNT) -> $OUT_FILE"
  set +e
  "$PY_BIN" "$SCRIPT_DIR/downloader.py" \
    --url "$MURL" \
    --output "$OUT_FILE" \
    "${DL_ARGS[@]}" \
    2>> "$OUT_DIR/download.log"
  RC=$?
  set -e
  if [[ $RC -ne 0 ]]; then
    echo "Download failed for $MURL (exit $RC). See $OUT_DIR/download.log and $OUT_FILE.log" >&2
  fi
  i=$((i+1))
done < "$MANIFESTS_TXT"

echo "Done. Outputs in: $OUT_DIR (logs: $OUT_DIR/download.log)"
