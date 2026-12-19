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
- [ ] Neutrale rolbeelden, eigen artwork per seizoen, kaart-/item-/classdekking, actieve thema's los van site-default, aangepaste uploads behouden.
- [ ] Passende originele audio per thema.
- [ ] Volledige tests, commit en merge in main, daarna uitrol door eigenaar met Docker rebuild.

## Fase 2A – thema-engine, acht beeldsets, originele audio
- [x] Neutrale zoekradar en renschoen voor rollen en kaartmarkers, één/twee/drie sterren voor moeilijkheid, herkenbare spelstijlkaarten. Kerst behoudt de oorspronkelijke gedetailleerde item-, class- en persona-afbeeldingen; oude ingebouwde rol/mode/difficulty-kaarten worden vernieuwd. Eigen thema-uploads blijven intact; algemene eigen uploads blijven bij Klassiek.
- [x] 16 eigen geïllustreerde WebP-motieven per seizoen en afbeeldingdekking voor alle 47 slots. Verwante extra's en classes delen duidelijke thematische motieven. De art-atlassen zijn verpakt in afzonderlijke ZIP-bestanden met 16 losse WebP's; routes leveren alleen bekende afbeeldingen, geen extractie naar server. Verwijzingen blijven per thema.
- [x] Acht beeldsets gereed: Kerst, Klassiek, Halloween, Pasen, Koningsdag, Oud & Nieuw, Neon, Sinterklaas. Zomer volgt als laatste.
- [x] 8 eigen muziekloops en 88 actie-/sfeerclips (12 audiobestanden per nieuw thema incl. muziek), via reproduceerbare synthscript. De overige events gebruiken bestaande synthesizer; Kerst houdt de eerdere 44 clips. Eigen uploads en mute blijven leidend. Versiecache vernieuwd.
- [x] Bij lootuitleg ook kleine illustraties van de mogelijke beloningen. Vastgesteld dat het bestaande zeldzame schild wel werd opgeslagen maar nooit gecontroleerd; nu beschermt het tegen vangen, sneeuwballen en puntenverlies door digitale vallen, NIET tegen buiten de zone lopen.
- [x] 48 regressietests voor audio/UI/schild, 21 tests voor artwork, preview en HTTP-assets geslaagd; de HTTP Range-test voor ingepakte audio is groen.
