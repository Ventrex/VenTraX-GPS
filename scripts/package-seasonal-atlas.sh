#!/usr/bin/env bash
# Package the 16 independently generated artwork tiles from a perfectly regular
# 4×4 image atlas. Use ImageMagick for cropping and WebP export.
set -euo pipefail
cd "$(dirname "$0")/.."
slug="${1:?theme slug}"
src="${2:?source PNG path}"
case "$slug" in klassiek|halloween|pasen|koningsdag|oudennieuw|zomer|sinterklaas|neon|kerst|gaming|film);; *) exit 2;; esac
names=(hunter runner town loot easy medium hard custom classic adventure battlefield stealth survival missions gadgets powerups)
read -r w h < <(magick identify -format '%w %h\n' "$src")
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p static/seasons
for i in "${!names[@]}"; do
  x=$(( i % 4 * w / 4 + 1 )); y=$(( i / 4 * h / 4 + 1 ))
  x2=$(( (i % 4 + 1) * w / 4 - 1 )); y2=$(( (i / 4 + 1) * h / 4 - 1 ))
  magick "$src" -crop "$((x2-x))x$((y2-y))+$x+$y" +repage -resize 310x310! -strip -quality 76 "$tmp/vx-season-$slug-${names[i]}.webp"
done
python - "$tmp" "static/seasons/$slug.zip" <<'PY'
import sys
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED
with ZipFile(sys.argv[2], 'w', compression=ZIP_STORED) as z:
    for asset in sorted(Path(sys.argv[1]).glob('*.webp')):
        z.write(asset, asset.name)
PY
