# VenTrax – speelbare seizoenen en leesbaarheid (19 december 2026)

Basis: main `536c7ca` (kersthotfix #33). Gebruiker wil een speels en stoer GPS-jachtspel voor ca. 10 jaar, zonder jongen/meisje-koppeling aan een rol.

## Fase 1 – wizard
- [x] Alle kaarten: aparte illustratie, ondoorzichtig tekstvak, korte begrijpelijke spelstijltekst, moeilijkheidsbadges onder het beeld.
- [x] CSS-conflict `.fx` (deeltjes en puntenbadges) opgelost. Puntenbadges staan in de normale layout en hebben eigen hoog-contrastkleuren.
- [x] Geluid/animatieknoppen verhuisd naar de wizardkop, geen overlap met Volgende.
- [x] Rolkeuzes bij gasten en teams: afbeelding en tekst gescheiden.
- [x] Elke lootbox/extra-kaart heeft zelfstandige info-knop (geen onbedoelde selectie). Uitleg per rol, exacte mogelijke beloningen en voorwaarden. Modal is mobiel scrollbaar.
- [x] Verboden strook verduidelijkt: bij 12 m breedte is 6 m aan elke kant van de lijn verboden; een gesloten lijn vult geen polygon. Cirkel wel gevuld. Kaartlegenda en veilige openbare paden. Minimale schuifwaarden conform backend.
- [x] 52 eerdere gerichte tests geslaagd; de preview-harnasfout door nieuwe DOM-listener opgelost. Daarna 9 tests incl. daadwerkelijke gerenderde JS-preview, UI-help, gesloten strook en regressies geslaagd.
- [ ] Werkelijke visuele controle op iPhone; browserbinary lokaal ontbreekt.

## Fase 2 – thema's
- [x] Neutrale rolbeelden, eigen artwork per seizoen, kaart-/item-/classdekking, actieve thema's los van site-default, aangepaste uploads behouden.
- [x] Passende originele audio per thema.
- [x] Volledige tests en gefaseerde commits. Zie finale integratieresultaten hieronder.
- [ ] Uitrol en fysieke telefoonacceptatie door eigenaar (Docker rebuild nodig).

## Fase 2A – thema-engine, acht beeldsets, originele audio
- [x] Neutrale zoekradar en renschoen voor rollen en kaartmarkers, één/twee/drie sterren voor moeilijkheid, herkenbare spelstijlkaarten. Kerst behoudt de oorspronkelijke gedetailleerde item-, class- en persona-afbeeldingen; oude ingebouwde rol/mode/difficulty-kaarten worden vernieuwd. Eigen thema-uploads blijven intact; algemene eigen uploads blijven bij Klassiek.
- [x] 16 eigen geïllustreerde WebP-motieven per seizoen en afbeeldingdekking voor alle 47 slots. Verwante extra's en classes delen duidelijke thematische motieven. De art-atlassen zijn verpakt in afzonderlijke ZIP-bestanden met 16 losse WebP's; routes leveren alleen bekende afbeeldingen, geen extractie naar server. Verwijzingen blijven per thema.
- [x] Acht beeldsets gereed: Kerst, Klassiek, Halloween, Pasen, Koningsdag, Oud & Nieuw, Neon, Sinterklaas. Zomer volgt als laatste.
- [x] 8 eigen muziekloops en 88 actie-/sfeerclips (12 audiobestanden per nieuw thema incl. muziek), via reproduceerbare synthscript. De overige events gebruiken bestaande synthesizer; Kerst houdt de eerdere 44 clips. Eigen uploads en mute blijven leidend. Versiecache vernieuwd.
- [x] Bij lootuitleg ook kleine illustraties van de mogelijke beloningen. Vastgesteld dat het bestaande zeldzame schild wel werd opgeslagen maar nooit gecontroleerd; nu beschermt het tegen vangen, sneeuwballen en puntenverlies door digitale vallen, NIET tegen buiten de zone lopen.
- [x] 48 regressietests voor audio/UI/schild, 21 tests voor artwork, preview en HTTP-assets geslaagd; de HTTP Range-test voor ingepakte audio is groen.

## Fase 2B – complete release
- [x] Zomerbeeldset toegevoegd; 9 themapakketten van elk 16 originele illustraties (144 nieuwe beelden). Alle beschikbare seizoenen getest, met eigen thema-audio, bestaande Kerst-art en custom uploads waar van toepassing.
- [x] Admin > Afbeeldingen toont de werkelijk gebruikte themabeelden (ook ingebouwd); verwijderen van een per-thema upload toont de juiste ingebouwde stijl. Algemene upload wordt behouden voor Klassiek en thema's zonder ingebouwd beeld. Regressietest aangepast om dit bewuste nieuwe gedrag te controleren (in plaats van de oude algemene Halloween-fallback).
- [x] Verboden stroken getoond met afgeronde uiteinden conform de afstandsberekening in de server; thuispagina heeft donker leesbaar verloop achter tekst.
- [x] Volledige integratie: **171 Python-tests geslaagd** + Node tracker-lifecycle geslaagd. Daarna **22 gerichte tests** groen inclusief gerenderde JS, alle seizoensassets en admin-beeldfallback. JS-syntax geslaagd. Alle git-blobs gecontroleerd op SHA en remote trees gecontroleerd tegen lokale git tree.
- [ ] Visuele en akoestische praktijktest op iPhone/Android. Chromium-binary ontbreekt lokaal, dus geen echte mobiele screenshot- of audiosessie uitgevoerd.
- [ ] Productie-uitrol: in de repository op Proxmox `git pull` en `docker compose up -d --build`; bestaande database en gebruikersuploads blijven behouden. Ga in Admin naar Thema's & geluiden of selecteer een thema in Nieuw spel.

## Fase 3 – Gaming en Filmavontuur
- [x] Twee extra kiesbare thema's met 32 originele illustraties (in totaal 11 pakketten); neutrale zoekradar en renschoen, afzonderlijke kaartbeelden, lootboxen en power-upmotieven.
- [x] Gaming: helder blauw/lime, arcade-elementen, oorspronkelijke retro synthmuziek. Filmavontuur: goud/donker teal, filmstudio-avontuur en oorspronkelijke filmische koper-, strijker- en fluitklanken. Geen overgenomen game- of filmassets.
- [x] Per thema één muziekloop plus elf actie-/sfeerclips. Inclusief eigen kleuren, lettertypen, achtergrond, logo, animatie, wizard-preview en spel-afhankelijke audio.
- [x] Herstartveilige migratie voegt de ontbrekende thema's éénmalig toe aan een bestaande database zonder de gekozen standaard of aangepaste thema's te overschrijven.
- [x] 17 gerichte tests geslaagd; de tests controleren de 11 art-/audiopakketten, upgrade van bestaande database, behoud van instellingen en de aparte thema's voor site, lobby, gasten en game-audio.
- [ ] Fysieke telefoon- en audiotest na de uitrol; lokaal is geen Chromium-binary beschikbaar.
- [x] Volledige regressie: **173 Python-tests geslaagd** (bestaande deprecatie-waarschuwingen), Node tracker-lifecycle en syntaxcontrole service worker geslaagd. Alle 15 gewijzigde bestanden zijn op Git-blob-SHA gecontroleerd; de remote tree is identiek aan de lokale commit.
