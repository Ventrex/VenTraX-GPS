# VenTrax-GPS – Kerstrelease 2026

**Doel:** vóór 28 december live, maar eerst op echte telefoons verifiëren. Gebruik geen lopend spel voor een update. De release staat op `main` (PR #32 gemerged op verzoek eigenaar); gebruik main voor de actuele hotfixes.

## 1. Wat is veranderd?

- **Hele site:** ga naar Admin > Thema’s & geluiden, kies Kerst en tik bovenaan op **Activeer voor de hele site**. Bij kiezen zie je eerst een voorbeeld; na activering staat er “Actief op de hele site”.
- Kies **Kerst** bij het aanmaken van een spel: originele actiecartoon voor 10–12 jaar, zes verschillende personages, cadeaukisten en kerstitems, 40 originele wintereffecten, aparte sfeermute. Ook de configuratiekaarten kunnen het kerstthema tonen. Bestaande themabestanden en handmatige instellingen blijven behouden. Klassiek blijft de standaard totdat je Kerst kiest.
- In de lobby: GPS permanent toestaan, geluid testen, optioneel kompas, camera en microfoon toestaan. De maker ziet of de GPS-fix van een deelnemer actueel is. Geen nieuwe permissieaanvragen in de spelweergave; bij intrekking verschijnt een melding met instructies.
- Scherm blijft aan via Screen Wake Lock zolang de speler zichtbaar speelt. GPS wordt gecontroleerd, de verbinding herstelt bij terugkeer en de app toont waarschuwingen bij ontbrekende locaties. Rustige modus beperkt animaties/geluid; GPS blijft actief.
- QR-code: met **Gastspelers toestaan** kan iemand met alleen een naam en rol deelnemen, zonder account, e-mailadres of wachtwoord. De browser bewaart de gastidentiteit gedurende het spel. Een gast die cookies wist of een ander toestel pakt, kan niet automatisch dezelfde identiteit terugkrijgen. Gasten verschijnen niet in het openbare klassement.
- **Levens:** standaard 1, instelbaar van 1–10 per Hunter en Runner. De maker kan vervolgens per deelnemer/teamtelefoon in de lobby afwijken. Levens in het scherm zijn gehele aantallen; de bestaande zone-energiebalk blijft een afzonderlijke meter.
- **Sneeuwballen:** optioneel. Runner richt de bovenkant van zijn telefoon naar een Hunter, staat veilig stil en drukt op de knop. Server controleert de GPS-afstand (max. 50 m), kompasrichting (±30°), GPS-leeftijd (max. 20 s), nauwkeurigheid (max. 35 m), speelveld, pauze en offline-status. De dichtstbijzijnde geldige Hunter verliest één leven. 12 s cooldown, 10 s bescherming tegen herhaalde treffers. Geen camera of wapens nodig. Geen Hunter meer over = Runners winnen.
- Zonepercentage wordt berekend op het werkelijk bespeelbare oppervlak, na aftrek van verboden cirkels en spoorcorridors. De volgende zone ligt binnen de vorige. Als een veilige, haalbare vorm niet mogelijk is, blijft de laatste zone staan; geen onverwachte extreem kleine cirkel.
- Bij een zoneverkleining blijven de huidige groene en de komende oranje grens zichtbaar. Instelbare minimale looptijd van 3–10 minuten; berekening op basis van de verste bekende speler, 4 km/u, 35% omwegmarge en 60 seconden extra. Bekende verboden corridors worden vermeden; als geen veilige route bekend is, wordt de verkleining uitgesteld. Dit is geometrische veiligheidsplanning, geen routeadvies over echte wegen. Bij serveruitval wordt een bijna verlopen aankondiging opnieuw gepland. Na een GPS-gat krijgt een speler die bij de laatste krimp nog in het oude veilige gebied stond maximaal 180 seconden eenmalige herstelmarge, alleen binnen de oude grens en nooit in verboden gebied.
- Hunterkaart toont alle laatst vrijgegeven runnerposities met leeftijd, ook offline/pauze; geen live verborgen locatie. Ieder heeft zijn eigen target; targetfocus laat alleen zichzelf en het target (plus eventueel bijbehorend lokaas) zien. Kaartreset en optionele perspectiefkanteling (2.5D, geen echte gebouwen/hoogte) voor beide rollen. Satelliet blijft het uitgangspunt. Handmatige beweging stopt automatisch inzoomen tot reset/targetwisseling.
- GPS herstelt op schermterugkeer, bij focus/netwerkherstel en bij relevante acties. Alleen verse fixes sturen punten en spelacties; bij onbetrouwbare locatie geen nieuwe zoneschade. Zichtbare/hoorbare zonewaarschuwingen bij aankondiging, 2:00, 1:00 en 0:30, ingaan, buiten grens (direct en om de 10 s) en terug in grens. Vers lokaal GPS kan tegen de laatst bekende grens waarschuwen als de verbinding stukgaat.
- Optioneel Web Push voor zonewaarschuwingen op vergrendelscherm, alleen lobby-opt-in en na VAPID-configuratie. Push is geen achtergrond-GPS: bij gesuspendeerde browser kan niet worden vastgesteld of iemand een nieuwe grens overschrijdt. Open het spel meteen na een melding.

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
git fetch origin main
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

### Optioneel: vergrendelschermmeldingen activeren op staging

Vereisten: werkende HTTPS-route met service worker, Web Push-provider bereikbaar vanaf container, iOS/iPadOS 16.4+ als webapp op het beginscherm (niet uitsluitend een Safari-tab) en ondersteunde Android-browser. Zie [WebKit](https://webkit.org/blog/13878/) en [MDN](https://developer.mozilla.org/en-US/docs/Web/API/PushManager/permissionState). Bezorging blijft afhankelijk van OS, focusstand, netwerk en batterijbeleid.

Genereer één eigen sleutelpaar in de staging-venv (nooit hergebruiken van een onbekende bron).
```bash
python - <<'PYKEY'
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import serialization
from base64 import urlsafe_b64encode
key=ec.generate_private_key(ec.SECP256R1())
def b64(v): return urlsafe_b64encode(v).decode().rstrip('=')
print('VAPID_PUBLIC_KEY='+b64(key.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)))
print('VAPID_PRIVATE_KEY='+b64(key.private_numbers().private_value.to_bytes(32,'big')))
PYKEY
```
Zet de twee waarden uitsluitend in de **staging-.env**, plus `VAPID_SUBJECT=mailto:<jouw-eigen-beheeradres>` (vervang placeholder). Bewaar private key geheim; zet deze nooit in GitHub of chat. Houd dezelfde sleutel per omgeving. Herstart de staging-container met dezelfde Compose-commando's, controleer de lobbyknop **Zonewaarschuwingen op vergrendelscherm** en sta meldingen daar toe. Geen VAPID-configuratie = geen knop en geen push; voorgrondalarmen blijven werken. Genereer later apart een productiesleutelpaar en neem de .env op in de beveiligde backup.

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
| T19 | 3 runners en 2 hunters: verschillende afgelegen plekken | Beide hunters zien zichzelf + alle drie vrijgegeven runnerposities, leeftijd en automatisch in/uitzoomen. Handmatige kaartbeweging blijft staan. | ☐ |
| T20 | Hunter A target runner 2, hunter B geen target | A ziet alleen zichzelf en target; B blijft alle runners zien. Na afloop alle locaties weer zichtbaar. | ☐ |
| T21 | Runner offline en beweegt; hunter herlaadt | Oude vrijgegeven positie blijft; leeftijd wordt getoond. Geen verborgen nieuwe coördinaten. | ☐ |
| T22 | Reset en 2.5D op beide rollen, 375px breed en landschap | Reset hercentreert en zet hoek terug op 2D; echte satellietbeelden en mapbediening blijven bruikbaar; geen overlappende knoppen. | ☐ |
| T23 | Zone met verre deelnemers, spoor als verboden lijn, 3 min minimum | Oranje grens verschijnt + countdown; planning minimaal 3 min, langer voor verre spelers. Nooit route over verboden spoor. Bij geen veilige geometrische route geen krimp. | ☐ |
| T24 | Tijdens aankondiging 2:00 / 1:00 / 0:30, ingaan, buiten en terug binnen | Duidelijke NL-stem indien ondersteund, geluid, visueel en Android-trilling; buitenalarm elke 10 s zolang buiten. | ☐ |
| T25 | Vergrendel telefoon vóór krimp, ontgrendel na krimp | Actuele zone en nieuwe GPS verschijnen zonder permissievraag; waarschuwing en binnen oude veilige grens maximaal eenmalig extra looptijd; geen grace op spoor of buiten oude grens. | ☐ |
| T26 | Stagingserver uit tijdens bijna verlopen aankondiging, restart | Nog geen onmiddellijke krimp; nieuwe aankondiging met voldoende tijd of behoud huidige zone. | ☐ |
| T27 | VAPID-config, Android + iOS beginscherm; vergrendel tijdens zonewaarschuwing | Push zichtbaar voor aangekondigde en actieve zone; bij mobiel dataverlies kan bezorging achterwege blijven. Push toont geen exacte locaties. Tik opent huidige game, zonder nieuwe vraag. | ☐ |
| T28 | Sfeer uit, globale mute uit; rustige modus aan/uit | Sfeergeluiden stoppen; zone-/GPS-/levenalarmen blijven hoorbaar. Zes verschillende cartoonpersonages, cadeau-open animatie, missie- en itemiconen; satelliet blijft werkelijk beeld. | ☐ |
| T29 | Simuleer onnauwkeurige GPS en onregelmatige netwerkverbinding | Geen extra schade door dubbele/onnauwkeurige fixes; geen onterechte nabijheidsactie op oude posities. Map-CDN storing mag GPS niet stilleggen. | ☐ |
| T30 | Rollbackproef inclusief tweede herstart en controle van bestanden | Oude container-image blijft bruikbaar zonder token; nieuwere data veilig bewaard bij expliciete datarestore. Geen ongewenste automatische nieuwe build. | ☐ |

**Go/no-go:** alleen live wanneer T01–T30 zijn uitgevoerd en kritieke problemen opgelost; geen claims van betrouwbare achtergrond-GPS, tijdige pushbezorging of iOS-trilling. T27 mag uitsluitend als expliciet niet ondersteund worden genoteerd wanneer de spelers het scherm zichtbaar houden en de maker akkoord gaat. Bij ontbrekende GPS/kompas op een toestel eerst testen en eventueel sneeuwballen uitschakelen.

## 4. Productie veilig bijwerken

Eerst de werkende versie lokaal vastleggen. Kopieer de twee scripts vanuit de geteste checkout naar een tijdelijke map buiten productie. Voer het back-upscript uit **vanuit de huidige productiemap**; het duurt even vanwege de image-export, en er is een korte onderbreking voor een consistente SQLite-back-up. Controleer voldoende vrije ruimte. Scripts zijn bedoeld voor de standaard compose-opstelling met lokale SQLite en bind mounts, niet externe databases.
```bash
# Vanuit de productiemap:
bash ../ventrax-kerst-test/scripts/backup-release.sh
```
Noteer het exacte pad dat verschijnt en test de rollback op staging. Backup bevat database, uploads, logbestanden, .env, lokale Docker-image en git-bundle; bescherm deze map, bewaar indien mogelijk nog een versleutelde kopie elders.

Na back-up en acceptatiecontrole: haal de actuele main op.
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

## 6. Verificatie in deze ontwikkelomgeving

- Lees de actuele testuitkomst en volledig gecommitteerde voortgang in [KERST_2026_VOORTGANG.md](KERST_2026_VOORTGANG.md).
- Automatische tests gebruiken geïsoleerde SQLite-databases. Node controleert de werkelijk gerenderde runner-, hunter-, lobby- en nieuw-spel-JavaScript; een nagebootste telefoon controleert toestemmingen, wake lock en GPS-herstart. De rollbackrepetitie gebruikt een **Docker-stub** en echte tijdelijke bestanden, niet een werkelijke container.
- Chromium is hier niet uitvoerbaar; de browserdownload is geblokkeerd. Geen echte mobiele visualisatie, sensormeting, echte pushbezorging of Docker-rollback uitgevoerd. PR #32 is op verzoek eigenaar gemerged; laat de praktijktests bepalen of productie klaar is.
- Bekende externe afhankelijkheden: satelliettiles en kaartbibliotheek, HTTPS, browser- en telefoonbeleid. Geen onrealistische garantie dat GPS blijft draaien wanneer iOS of Android de pagina stilzet. Voor gegarandeerde achtergrondlocatie is een native app met OS-achtergrondmachtiging nodig.

## 7. Planning

- 19–22 december: staging, automatische tests, alle toestellen en spoorveld testen.
- 23–24 december: oplossen van bevindingen; herhaal tests en oefen rollback.
- 25–26 december: productie-back-up, goedkeuring, deploy en korte echte test.
- 27 december: reservedag; bij problemen terug naar de bewaarde versie en pas herdeployen als getest.
