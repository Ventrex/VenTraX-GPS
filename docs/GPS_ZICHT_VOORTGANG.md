# GPS automatisch starten en bots in zicht — 20 december 2026

## Fase 1 — P0 GPS
- De game start voortaan direct één echte geolocation-watch, óók bij refresh en als Safari Permissions API `prompt`, `unknown` of zelfs een foutieve `denied` meldt.
- Werkende GPS-watch wordt nooit afgebroken op basis van een permissiequery. Alleen de echte geolocation-fout bepaalt of de browser toegang weigert.
- Een bevestigde fix onthoudt alleen de eerdere activatie sitebreed, zonder coördinaten op te slaan. Nieuwe lobby's starten automatisch als eerder geactiveerd; eerste bezoekers krijgen de bestaande toestemmingsstap.
- Bewuste herstelfunctie en netwerk-locatiefallback behouden; geen automatische promptlus na echte weigering.
- Beide basistemplates en service-worker cacheversie bijgewerkt, zodat ook het in-game-scherm nieuwe tracker-JS gebruikt.
- Browser/OS blijven beslissen over daadwerkelijke toegang en fysieke nauwkeurigheid; een website kan Safari's toestemming niet permanent afdwingen.

## Fase 2 — Bots, kaart en geluid
- Runner-bots binnen 75 meter zijn live zichtbaar voor de betreffende jager; groene rand en korte afstandsstatus in de runnerlijst.
- Alleen met recente fixes, na voorsprong, niet offline/gepauzeerd/gepakt. Geen live-informatie over echte runners, geen opslag van deze zichtlocatie in gedeelde pings.
- Buiten de zichtstraal normale ping uit het ingestelde interval; label "Laatste ping" in plaats van een vermeende actuele positie.
- Bij runner-bots in een actief jagersscherm wordt de status elke 2,5 seconde opgehaald. Verouderde zichtlocaties vervallen ook wanneer een request mislukt.
- Rond uitgesneden kaarticonen, bestaand rond VenTrax-logo voor favicon, Apple-touch-icon, manifest en meldingen; oude maskable fallback behouden.
- Eén subtiele indicator op de bestaande geluidsknop; overlappende geluidspopups uit het spel verwijderd.
- Zicht is een afstandssimulatie, geen echte zichtlijn door gebouwen.
