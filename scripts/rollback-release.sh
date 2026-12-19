#!/usr/bin/env bash
# No network, GitHub token or image build required.
set -Eeuo pipefail
umask 077
backup="$(cd "${1:?Gebruik: rollback-release.sh BACKUPMAP [--restore-data]}" && pwd -P)"
mode="${2:-}"
[[ -z "$mode" || "$mode" = '--restore-data' ]] || { echo "Onbekende optie $mode"; exit 1; }
(cd "$backup" && sha256sum -c SHA256SUMS)
root="$(cat "$backup/root.txt")"
project="$(cat "$backup/project.txt")"
image="$(cat "$backup/image-tag.txt")"
[[ "$image" =~ ^ventrax-local:rollback-[0-9-]+$ && -d "$root" && -n "$project" ]] || exit 1
cd "$root"
docker image load -i "$backup/image.tar.gz"
# Original source is intentionally not checked out. Run the exact saved image.
# The restored environment is copied to a local, private override file for Compose.
override="$backup/compose.rollback.yml"
envpath="$backup/production.env"
# Quote the path safely as YAML/JSON.
python3 - "$override" "$image" "$envpath" <<'PY'
import json, sys
with open(sys.argv[1], "w") as f:
    json.dump({"services":{"ventrax":{"image":sys.argv[2],"env_file":[sys.argv[3]]}}}, f)
PY
compose=(docker compose --project-directory "$root" --env-file "$envpath" -p "$project" -f "$backup/compose.original.yml" -f "$override")
# A previous release may have more recent games/uploads. Default: preserve them.
if [[ "$mode" = '--restore-data' ]]; then
  checkpoint="$(mktemp -d "$(dirname "$root")/ventrax-pre-restore-XXXXXX")"
  staging="$(mktemp -d "$(dirname "$root")/ventrax-data-XXXXXX")"
  tar -xzf "$backup/data.tar.gz" -C "$staging"
  [[ -d "$staging/instance" ]] || { echo "Ongeldige databasebackup."; exit 1; }
  "${compose[@]}" stop ventrax
  paths=(instance static/uploads static/backgrounds static/qr static/audio static/fonts logs)
  for path in "${paths[@]}"; do
    mkdir -p "$checkpoint/$(dirname "$path")" "$(dirname "$path")"
    [[ ! -e "$path" ]] || mv "$path" "$checkpoint/$path"
    [[ ! -e "$staging/$path" ]] || mv "$staging/$path" "$path"
  done
  echo "De gegevens van vlak voor rollback zijn behouden in: $checkpoint"
fi
"${compose[@]}" up -d --no-build --force-recreate ventrax
"${compose[@]}" ps
echo "Oude image gestart. Controleer login, lobby, database en GPS."
echo "Let op: herhaal niet zomaar docker compose up --build vanuit de nieuwe checkout."
echo "De originele bron staat in $backup/source.bundle, commit $(cat "$backup/commit.txt")."
