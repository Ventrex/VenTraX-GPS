# Mobiele spelweergave en spelonderdelen — 20 december 2026

## Fase 1 — kaart, menu's en thema-personages
- GPS-tracker, server-locaties en toestemmingslogica niet gewijzigd.
- Kaart bevat compacte bediening; achtergrondgeluid, animaties en schermstatus zijn verplaatst naar Menu > Beeld & geluid.
- Runnerlijst uitklapbaar; leeftijd van de laatst vrijgegeven locatie blijft zichtbaar op de lijst en bij aantikken. Dicht op elkaar liggende runner-markers krijgen een aantalbadge; zo kan de lijst alle runners toegankelijk houden zonder de echte positie te veranderen.
- Spelregels en spelonderdelen in uitklapbare categorieën; presets zijn standaardkeuzes, geen beperking. Alle bestaande invoervelden behouden.
- Kerst: Pakjespiet heet Cadeau-elf, met behoud van persona-ID en bestaande kerstillustratie. Sinterklaas had al een eigen art-/soundpack en krijgt eigen personages.
- Testen: gerichte Python-regressies en mobiele Chromium-controle (geen echte iOS/GPS-hardware of live kaarttegels).

## Fase 2 — thema-afhankelijke foto-opdrachten
- Afzonderlijk in Spelonderdelen > Foto-opdrachten; voorbeelden veranderen met het gekozen spelthema.
- Zes opdrachten per seizoens-/avonturenthema, gewone foto-opdrachten voor Klassiek. Spelers kiezen in Menu > Foto-opdrachten (of Feed), fotograferen en sturen in.
- Spelleider of admin kan goed-/afkeuren. Server controleert spel, rol, thema en aanwezigheid van foto; eenmaal toegekende punten kunnen niet worden herhaald, ook niet via verwijderen en opnieuw uploaden. Afgewezen opdrachten kunnen opnieuw worden ingezonden.
- Geen nieuwe GPS-permissielogica; gebruiken van de native fotokiezer gebeurt alleen bij een bewuste klik. Camera in lobby blijft overslaanbaar, ook als foto-opdrachten actief zijn.
- Locatiedeling standaard uit; opdrachten zijn gericht op openbare voorwerpen, decoraties of afbeeldingen, niet op het fotograferen van onbekende personen.
- De bestaande upload- en exportarchitectuur (waaronder bestaande links naar foto's) is niet herbouwd.

## Verificatie
- 72 gerichte Python-tests geslaagd; 1 bestaande test met lokale kerstafbeeldingen overgeslagen wegens ontbrekende binaire assets in de testcheckout.
- Chromium met gesimuleerde GPS (390×700 en 1024×600): kaart, uitklapbare runnerlijst, instellingen, GPS-hulp, foto-opdrachten, speelveld en spelonderdelen getest; geen JavaScript-fouten. Live satelliettegels/lettertype en een echte iPhone/iPad zijn niet in deze test beschikbaar.
