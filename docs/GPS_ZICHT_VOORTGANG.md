# GPS automatisch starten en bots in zicht — 20 december 2026

## Fase 1 — P0 GPS
- De game start voortaan direct één echte geolocation-watch, óók bij refresh en als Safari Permissions API `prompt`, `unknown` of zelfs een foutieve `denied` meldt.
- Werkende GPS-watch wordt nooit afgebroken op basis van een permissiequery. Alleen de echte geolocation-fout bepaalt of de browser toegang weigert.
- Een bevestigde fix onthoudt alleen de eerdere activatie sitebreed, zonder coördinaten op te slaan. Nieuwe lobby's starten automatisch als eerder geactiveerd; eerste bezoekers krijgen de bestaande toestemmingsstap.
- Bewuste herstelfunctie en netwerk-locatiefallback behouden; geen automatische promptlus na echte weigering.
- Beide basistemplates en service-worker cacheversie bijgewerkt, zodat ook het in-game-scherm nieuwe tracker-JS gebruikt.
- Browser/OS blijven beslissen over daadwerkelijke toegang en fysieke nauwkeurigheid; een website kan Safari's toestemming niet permanent afdwingen.
