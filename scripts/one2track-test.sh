#!/usr/bin/env bash
# One2track-proef: is het horloge snel genoeg als runner in VenTrax? Uitleg: docs/ONE2TRACK.md
#
#   bash scripts/one2track-test.sh            inloggen en een half uur meten (op de achtergrond)
#   bash scripts/one2track-test.sh uitslag    tussenstand of uitslag
#   bash scripts/one2track-test.sh stop       eerder stoppen
#   bash scripts/one2track-test.sh wis        login en uitslag verwijderen
#
# Draait in een eigen container, los van het spel: geen herstart of build, en geen toegang tot .env of de database.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
name=ventrax-one2track-test
data="$PWD/instance/one2track"
self="bash scripts/one2track-test.sh"

running() { [[ "$(docker container inspect -f '{{.State.Running}}' "$name" 2>/dev/null)" == true ]]; }

# The image of the running game has Python already; without it Docker fetches the official one.
image() {
  local game
  game="$(docker ps -q --filter label=com.docker.compose.service=ventrax)"
  game="${game%%$'\n'*}"
  if [[ -n "$game" ]]; then docker inspect -f '{{.Image}}' "$game"; else echo python:3.12-slim; fi
}

in_container() {   # docker options... -- arguments for the Python script
  local options=()
  while [[ "$1" != -- ]]; do options+=("$1"); shift; done
  shift
  docker run --rm "${options[@]}" \
    -e PYTHONDONTWRITEBYTECODE=1 -e ONE2TRACK_DATA=/data -e TZ=CET-1CEST,M3.5.0,M10.5.0/3 \
    -v "$PWD/one2track.py:/test/one2track.py:ro" -v "$PWD/scripts/one2track-test.py:/test/scripts/one2track-test.py:ro" \
    -v "$data:/data" -w /test "$(image)" python -u scripts/one2track-test.py "$@"
}

case "${1:-start}" in
  start)
    if running; then echo "Er loopt al een meting. Tussenstand: $self uitslag"; exit 0; fi
    mkdir -p "$data"; chmod 700 "$data"
    in_container -it -- login
    rm -f "$data/uitslag.txt"
    docker rm -f "$name" >/dev/null 2>&1 || true
    in_container -d --name "$name" -- meet >/dev/null
    cat <<UITLEG

De meting loopt een half uur, ook als je dit venster sluit. Neem het horloge mee naar buiten:
  - eerste 10 minuten: niets doen;
  - daarna: elke 3 minuten de locatie verversen in de One2track-app.

Uitslag bekijken (tussendoor mag ook):
  cd $PWD && $self uitslag
UITLEG
    ;;
  uitslag)
    [[ -f "$data/uitslag.txt" ]] || { echo "Nog geen uitslag. Starten: $self"; exit 1; }
    cat "$data/uitslag.txt"
    if ! running && grep -q '^Status: *loopt nog' "$data/uitslag.txt"; then
      echo "Let op: de meting is onderbroken (server herstart?). Opnieuw: $self"
    fi
    ;;
  stop)
    if running; then docker stop "$name" >/dev/null; echo "Gestopt. Uitslag: $self uitslag"; else echo "Er loopt geen meting."; fi
    ;;
  wis)
    docker rm -f "$name" >/dev/null 2>&1 || true
    rm -rf -- "$data"
    echo "One2track-login en uitslag zijn van deze server verwijderd."
    ;;
  *)
    echo "Gebruik: $self [uitslag|stop|wis]"; exit 2
    ;;
esac
