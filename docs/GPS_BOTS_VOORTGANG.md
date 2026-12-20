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
Nog te implementeren: losse moeilijkheid/tempo, omlooproutes en betere kaartbeperkingen.
