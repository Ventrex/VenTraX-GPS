# Kerstrelease 2026 – voortgang (19 december 2026)

Oorspronkelijke werkbranch: `release/christmas-2026`, PR #32 gemerged op verzoek van de eigenaar (19 december 2026, merge `fb8a413`). Nieuwe hotfixes op `main`. Dit document wordt per fase gecommit; begin een volgende sessie altijd vanaf de actuele main. Fysieke acceptatie blijft open. Bestaande release (eerder 142 tests groen) bevat QR-gasten, levens, sneeuwballen, basis-kerstassets en lokale rollback zonder token; zie KERST_2026_RELEASE.md.

## Fase 1 – zoneplanning en waarschuwingen
- [x] Dynamische looptijd: minimaal 3 min (instelbaar), langzaamste bekende positie, 4 km/u, 35% omwegmarge en 60 sec veiligheidsbuffer.
- [x] Bekende verboden corridors tellen mee; als geen veilige route binnen de bekende polygonen mogelijk is, uitstellen en opnieuw proberen. Geen routing over openbare wegen; speler moet altijd over veilige paden lopen.
- [x] Aankondiging en daadwerkelijke krimp gescheiden; volgende ronde pas na vorige krimp. Geen late krimp die laatste 5 min aantast.
- [x] Oranje toekomstige grens, countdown, gesproken NL-waarschuwingen via apparaatstem (waar ondersteund); buiten zone direct en elke 10 sec, terugkeer signaal. Tijdelijke eenmalige herstelmarge per krimp bij GPS-onderbreking; nooit in verboden gebied.
- [x] Duplicaat of oudere GPS-fix voert geen nieuwe spelactie of schade uit.
- [x] Gerichte tests: 30 geslaagd (test_zone, test_zone_transition, test_life_bar, test_christmas_release).
- [ ] Fysieke iPhone/Android-test, gesproken waarschuwingen en herstelscenario; echte spoorzone op staging.

## Fase 2 – satellietkaart
- [x] Laatst daadwerkelijk vrijgegeven positie op server bewaren, met GPS-leeftijd (ook offline/pauze/herladen). Geen actuele verborgen positie; lokaas, tracker, glitch en headstart gerespecteerd.
- [x] WebSocket locatie-events bevatten uitsluitend gebruikers-id, geen ruwe coördinaten; state-API autoriseert zicht.
- [x] Hunter auto-fit alle zichtbare runners plus zichzelf, eigen target filtert de kaart en fit; handmatig zoomen/pannen blijft tot reset of targetwisseling.
- [x] Reset voor beide rollen; lichte optionele 2.5D-perspectiefkanteling van echte satellietbeelden, geen 3D-terrein/gebouwen. Interactie of reset brengt kaart terug naar 2D.
- [x] 33 gerichte regressietests geslaagd (hunter-map, catch/items/shelters, life bar, christmas).
- [ ] Visueel testen op smalle schermen (3 runners, 2 hunters, eigen targets, offline, kaartkanteling en reset).

## Fase 3 – GPS-herstel, waarschuwingen en optionele Web Push
- [x] Watcher en wake lock herstellen bij focus, online, pageshow en unlock. Positie/acquisitietijd blijven leidend. Vers geo-fix op spelacties, keepalive en best-effort laatste nieuwe fix bij scherm verbergen. Geen achtergrond-GPS gegarandeerd.
- [x] Lokale waarschuwing op verse GPS tegen laatst bekende zone, ook als serververbinding wegvalt; server beheert schade. Bij onnauwkeurige GPS (>50 m) geen nieuwe zoneschade.
- [x] Web Push opt-in uitsluitend vanuit lobby, indien HTTPS, browserondersteuning en VAPID-configuratie aanwezig zijn. Off-screen/stale spelers krijgen zoneherinneringen; geen GPS-gegevens in notificaties. Op iOS webapp vanaf beginscherm vereist. Push garandeert geen tijdige bezorging of de detectie van een nieuwe grensoverschrijding bij een gesuspendeerde browser.
- [x] Pushabonnementen gevalideerd op bekende pushproviders, privé per spel/deelnemer, verwijderd na einde spel.
- [x] 30 gerichte regressietests geslaagd, plus 4 afzonderlijke tests met Node-syntaxcontrole voor gerenderde hunter-/runner-/lobbypagina's.
- [ ] Staging: VAPID-sleutelpaar genereren en in .env plaatsen, echte Android/iOS-lockscreen push aantonen. Zie https://webkit.org/blog/13878/ en https://developer.mozilla.org/en-US/docs/Web/API/PushManager/permissionState. Indien push niet beschikbaar is: duidelijk melden en scherm aanhouden.

## Fase 4A – kerstillustraties
- [x] Originele game-cartoon voor 10–12 jaar: winterdorplandschap, zes afzonderlijke karakterportretten en tien item-artworks (cadeau dicht/open, schild, bliksem, medkit, kompas, sneeuwbal, missie, tracker, iglo).
- [x] 17 geoptimaliseerde WebP-assets samen ca. 728 KB, transparante iconen; geselecteerd kerstthema bepaalt juiste kaart-, item-, rol- en classbeelden; geen wijzigingen aan andere thema's of aangepaste admin-art.
- [x] Kaartreset en kijkhoek in eigen rij met bediening (geen overlap met batterijknop). Satellietkaart blijft onveranderd.
- [x] 44 relevante thematests en 2 assettests geslaagd. Werkelijke schermlayout op iOS/Android nog open.

## Fase 4B – kerstgeluiden
- [x] 40 originele proceduraal gemaakte winter-MP3-effecten, ca. 544 KB totaal. Sleebellen, sneeuw/wind, cadeau-open, ijs, verschillende successen, alarmsignalen. Alle game-events hebben een passende clip of bestaande fallback; upload door admin blijft voorrang krijgen. Geen bestaande muziek of opgenomen Foley gebruikt.
- [x] Zelfstandig sfeergeluid aan/uit en lage-batterijmodus zonder noodzakelijke waarschuwingen te dempen. Kritieke clips vooraf laden, rest op aanvraag en service-worker cache; globale mute blijft bewust beschikbaar. NL-stem via SpeechSynthesis van telefoon.
- [x] 11 gerichte sound-/asset-/render-regressietests geslaagd. Werkelijke luidspreker-/stiltemodus-/lockscreen-test op telefoons vereist.

## Fase 5 – release-harding en integratietests
- [x] Na serveruitval of onderbroken aankondiging vervalt een bijna verlopen krimp; heraankondiging met voldoende looptijd of behoud van de huidige zone. Herstelmarge alleen binnen de oude veilige zone en bij daadwerkelijk gemiste activatie.
- [x] Zonegrens op de kaart blijft exact gelijk aan de actieve servergeometrie. Pan/pinch/scroll behouden handmatige kaartstand; reset en targetfit houden rekening met mobiele bediening.
- [x] GPS en waarschuwingen blijven functioneren als de kaartbibliotheek niet laadt. Gemiste fase wordt bij terugkeer herkend; pushbezorging blokkeert de spelupdate niet.
- [x] Voorbeeld van gekozen kerstbeelden in de gamewizard; bestaande thema's behouden hun eigen beelden.
- [x] Volledige Python-regressiesuite: **160 geslaagd** (19 december 2026); aanvullende Node lifecycle-test: **geslaagd**. Render-/syntaxcontroles en rollback met gesimuleerde Docker-opdrachten inbegrepen. Geen echte Docker-rollback uitgevoerd.
- [x] Staging-, back-up-, test- en uitrolplan uitgebreid naar T01–T30 in KERST_2026_RELEASE.md; expliciete go/no-go.
- [ ] Fysieke telefoon- en browsertest, echte push, kaartweergave en audio: nog niet uitgevoerd. Browserbinary niet beschikbaar en download geblokkeerd; daadwerkelijke deployment nog niet uitgevoerd.
- [x] Eigenaar heeft uitdrukkelijk gevraagd de release direct naar main te mergen. PR #32 is gemerged.
- [ ] Fysieke kritieke tests en productieacceptatie; deadline vóór 28 december 2026.

**Hervatten:** checkout/pull de branch `main`, lees dit document, volg T01–T30 in KERST_2026_RELEASE.md en fix eventuele afwijkingen in nieuwe commits. Fysieke acceptatie en verificatie op Proxmox staan nog open.


## Hotfix – Kerstthema zichtbaar maken (19 december 2026)
- [x] Kerststijl stond per ongeluk binnen een optioneel lettertypeblok. Gemeenschappelijke CSS staat nu onafhankelijk van geüploade fonts in zowel gewone pagina's als spelschermen.
- [x] De kerstachtergrond wordt zichtbaar boven de body-achtergrond, zodat deze niet achter de ondoorzichtige pagina verdwijnt. Donker thema voor Kerst met rood-goud-groene accenten; rustige modus blijft gerespecteerd.
- [x] Admin > Thema's & geluiden: kiezen geeft onmiddellijk een zichtbaar, request-lokaal voorbeeld. Een duidelijke knop bovenaan activeert het gekozen thema voor de hele site en nieuwe spellen; de status bevestigt de actie. Andere thema's en aangepaste uploads blijven behouden.
- [x] Nieuw spel: live voorbeeld van de gekozen kleuren, achtergrond, rollen, stijlen, classes en extra's. Terugschakelen naar Klassiek herstelt gewone plaatjes/iconen.
- [x] Runtime fallback en databaseherstel voor verouderde kerstinstellingen, ontbrekende achtergronden en art; bestaande geldige uploads niet vervangen. Service-workercache versie verhoogd.
- [x] 44 gerichte tests en volledige suite van 163 tests geslaagd; extra Node-test van de werkelijke gerenderde previewfunctie (Kerst → Klassiek) groen.
- [ ] Fysieke weergave op Proxmox/iPhone/Android nog te controleren; browserbinary niet beschikbaar.

## Hotfix 2 – thema-activering en illustraties (19 december 2026)
- [x] In Admin kan het tikken op de naam van een thema het direct activeren; Bewerk blijft een afzonderlijk voorbeeld. Opslaan én activeren kan ook in één stap.
- [x] Spelthema staat vóór de rolkeuze in stap 1. De preview schakelt nu ook fonts, logo, seizoen-effecten, speelveld, vangmethodes en ontbrekende class-/extra-slots. De gekozen spelthema-ID wordt bij nieuw spel opgeslagen; wisselen van het standaardthema verandert geen spellen met een expliciete keuze.
- [x] Gast- en team-join tonen de sfeer van het spel, niet die van de site. HTML en actuele thema-API mogen niet door oude browser-/CDN-cache worden geserveerd; terugnavigeren naar startpagina herlaadt indien uit bfcache.
- [x] Nieuwe art in dezelfde volvlakkige 3D-cartoonstijl als Halloween integreren; bestaande uploads behouden.
- [ ] Fysieke mobiele browsercontrole (Chromium-binary ontbreekt in deze omgeving). Productie: **git pull alleen is niet voldoende** (Dockerfile kopieert broncode naar image); gebruik daarna `docker compose up -d --build`.
- [x] 41 nieuwe beeldvullende WebP-kaarten (rollen, zes unieke personages, moeilijkheid, spelstijlen, classes, extra's, vangmethodes en speelveld), 16 transparante item-/lootillustraties, nieuw rond kerstlogo en winterdorpsachtergrond. Alle 47 configureerbare beeldslots zijn gedekt; bestaande algemene uploads en eigen thema-uploads blijven bewaard. Nieuwe rolbeelden ook op gast/team-join en lobby, niet enkel de wizard.
- [x] Runtimefallback en eenmalige migratie voor al opgeslagen oude ingebouwde kerstbeelden; bestanden buiten Docker-uploadvolumes.
- [x] Audio vernieuwd: 44 originele stereo-MP3's in `static/sfx/christmas/v2/`: instrumentale score van 49,7 seconden, aparte intro, vier wisselende winterse sfeergeluiden, onderscheidende spelacties, loot, waarschuwingen en afsluiting. Reproduceerbaar via `scripts/build-christmas-audio-v2.py`; zelf gecomponeerde en gesynthetiseerde audio, geen externe opname.
- [x] Versiegebonden cache, zachtere muziek en ambience, custom uploads blijven leidend. Admin kan de ingebouwde clips testen; live wisselen van thema in de wizard stopt oude tracks en ververst ook audio.
- [x] 46 gerichte regressietests geslaagd.
- [ ] Fysieke audioacceptatie (iPhone/Android), inclusief volume, stille modus en muziek-/geluidswissel; live productie niet gewijzigd.
- [x] Definitieve integratiecontrole: alle **166 Python-tests** geslaagd en Node GPS lifecycle-test geslaagd. JavaScript-syntax gecontroleerd; volledige grafische browseracceptatie kon niet worden uitgevoerd doordat Chromium niet geïnstalleerd is. De server-/template-/asset-/theme-API-tests zijn groen.
