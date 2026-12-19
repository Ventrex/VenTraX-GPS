#!/usr/bin/env bash
# Run from the checkout which currently runs production. Brief maintenance window.
set -Eeuo pipefail
umask 077
root="$(pwd -P)"
[[ -f docker-compose.yml && -f .env ]] || { echo "Start in de huidige VenTrax-productiemap." >&2; exit 1; }
stamp="$(date +%Y%m%d-%H%M%S)"
backup="${1:-$(dirname "$root")/ventrax-backups/$stamp}"
mkdir -p "$(dirname "$backup")"
mkdir -m 700 "$backup"
backup="$(cd "$backup" && pwd -P)"
case "$backup/" in "$root/"*) echo "Backup moet buiten de checkout staan."; exit 1;; esac
container="$(docker compose ps -q ventrax)"
[[ -n "$container" ]] || { echo "Geen draaiende ventrax-container."; exit 1; }
project="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$container")"
image="$(docker inspect -f '{{.Image}}' "$container")"
[[ -n "$project" && -n "$image" ]] || exit 1
# Only supports the repository's bind-mounted SQLite deployment.
database="$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$container" | sed -n 's/^DATABASE_URL=//p')"
case "$database" in sqlite:////app/instance/*) ;; *) echo "Andere databaseconfiguratie: maak eerst een databasespecifieke backup."; exit 1;; esac
printf '%s\n' "$project" > "$backup/project.txt"
printf '%s\n' "$root" > "$backup/root.txt"
git rev-parse HEAD > "$backup/commit.txt"
git branch --show-current > "$backup/branch.txt"
cp docker-compose.yml "$backup/compose.original.yml"
cp .env "$backup/production.env"
cp "$(dirname "$0")/rollback-release.sh" "$backup/rollback-release.sh"
tag="ventrax-local:rollback-$stamp"
printf '%s\n' "$tag" > "$backup/image-tag.txt"
docker image tag "$image" "$tag"
docker image save "$tag" | gzip -1 > "$backup/image.tar.gz"
git bundle create "$backup/source.bundle" --all HEAD
git bundle verify "$backup/source.bundle"
# Pause writes before archiving SQLite and its WAL, images, uploads and sounds.
paths=(instance static/uploads static/backgrounds static/qr static/audio static/fonts logs)
existing=()
for path in "${paths[@]}"; do [[ ! -e "$path" ]] || existing+=("$path"); done
[[ -d instance ]] || { echo "Geen lokale instance-map."; exit 1; }
trap 'docker compose start ventrax >/dev/null || echo "LET OP: start productie handmatig."' EXIT
docker compose stop ventrax
tar -czf "$backup/data.tar.gz" "${existing[@]}"
docker compose start ventrax
trap - EXIT
(
  cd "$backup"
  sha256sum image.tar.gz data.tar.gz source.bundle compose.original.yml production.env rollback-release.sh project.txt root.txt image-tag.txt commit.txt branch.txt > SHA256SUMS
  sha256sum -c SHA256SUMS
)
echo "Backup gereed: $backup"
echo "Bewaar de map lokaal en beveiligd (bevat productiegegevens en geheimen)."
