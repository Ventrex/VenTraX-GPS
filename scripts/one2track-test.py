"""
One2track-proef: is de positie van het horloge snel genoeg om als runner mee te doen in VenTrax?

Start this through scripts/one2track-test.sh. Two steps:
  login   ask for the One2track login once, check it and keep it in the data folder
  meet    look up the position for half an hour and write uitslag.txt

Read only: nothing is sent to the watch. The result holds times and distances, never a location, the login or the name
of the watch.
"""
import getpass
import json
import os
import re
import signal
import statistics
import sys
import time
import traceback
import urllib.parse
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import one2track                                                                    # noqa: E402

DATA = Path(os.environ.get('ONE2TRACK_DATA') or ROOT / 'instance' / 'one2track')
MINUTES = 30
LIVE_GAP_SEC = 120            # new positions this close together: the watch is in its live mode
WALK_MS = 1.4                 # ~5 km/h
MAX_FAILURES = 5              # in a row
MAX_LOGINS = 5


# ----------------------------------------------------------------------------------------- login
def load_login():
    try:
        return json.loads((DATA / 'login.json').read_text())
    except FileNotFoundError:
        return None


def save_login(login):
    DATA.mkdir(parents=True, exist_ok=True)
    DATA.chmod(0o700)
    new = DATA / 'login.json.new'
    new.unlink(missing_ok=True)
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as f:
        json.dump(login, f)
    new.replace(DATA / 'login.json')


def watch_id(watch):
    return str(watch.get('uuid') or watch.get('id') or watch.get('serial_number'))


def choose(watches, ask=input):
    if len(watches) == 1:
        return watches[0]
    print('Welk horloge wordt de runner?')
    for i, watch in enumerate(watches, 1):
        print(f'  {i}. {watch.get("name") or "horloge " + str(i)}')
    while True:
        answer = ask('Nummer: ').strip()
        if answer.isdigit() and 1 <= int(answer) <= len(watches):
            return watches[int(answer) - 1]


def login(connect=one2track.One2track, ask=input, ask_secret=getpass.getpass):
    """Returns 0 when there is a working login on this server."""
    saved = load_login()
    for _ in range(3):
        if saved:
            print('Bewaarde One2track-login proberen...')
            username, password = saved['username'], saved['password']
        else:
            username = ask('One2track e-mail of gebruikersnaam: ').strip()
            password = ask_secret('Wachtwoord (je ziet niets tijdens het typen): ')
        try:
            watches = connect(username, password).watches()
        except one2track.LoginFailed as problem:
            print(f'{problem}\n')
            saved = None
            continue
        except one2track.One2trackError as problem:
            print(problem)
            return 1
        if not watches:
            print('Inloggen lukt, maar er staat geen horloge in dit account.')
            return 1
        keep = [w for w in watches if saved and watch_id(w) == saved.get('watch')]
        watch = keep[0] if keep else choose(watches, ask)
        save_login({'username': username, 'password': password, 'watch': watch_id(watch)})
        print(f'Ingelogd. Horloge: {watch.get("name") or "zonder naam"}.')
        return 0
    print('Drie keer niet gelukt. Ik stop, zodat je account niet op slot gaat.')
    return 1


# ----------------------------------------------------------------------------------------- measuring
@dataclass
class Sample:
    t: float                          # when we asked
    located: bool = False             # the portal knew a position
    age: Optional[float] = None       # how old the position was at that moment
    new: bool = False
    gap: Optional[float] = None       # time between this position and the one before
    replaced: Optional[Tuple[float, float]] = None    # age of the one before: when first seen, and when this one came
    moved: float = 0.0
    kind: str = '?'
    battery: Optional[int] = None


def span(seconds):
    return f'{round(seconds)} s' if seconds < 100 else f'{round(seconds / 60)} min'


def about(meters):
    return f'{max(10, round(meters / 10) * 10)} m'


class Run:
    def __init__(self, started, minutes, interval):
        self.started, self.minutes, self.interval = started, minutes, interval
        self.samples, self.notes, self.technical = [], [], []
        self.status = 'loopt nog'
        self.last = None              # last position: only in memory, to work out the distance
        self.first_age = None         # how old that position was when we first saw it

    def add(self, now, fix):
        sample = Sample(now)
        if fix:
            sample.located, sample.kind, sample.battery = True, fix.kind, fix.battery
            sample.age = None if fix.at is None else max(0.0, now - fix.at)
            if self.last and fix.stamp != self.last.stamp:
                sample.new = True
                known = fix.at is not None and self.last.at is not None
                sample.gap = fix.at - self.last.at if known else now - self.samples[-1].t
                sample.replaced = (self.first_age, max(self.first_age, now - self.last.at)) if known else None
                sample.moved = one2track.distance_m(self.last, fix)
            if self.last is None or sample.new:
                self.first_age = sample.age
            self.last = fix
        self.samples.append(sample)

    def note(self, now, text):
        self.notes.append(f'{clock_time(now)}  {text}')

    def verdict(self, live, normal):
        if not self.samples:
            return 'Nog niets gemeten. Kijk over een paar minuten nog eens.'
        if not any(s.located for s in self.samples):
            return 'Geen positie ontvangen. Staat het horloge aan?'
        if not live and not normal:
            return 'Nog geen nieuwe positie gezien. Staat het horloge aan en is het buiten?'
        if 0 < len(live) < 3:
            return 'De live-stand is te kort gezien voor een oordeel. Ververs tijdens de test vaker in de One2track-app.'
        # The map keeps showing a position until the next one arrives, so that is how long it can get.
        shown = [s.replaced for s in live or normal if s.replaced]
        if not shown:
            return 'Er komen posities binnen, maar de tijdnotatie van One2track is onbekend. Dat moet eerst in one2track.py.'
        total = sum(old - young for young, old in shown) or 1
        mean = WALK_MS * sum((old - young) * (old + young) / 2 for young, old in shown) / total
        worst = WALK_MS * max(old for _, old in shown)
        if live:
            word = 'Bruikbaar als runner' if worst <= 300 else 'Matig als runner'
            return (f'{word}, zolang de live-stand aan staat. Een wandelende runner is dan gemiddeld {about(mean)} '
                    f'verder dan de kaart laat zien, hooguit {about(worst)}.')
        return (f'Alleen de gewone stand gezien. Een wandelende runner kan dan {about(worst)} verder zijn dan de kaart '
                'laat zien. Ververs tijdens de test in de One2track-app om de live-stand te meten.')

    def report(self):
        now = self.samples[-1].t if self.samples else self.started
        new = [s for s in self.samples if s.new and s.gap and s.gap > 0]
        live = [s for s in new if s.gap <= LIVE_GAP_SEC]
        normal = [s for s in new if s.gap > LIVE_GAP_SEC]
        kinds = [s.kind for s in self.samples if s.new]
        power = [s.battery for s in self.samples if s.battery is not None]
        ages = [s.age for s in self.samples if s.age is not None]

        def every(group):
            return f'elke {span(statistics.median(s.gap for s in group))} ({len(group)}x gezien)' if group else 'niet gezien'

        lines = [
            '=== UITSLAG ONE2TRACK-TEST ===',
            f'Status:      {self.status}, {round((now - self.started) / 60)} van {self.minutes} min',
            f'Opgevraagd:  {len(self.samples)}x de positie, hooguit eens per {self.interval} s',
            f'Live-stand:  {every(live)}',
            f'Gewoon:      {every(normal)}',
            f'Leeftijd:    meestal {span(statistics.median(ages))}, hooguit {span(max(ages))}' if ages
            else 'Leeftijd:    onbekend',
            'Soort:       ' + (', '.join(f'{k} {kinds.count(k)}x' for k in sorted(set(kinds))) or '-'),
            f'Accu:        {power[0]}% -> {power[-1]}%' if power else 'Accu:        onbekend',
            '',
            'OORDEEL: ' + self.verdict(live, normal),
            '',
            '--- voor de volgende stap (geen locaties) ---',
            *self.technical,
            *self.notes,
            'tijd   nieuw  oud      verplaatst  soort',
        ]
        for s in self.samples:
            age = '?' if s.age is None else span(s.age)
            lines.append(f'{clock_time(s.t)}  {"ja" if s.new else "-":<5}  {age:<7}  '
                         f'{f"{round(s.moved)} m" if s.new else "-":<10}  {s.kind}')
        return '\n'.join(lines) + '\n'


def clock_time(t):
    return time.strftime('%H:%M', time.localtime(t))


def write_report(run):
    new = DATA / 'uitslag.txt.new'
    new.write_text(run.report())
    new.replace(DATA / 'uitslag.txt')


def measure(client, watch, minutes=MINUTES, interval=one2track.MIN_INTERVAL_SEC, clock=time.time, sleep=time.sleep):
    """One request per turn, at least `interval` apart. The first turns after the first position go to the pages with
    the portal's own buttons; the normal mode has no news then anyway."""
    interval = max(interval, one2track.MIN_INTERVAL_SEC)
    run = Run(clock(), minutes, interval)
    end, wait, failures, buttons = run.started + minutes * 60, interval, 0, iter(())
    write_report(run)
    try:
        sleep(interval)               # the login step has just asked for the list of watches
        while True:
            now = clock()
            try:
                if not next(buttons, False):
                    mine = [w for w in client.watches() if watch_id(w) == watch]
                    if not mine:
                        raise one2track.One2trackError('Het gekozen horloge staat niet meer in je One2track-account.')
                    if not run.samples:
                        run.technical = fields(mine[0])
                        buttons = find_buttons(client, mine[0], run.technical)
                    run.add(now, one2track.read_fix(mine[0], now))
                if client.logins > MAX_LOGINS:
                    raise one2track.One2trackError('One2track logt ons steeds opnieuw uit.')
                wait, failures = interval, 0
            except one2track.SlowDown as brake:
                wait = max(brake.wait, min(wait * 2, 900))                  # never shorter than One2track asks
                run.note(now, f'One2track remt ons af, wacht {span(wait)}')
            except one2track.Unreachable as problem:
                failures += 1
                run.note(now, str(problem))
                if failures >= MAX_FAILURES:
                    raise
            write_report(run)
            if clock() + wait > end:
                break
            sleep(wait)
        run.status = 'klaar'
    except KeyboardInterrupt:
        run.status = 'gestopt'
    except one2track.One2trackError as problem:
        run.status = 'afgebroken'
        run.note(clock(), str(problem))
    except Exception as bug:          # the container is gone afterwards, so say where it went wrong (no message: may hold data)
        run.status = 'afgebroken'
        where = traceback.extract_tb(bug.__traceback__)[-1]
        run.note(clock(), f'Onverwachte fout: {type(bug).__name__} in {Path(where.filename).name}:{where.lineno}')
    write_report(run)
    return run


# ----------------------------------------------------------------------------------------- the portal's own buttons
ASK_LOCATION = '0039'                 # according to the Home Assistant thread; 0048 there means: switch off


class _Buttons(HTMLParser):
    """Forms, links and scripts that mention a four digit function code."""
    CODE = re.compile(r'(?<![\w-])0\d{3}(?![\w-])')

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.links, self.found, self.labels, self.in_script = [], [], {}, False
        self._form, self._script, self._unlabelled = None, False, set()
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = {k: v or '' for k, v in attrs}
        self._script = tag == 'script'
        if tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])
        if tag == 'form':
            self._form = (attrs.get('action', ''), [], set())
        codes = {code for value in attrs.values() for code in self.CODE.findall(value)}
        self._unlabelled |= codes - set(self.labels)
        if self._form is None:
            self.found += [(code, tag, attrs.get('href') or attrs.get('data-url') or '', '') for code in codes]
        else:
            self._form[2].update(codes)
            if tag in ('input', 'select', 'textarea', 'button') and attrs.get('name'):
                self._form[1].append(attrs['name'])

    def handle_data(self, data):
        if self._script:
            self.in_script |= ASK_LOCATION in self.CODE.findall(data)
        elif data.strip():
            self.labels.update({code: ' '.join(data.split())[:40] for code in self._unlabelled})
            self._unlabelled = set()

    def handle_endtag(self, tag):
        self._script = False
        if tag == 'form' and self._form is not None:
            action, fields, codes = self._form
            self.found += [(code, 'form', action, ', '.join(fields)) for code in codes]
            self._form = None


def masker(client, watch):
    """Hides who and which watch it is, so the result can be shared."""
    values = [client.username, client.account, *(watch.get(k) for k in ('name', 'uuid', 'id', 'serial_number', 'phone_number'))]
    words = {str(v) for v in values if v} | {urllib.parse.quote(str(v), safe='') for v in values if v}
    hide = '|'.join([rf'(?<!\w){re.escape(w)}(?!\w)' for w in sorted(words, key=len, reverse=True)]
                    + [r'\S+@\S+', r'[0-9a-f]{8}-[0-9a-f-]{27}', r'\+?\d{5,}', r'[\w+=-]{30,}'])
    return lambda text: re.sub(hide, '<..>', ' '.join(text.split()), flags=re.IGNORECASE)


def fields(watch):
    """The names of the fields and how times are written: what the next step needs to read this watch."""
    loc = watch.get('last_location') if isinstance(watch.get('last_location'), dict) else {}
    stamp = str(loc.get('last_location_update') or loc.get('last_communication') or '')
    return ['velden horloge: ' + ', '.join(sorted(map(str, watch))),
            'velden positie: ' + ', '.join(sorted(map(str, loc))),
            'tijdnotatie: ' + (re.sub(r'\d', '9', stamp) or '-')]


def find_buttons(client, watch, lines):
    """How does the portal itself ask the watch for its location? Adds what it finds to `lines` and opens one page per
    step, three at most: the list of watches, the page of this watch and its list of functions. Only those exact links
    are followed, so this can never press a button."""
    ids = '|'.join(re.escape(str(watch[k])) for k in ('uuid', 'id', 'serial_number') if watch.get(k))
    found, in_script, path = set(), False, None
    try:
        mask = masker(client, watch)
        for follow in (rf'/devices/(?:{ids})/?$', rf'/devices/(?:{ids})/functions/?$', None):
            page = _Buttons(client.look(path).body)
            found |= {(code, page.labels.get(code, ''), tag, mask(target), mask(fields)) for code, tag, target, fields in page.found}
            in_script |= page.in_script
            path = next((link for link in page.links if follow and ids and re.search(follow, link)), None)
            if path is None:
                break
            yield True
        lines += [f'knop {code} "{mask(label)}": {tag} {target} [{fields}]' for code, label, tag, target, fields in sorted(found)[:25]]
        known = any(code == ASK_LOCATION for code, *_ in found)
        lines.append(f'locatie opvragen ({ASK_LOCATION}): ' + ('staat op de website' if known else
                     'staat alleen in een script' if in_script else 'niet gevonden op de website'))
    except one2track.Unreachable:     # also "slow down": measure() decides how long to wait
        lines.append('knoppen: niet allemaal bekeken')
        raise
    except Exception as problem:      # an unknown page must not spoil the measurement
        lines.append(f'knoppen bekijken lukte niet ({type(problem).__name__})')
    yield True


# ----------------------------------------------------------------------------------------- start
def main(argv):
    if argv == ['login']:
        return login()
    if argv == ['meet']:
        saved = load_login()
        if not saved:
            print('Nog geen login bewaard.')
            return 1
        signal.signal(signal.SIGTERM, signal.default_int_handler)         # docker stop: still write the result
        run = measure(one2track.One2track(saved['username'], saved['password']), saved['watch'])
        return 0 if run.status == 'klaar' else 1
    print(__doc__)
    return 2


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (KeyboardInterrupt, EOFError):
        print('\nGestopt.')
        sys.exit(130)
