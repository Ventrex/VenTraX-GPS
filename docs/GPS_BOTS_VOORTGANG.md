# GPS, class-uitleg en bots — voortgang 20 december 2026

## Fase 1 — GPS en in-game uitleg
- De daadwerkelijke locatiefix is bewijs voor de lobby; een onbetrouwbare Permissions API (Safari) blokkeert een geldige fix niet meer.
- Binnen een spel/tab wordt alleen het tijdstip van een geslaagde fix onthouden. Geen coördinaten in browseropslag.
- Eén locatie-watch tijdens de eerste aanvraag; geen tweede getCurrentPosition zolang de eerste toestemming/fix wacht. Bij echte weigering: expliciete herstelknop, geen herhaalde automatische toestemming.
- Automatische locatietoegang buiten de lobby alleen bij reeds verleende toestemming. De setup vraagt niet nog eens om locatie. De speelveldkaart vraagt alleen om toestemming na een expliciete klik.
- In-game een vaste, compacte locatiestatus buiten de kaart. Uitleg onder Menu. Laatst bekende kaartpositie is alleen het startpunt voor de kaart, niet een nieuwe GPS-fix.
- Class-uitleg staat tijdelijk in de normale layout en kan dicht. Daarna via Menu → Mijn class & power / Info.
- Serviceworker en scriptversies verhoogd om oude locatiecode niet opnieuw te gebruiken.
- Mock-telefoonregressie en gerenderde JS-syntax getest. Een echte iOS/Safari-test blijft noodzakelijk: tijdelijke browserrechten kunnen bij een paginawissel vervallen, en een wifi-only iPad heeft geen GNSS-ontvanger.

## Fase 2 — bots
- Per groep toegevoegde bots worden moeilijkheid (makkelijk/normaal/moeilijk) en tempo onafhankelijk opgeslagen; bestaande spellen vallen terug op de spelmoeilijkheid.
- Tempo automatisch per niveau: 0,8 / 1,4 / 2,4 m/s, of handmatig kiezen.
- Makkelijk kan via een getoetste omweg lopen en herplant trager. Normaal kiest een route op loopkosten. Moeilijk zoekt de kortste route op de begaanbare rasterkaart en herplant sneller. Bots slaan onbereikbare doelen over.
- Live bots lopen alleen op bekende toegankelijke paden en openbare terreinen; water, gebouwen, private gebieden, spoor en kaartbarrières worden geblokkeerd. Bruggen/tunnels en bekende doorgangen worden meegenomen. Het raster benadert de werkelijke kaart.
- Bij ontbrekende/ongeldige kaartdata blijven bots stilstaan en probeert de server later opnieuw. Het Info-paneel laat zien hoeveel bots op de kaart wachten. Geen vangst door een bekend obstakel.
- Een krimpende zone kan een bot op een ongeldige cel zetten; de server corrigeert deze naar een nabije toegestane cel zonder afstand/punten of vangst.
- Bots toevoegen/verwijderen ververst alleen de lobbyspelers, zodat geen nieuwe navigatie of locatievraag nodig is.

## GPS-nazorg
- Na een echte fix mag een onduidelijke Permissions API-resultaat de tracker niet blokkeren; expliciete weigering blijft leidend.
- Bij een locatie-timeout schakelt een nieuwe poging over op netwerkbenadering (zonder precisiefix te verzinnen); nauwkeurigheid blijft zichtbaar.
- De werkelijke iPad/iPhone en live Overpass-data moeten nog op de productie-site getest worden. De beschikbare lokale Chromium-installatie ontbrak en download werd geblokkeerd, waardoor visuele browser-QA niet mogelijk was.
- Berichten en voortgang blijven in GitHub; dit is geen automatische installatie op Proxmox.
