# VenTrax-GPS – Kerstrelease 2026

**Doel:** vóór 28 december live, maar eerst op echte telefoons verifiëren. Gebruik geen lopend spel voor een update. De releasebranch is `release/christmas-2026`.

## 1. Wat is veranderd?

- Kies **Kerst** bij het aanmaken van een spel: nieuwe winterachtergrond, afbeeldingen voor Hunter/Runner, kerstgeluiden, codenamen, originele korte melodieën. Bestaande themabestanden en handmatige instellingen blijven behouden. Klassiek blijft de standaard totdat je Kerst kiest.
- In de lobby: GPS permanent toestaan, geluid testen, optioneel kompas, camera en microfoon toestaan. De maker ziet of de GPS-fix van een deelnemer actueel is. Geen nieuwe permissieaanvragen in de spelweergave; bij intrekking verschijnt een melding met instructies.
- Scherm blijft aan via Screen Wake Lock zolang de speler zichtbaar speelt. GPS wordt gecontroleerd, de verbinding herstelt bij terugkeer en de app toont waarschuwingen bij ontbrekende locaties. Rustige modus beperkt animaties/geluid; GPS blijft actief.
- QR-code: met **Gastspelers toestaan** kan iemand met alleen een naam en rol deelnemen, zonder account, e-mailadres of wachtwoord. De browser bewaart de gastidentiteit gedurende het spel. Een gast die cookies wist of een ander toestel pakt, kan niet automatisch dezelfde identiteit terugkrijgen. Gasten verschijnen niet in het openbare klassement.
- **Levens:** standaard 1, instelbaar van 1–10 per Hunter en Runner. De maker kan vervolgens per deelnemer/teamtelefoon in de lobby afwijken. Levens in het scherm zijn gehele aantallen; de bestaande zone-energiebalk blijft een afzonderlijke meter.
- **Sneeuwballen:** optioneel. Runner richt de bovenkant van zijn telefoon naar een Hunter, staat veilig stil en drukt op de knop. Server controleert de GPS-afstand (max. 50 m), kompasrichting (±30°), GPS-leeftijd (max. 20 s), nauwkeurigheid (max. 35 m), speelveld, pauze en offline-status. De dichtstbijzijnde geldige Hunter verliest één leven. 12 s cooldown, 10 s bescherming tegen herhaalde treffers. Geen camera of wapens nodig. Geen Hunter meer over = Runners winnen.
- Zonepercentage wordt berekend op het werkelijk bespeelbare oppervlak, na aftrek van verboden cirkels en spoorcorridors. De volgende zone ligt binnen de vorige. Als een veilige, haalbare vorm niet mogelijk is, blijft de laatste zone staan; geen onverwachte extreem kleine cirkel.

**Beperkingen:** webapps kunnen op iOS/Android niet garanderen dat GPS doorloopt met een vergrendeld scherm, een andere actieve app of agressieve batterijbesparing. Houd het spel zichtbaar; gebruik een powerbank. Wake Lock is afhankelijk van browser, HTTPS en batterijbeleid. iOS ondersteunt browsertrillingen doorgaans niet, daarom ook hoorbare en zichtbare signalen. Kompas kan door magnetische hoesjes en slechte kalibratie onnauwkeurig zijn. Als de browser geen betrouwbare reeds verleende locatietoegang kan bevestigen, vraagt het actieve spel niet opnieuw om toegang. Sluit geen wegen of spoor over om een sneeuwbal te gooien; speel veilig.

## 2. Staging/testomgeving op Proxmox (geen productiegegevens gebruiken)

Neem de bestaande productiemap en controleer eerst:
```bash
git status --short
git branch --show-current
git rev-parse HEAD
docker compose ps
```

Haal de release op met de huidige bestaande Git-methode. Er is geen nieuw token nodig als je bestaande toegang of publieke anonieme leesrechten werkt. Gebruik een aparte worktree zodat productie niet verandert:
```bash
git fetch origin release/christmas-2026
git worktree add --detach ../ventrax-kerst-test FETCH_HEAD
cd ../ventrax-kerst-test
cp .env.example .env
```

Bewerk de nieuwe `.env`: unieke `SECRET_KEY`, `BASE_URL=https://<jouw-testdomein>`, lege mailgegevens. Gebruik de standaard SQLite-containerlocatie; **geen productie-DB**. Maak een tijdelijke, eigen HTTPS-route in je bestaande proxy. Voor staging andere hostpoort, zonder de productiecompose te wijzigen:
```bash
cat > compose.staging.yml <<'EOF'
services:
  ventrax:
    ports: !override
      - "127.0.0.1:5002:5000"
EOF
docker compose -p ventrax-kerst-test -f docker-compose.yml -f compose.staging.yml up -d --build
docker compose -p ventrax-kerst-test -f docker-compose.yml -f compose.staging.yml logs --tail=80
```
`!override` vereist Docker Compose 2.24.4 of nieuwer. Bij oudere Compose: kopieer `docker-compose.yml` naar `compose.staging.yml`, wijzig uitsluitend 5001 naar 5002 en gebruik alleen dat bestand. Proxy moet de app kunnen bereiken (pas uitsluitend de bind-adresinstelling aan als de proxy op een andere host draait). Zet de staging-URL niet publiek open zonder gepaste toegangsbeperking.

Geautomatiseerde tests (Python 3.12) uitvoeren in de testcheckout:
```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
```

## 3. Praktijktest vóór goedkeuring

Gebruik Safari op iPhone/iPad, Chrome op Android (bij voorkeur een Samsung én andere Android), en desgewenst als geïnstalleerde webapp. Gebruik een veilige testroute zonder spoor, verkeer of privéterreinen.

| ID | Test | Gewenst resultaat | Afgevinkt |
|---|---|---|---|
| T01 | Reguliere login + nieuw spel, Kerst selecteren | Kerstachtergrond, rolplaatjes, spelstart en geluid; overige thema's nog beschikbaar | ☐ |
| T02 | QR scannen op nieuw privévenster zonder account | Naam + rol opgeven, juiste lobby, geen registratie; uitzetten blokkeert gastinschrijving | ☐ |
| T03 | Lobby locatie toestaan, kompas testen, geluid testen | Actuele GPS bij maker; geen Ready zonder actuele GPS | ☐ |
| T04 | Lobby camera/mic weigeren; spel starten | Geen automatische toestemming na lobby; bestanden uploaden blijft mogelijk | ☐ |
| T05 | iOS Safari en Android: 20 min scherm zichtbaar, lopen en stilstaan | Scherm blijft aan indien ondersteund, GPS-updates, positie op kaart, geen dubbele punten of vastloper | ☐ |
| T06 | App 30 s verlaten, scherm vergrendelen, heropenen | Terugkeer herstelt GPS en status zonder popup; achtergrondverlies is toegestaan | ☐ |
| T07 | WiFi naar mobiel netwerk, vliegtuigmodus 30 s en daarna uit | Melding bij verouderde GPS; herstel zonder opnieuw inloggen of toestemming | ☐ |
| T08 | Locatietoegang intrekken tijdens spel en via instellingen herstellen | Zichtbare instructie, geen systeemvraag vanuit spel; herstelt na terugkeer | ☐ |
| T09 | Android trilling en geluid; iOS geluid en visueel signaal | Intro, countdown, tussentijdse signalen, verlies van leven en einde; rustige modus werkt | ☐ |
| T10 | Hunter 3 levens, Runner 2, één lobbyspeler afwijkend instellen | Iedereen ziet eigen juiste maximum; één geldige sneeuwbal / tag verwijdert één leven, geen onmiddellijke uitschakeling | ☐ |
| T11 | Sneeuwbal op 20 m en 45 m, juiste richting | Bij goede GPS/kompas raakt slechts één Hunter, één leven eraf | ☐ |
| T12 | 60 m, verkeerde richting, oude GPS, pauze, dubbele klik | Missen of geblokkeerd; cooldown aanwezig; geen dubbele aftrek | ☐ |
| T13 | Laatste leven Hunter op | Hunter uit, bij laatste Hunter einde spel met Runners als winnaars | ☐ |
| T14 | Importeer daadwerkelijk spoorveld, plan 30% verkleining | Ongeveer 70% van eerdere toegestane oppervlakte blijft over; spoor blijft verboden; veilige centrumpositie | ☐ |
| T15 | Herhaal 3 zones, onregelmatig veld en uitgesloten strook | Waarschuwing vóór verkleining, geen extreme sprong en geen grens buiten vorige zone | ☐ |
| T16 | Herlaad spel op telefoon, herstart staging-container | Gast / reguliere deelnemer herstelt indien cookies bewaard; juiste levens en huidige zone | ☐ |
| T17 | Speel klassiek spel met 1 leven zonder sneeuwballen | Bestaande regels, score, chat, bot, kaarten en spelafsluiting intact | ☐ |
| T18 | Op staging back-up maken, nieuwe image starten, rollback zonder GitHub | Oude image draait zonder git fetch/token; data blijft behouden of expliciete herstelkopie werkt | ☐ |

**Go/no-go:** alleen live wanneer T01–T18 zijn uitgevoerd en kritieke problemen opgelost; geen claims van betrouwbare achtergrond-GPS of iOS-trilling. Bij ontbrekende GPS/kompas op een toestel eerst testen en eventueel sneeuwballen uitschakelen.

## 4. Productie veilig bijwerken

Eerst de werkende versie lokaal vastleggen. Kopieer de twee scripts vanuit de geteste checkout naar een tijdelijke map buiten productie. Voer het back-upscript uit **vanuit de huidige productiemap**; het duurt even vanwege de image-export, en er is een korte onderbreking voor een consistente SQLite-back-up. Controleer voldoende vrije ruimte. Scripts zijn bedoeld voor de standaard compose-opstelling met lokale SQLite en bind mounts, niet externe databases.
```bash
# Vanuit de productiemap:
bash ../ventrax-kerst-test/scripts/backup-release.sh
```
Noteer het exacte pad dat verschijnt en test de rollback op staging. Backup bevat database, uploads, logbestanden, .env, lokale Docker-image en git-bundle; bescherm deze map, bewaar indien mogelijk nog een versleutelde kopie elders.

Pas na review en merge van de release naar `main`:
```bash
git status --short             # stop als onbedoelde lokale wijzigingen bestaan
git branch --show-current      # verwacht main; bij afwijking eerst afstemmen
git pull --ff-only
docker compose up -d --build
docker compose ps
docker compose logs --tail=100
```
Test een klein spel direct na deploy; controleer database, login, QR, WebSocket, GPS. Open het spel niet tijdens de deploy. Als de service worker oud UI toont, sluit en heropen de webapp of vernieuw de pagina.

## 5. Terug naar de werkende omgeving zonder token

Gebruik het pad uit de back-upstap; geen `git pull`, geen build, geen netwerk nodig:
```bash
bash /pad/naar/backup/rollback-release.sh /pad/naar/backup
```
Dit herlaadt de originele Docker-image, Compose en environment. De nieuwste data blijven normaal bewaard. Als de oudere versie niet overweg kan met die gegevens, gebruik dan bewust ook de oorspronkelijke database en uploads:
```bash
bash /pad/naar/backup/rollback-release.sh /pad/naar/backup --restore-data
```
**Gevolg:** gegevens worden teruggezet naar het back-upmoment. Het script bewaart de recentere bestanden afzonderlijk in een lokale herstelmap. Controleer het pad in de uitvoer. Voer naderhand niet zomaar `docker compose up --build` uit vanuit de nieuwe bron. Bij volledige broncodeherstel kan de lokale git-bundle zonder token worden gebruikt.

## 6. Planning

- 19–22 december: staging, automatische tests, alle toestellen en spoorveld testen.
- 23–24 december: oplossen van bevindingen; herhaal tests en oefen rollback.
- 25–26 december: productie-back-up, goedkeuring, deploy en korte echte test.
- 27 december: reservedag; bij problemen terug naar de bewaarde versie en pas herdeployen als getest.
