# One2track-horloge als runner (proef)

Vraag: komt de positie van een One2track-horloge snel genoeg binnen om iemand zonder telefoon runner te laten zijn?
Dat meten we eerst. Het spel zelf is hiervoor nog niet aangepast.

## Meten

In de VenTrax-map op de server:

```bash
git pull && bash scripts/one2track-test.sh
```

Je typt één keer je One2track-login. Daarna loopt de meting een half uur op de achtergrond, ook als je het venster sluit.
Neem het horloge mee naar buiten. Doe de eerste 10 minuten niets en ververs daarna elke 3 minuten de locatie in de
One2track-app; zo zien we de gewone stand en de live-stand.

| Commando | Wat het doet |
|---|---|
| `bash scripts/one2track-test.sh uitslag` | tussenstand of uitslag |
| `bash scripts/one2track-test.sh stop` | eerder stoppen |
| `bash scripts/one2track-test.sh wis` | login en uitslag van de server verwijderen |

De uitslag bevat tijden en afstanden. Locaties, je login en de naam van het horloge staan er niet in, dus je kunt hem delen.

## Wat het script wel en niet doet

- Het leest alleen. Er gaat niets naar het horloge; aan de site vragen we alleen pagina's op.
- Het draait in een eigen container en kan niet bij `.env`, de database of het lopende spel. Geen build of herstart nodig.
- De login staat in `instance/one2track/login.json`. Alleen root kan dat bestand lezen, maar het is niet versleuteld.
- Het vraagt hooguit eens per 65 seconden iets op. Alleen inloggen gaat, net als in een browser, met een paar pagina's
  achter elkaar. Vraagt One2track om langer te wachten, dan doet het script dat. One2track schreef in mei 2024 dat uitlezen van hun website voorlopig
  mag en vroeg om er meer dan een minuut tussen te laten
  ([bron](https://community.home-assistant.io/t/one2track-integration/686861)). Niet verlagen.

## Voor de volgende stap

Over het horloge:

- Er is geen openbare API. `one2track.py` logt in op www.one2trackgps.com en leest `/users/<account>/devices` als JSON.
- Gewone stand: elke 10 minuten een positie. Live-stand, na verversen: 2 minuten lang elke 20 seconden. Door de afspraak
  hierboven zien wij daar ongeveer één positie per minuut van.
- Volgens de Home Assistant-gebruikers vraagt code `0039` de locatie op en zet `0048` het horloge uit. De codes kunnen per
  model verschillen. De uitslag laat zien welke knoppen de website voor dit horloge heeft. Stuur later alleen de code om
  de locatie op te vragen, nooit een andere.

Over het spel (`app.py`), waarom een horloge-runner eigen regels nodig heeft:

- Aantikken kan alleen met een positie van hooguit 45 seconden oud (`CATCH_GPS_FRESH_SEC`), schieten hooguit 20 seconden
  (`SHOT_GPS_FRESH_SEC`). Dat haalt het horloge meestal niet: laat de hunter de vangst bevestigen.
- Wie 10 minuten niets laat horen, ligt eruit (`STALE_PLAYER_MINUTES`).
- Stappen van 500 meter of meer tussen twee posities tellen niet mee voor de punten.
- Hunters zien een runner standaard eens per 10 minuten (`hunter_interval_sec`). Eén positie per minuut is daarvoor genoeg.
- Een horloge-runner heeft geen scherm: geen zonemelding, missies, lootboxes of offline-knop.
