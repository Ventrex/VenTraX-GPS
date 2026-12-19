# Kerstrelease 2026 – voortgang (19 december 2026)

Werkbranch: `release/christmas-2026`, draft PR #32. Main en productie blijven ongewijzigd totdat de eigenaar toestemming geeft. Dit document wordt per fase gecommit; begin een volgende sessie altijd vanaf de actuele branch. Bestaande release (eerder 142 tests groen) bevat QR-gasten, levens, sneeuwballen, basis-kerstassets en lokale rollback zonder token; zie KERST_2026_RELEASE.md.

## Fase 1 – zoneplanning en waarschuwingen
- [x] Dynamische looptijd: minimaal 3 min (instelbaar), langzaamste bekende positie, 4 km/u, 35% omwegmarge en 60 sec veiligheidsbuffer.
- [x] Bekende verboden corridors tellen mee; als geen veilige route binnen de bekende polygonen mogelijk is, uitstellen en opnieuw proberen. Geen routing over openbare wegen; speler moet altijd over veilige paden lopen.
- [x] Aankondiging en daadwerkelijke krimp gescheiden; volgende ronde pas na vorige krimp. Geen late krimp die laatste 5 min aantast.
- [x] Oranje toekomstige grens, countdown, gesproken NL-waarschuwingen via apparaatstem (waar ondersteund); buiten zone direct en elke 10 sec, terugkeer signaal. Tijdelijke eenmalige herstelmarge per krimp bij GPS-onderbreking; nooit in verboden gebied.
- [x] Duplicaat of oudere GPS-fix voert geen nieuwe spelactie of schade uit.
- [x] Gerichte tests: 30 geslaagd (test_zone, test_zone_transition, test_life_bar, test_christmas_release).
- [ ] Fysieke iPhone/Android-test, gesproken waarschuwingen en herstelscenario; echte spoorzone op staging.

## Volgende fasen
## Fase 2 – satellietkaart
- [x] Laatst daadwerkelijk vrijgegeven positie op server bewaren, met GPS-leeftijd (ook offline/pauze/herladen). Geen actuele verborgen positie; lokaas, tracker, glitch en headstart gerespecteerd.
- [x] WebSocket locatie-events bevatten uitsluitend gebruikers-id, geen ruwe coördinaten; state-API autoriseert zicht.
- [x] Hunter auto-fit alle zichtbare runners plus zichzelf, eigen target filtert de kaart en fit; handmatig zoomen/pannen blijft tot reset of targetwisseling.
- [x] Reset voor beide rollen; lichte optionele 2.5D-perspectiefkanteling van echte satellietbeelden, geen 3D-terrein/gebouwen. Interactie of reset brengt kaart terug naar 2D.
- [x] 33 gerichte regressietests geslaagd (hunter-map, catch/items/shelters, life bar, christmas).
- [ ] Visueel testen op smalle schermen (3 runners, 2 hunters, eigen targets, offline, kaartkanteling en reset).

## Resterende fasen
- [ ] Fase 3: GPS-resume + verzending bij acties, kritieke alarmen, realistische browserbeperkingen, Web Push beoordelen.
- [ ] Fase 4: originele stoere cartoon-kerstbeelden (10–12 jaar), kerstige lootboxen/power-ups/missies en geluiden; performant.
- [ ] Fase 5: volledige regressie, test-/deploy-/rollbackplan, expliciete go/no-go. Deadline voor 28 december 2026.
