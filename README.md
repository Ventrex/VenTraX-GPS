# VenTrax

Real-time GPS buitenspel: Hunters zoeken Runners op een live kaart.

## Snel starten met Docker

```bash
docker-compose up --build
```

Open `http://localhost:5001` in je browser. De eerste persoon die zich registreert wordt automatisch admin.

## Hoe speel je?

1. Admin maakt bij eerste opstart een account aan.
2. Spelers registreren en worden goedgekeurd.
3. Maak een spel aan en deel de 6-letterige code.
4. Iedereen joint, kiest Hunter of Runner en zet GPS aan.
5. De maker start het spel.

## Belangrijke instellingen

- Speelduur en voorsprong voor runners.
- Hunter locatie-update interval.
- Target systeem met duur en cooldown.
- Runner afstand-update interval.
- Offline knop met maximale duur.
- Pauze, speelveld, extra's, classes en lootboxes.

## Thema's, geluiden en teksten (admin)

- **Admin > Geluiden**: maak thema's (bijv. Halloween) en zet per gebeurtenis een of meer geluidjes (start, echte start, einde, lootbox, Hunter in de buurt, buiten de zone, offline, target, ...). Zonder upload speelt een ingebouwd geluid. Het standaardthema bepaalt ook het uiterlijk van de site; de spelmaker kan bij Nieuw Spel een ander thema kiezen.
- **Admin > Pagina's** en **Teksten**: eigen pagina's (`/p/naam`) en teksten op home, menu en handleiding aanpassen zonder code.
- Geüploade geluiden staan in `static/audio/themes` (volume-mount in `docker-compose.yml`).
- Telefoons: geluid instellen, locatie in de lobby controleren en eventueel installeren als app. De browser bepaalt hoe lang de toestemming geldig blijft.

## Bots

- Voeg in de lobby runner- of hunter-bots toe met een eigen moeilijkheid en tempo, onafhankelijk van de spelmoeilijkheid.
- Makkelijk loopt waar mogelijk om; normaal gebruikt loopkosten; moeilijk neemt de kortste route op de begaanbare rasterkaart.
- Tempo: rustig lopen (~3 km/u), wandelen (~5 km/u) of joggen (~8,6 km/u).
- Bots gebruiken openbare paden/terreinen uit OpenStreetMap (Overpass API, optioneel eigen server via `OVERPASS_URL`). Bekende obstakels en verboden gebieden worden gemeden. Kaartdata kan onvolledig zijn; bij ontbrekende data wachten bots.
- Hunter-bots wachten op het einde van de voorsprong, volgen de vangregels en tellen niet mee voor menselijke highscores.

## Speelopties
- **Krimpende zone**: het speelveld wordt in fases kleiner (aanpasbaar); iedereen krijgt vooraf een melding met aftelling en het nieuwe centrum. Standaard is dat verdeeld over het hele spel, met ongeveer 50 m per keer; bij een groot veld worden de stappen groter. `next_shrink()` bepaalt wanneer en hoeveel, ook voor de planning bij Nieuw Spel (`/api/zone_plan`). Kleinste veld is standaard de helft van je veld (`smallest_radius()`). Spelers ver buiten het veld of zonder recente GPS houden de zone niet tegen. Schema en logica in `zone.py`.
- **Missies**: runners halen bonuspunten bij een missiepunt dat steeds verschuift.
- **Verboden gebieden** in het speelveld: cirkels en lijnen (corridor); laat een opening bij een tunnel.
- **Speelvelden delen**: elk spel bewaart zijn veld in "Mijn speelvelden"; delen met een code of link `/new_game?zone=CODE`.
- **Rennen = live zichtbaar**: wie een paar seconden harder gaat dan 10 km/u staat live op de kaart van de tegenstanders (`track_running()`). Uit bij fietsen.
- **Laatste kwart**: vanaf 75% van de speeltijd halveert het locatie-interval van de hunters en het afstand-interval van de runners (`location_clock()`).
- **Directe verbinding** (`/ws/<code>`, `WSHub`): meldingen komen meteen aan; `/state` vertelt hetzelfde bij het verversen (elke 10 s, 2,5 s als er iemand live is), dus een gemist bericht is geen ramp. Stuur nooit geheimen naar iedereen: gebruik `only=` voor één team.
- **Noodknop**: gaat naar alle spelers, via de directe verbinding, `/state` (10 minuten) en een pushmelding.
- **Pakken**: tikken mag als de telefoons volgens de GPS binnen 5 m plus de afwijking van beide telefoons zijn; anders krijgt de runner de vraag of het klopt.
- **Boxen, schuilkelders en missiepunten** liggen op paden en rustige straten, niet in het water (`ground.py`; kaart van OpenStreetMap-bijdragers via OpenFreeMap/OpenMapTiles, Overpass als reserve). Runners zien hun eigen en de algemene boxen, hunters alle boxen. Met lootboxen aan zitten schuilkelders op slot; de sleutel zit in een box.
- **Eerlijke punten**: `compute_multipliers()` geeft hunters en runners elk een eigen multiplier.
- Afbeeldingen voor rollen, moeilijkheid, extra's, stijlen en classes upload je in Admin > Afbeeldingen; lettertypes per thema in Admin > Thema's & geluiden.

## One2track-horloge (proef)
Meet of een One2track-horloge snel genoeg is om als runner mee te doen: `bash scripts/one2track-test.sh`. Uitleg in [docs/ONE2TRACK.md](docs/ONE2TRACK.md).

## Lokaal draaien

```bash
pip install -r requirements.txt
python run.py
```

App draait standaard op `http://localhost:5000`.

## Structuur

```text
VenTrax/
  app.py
  run.py
  templates/
  static/
  instance/
  Dockerfile
  docker-compose.yml
```

Let op: de bestaande SQLite database heet nog `venfaye.db` voor compatibiliteit met eerdere releases. Hernoem die pas bewust met een migratie/backup.
