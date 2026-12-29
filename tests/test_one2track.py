"""One2track watch: portal client (one2track.py) and the test tool, against an imitation portal. Nothing goes online."""
import http.server
import importlib.util
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

import pytest

import one2track

ROOT = Path(__file__).resolve().parent.parent
UUID = '1b2c3d4e-1111-2222-3333-444455556666'
START = 1_798_459_200                       # 28 December 2026, 13:00 Dutch time
LOGIN_PAGE = '''<html><head><meta name="csrf-token" content="t0ken"></head><body>
<form action="/zoeken" method="get"><input name="q"></form>
<form class="new_user" action="{action}" accept-charset="UTF-8" method="post">
<input name="utf8" type="hidden" value="&#x2713;" autocomplete="off"><input type="hidden" name="authenticity_token" value="a+b/c==">
<input placeholder="Email of gebruikersnaam" type="text" name="user[login]">
<input placeholder="Wachtwoord" type="password" name="user[password]">
<input name="user[remember_me]" type="hidden" value="0"><input type="checkbox" value="1" name="user[remember_me]"> Onthoud mij
<button name="commit" type="submit">Inloggen</button></form></body></html>'''


class Portal(http.server.ThreadingHTTPServer):
    """Behaves like a Rails site: token and cookie at login, 401 as JSON once the session is gone."""

    def __init__(self):
        super().__init__(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server_port}'
        self.action = one2track.LOGIN_PATH
        self.after_login = '/users/tim%40voorbeeld.nl/devices'
        self.sessions, self.seen, self.posts, self.fail = set(), [], [], None
        self.now = lambda: START
        self.fix_at = lambda now: now - 30

    def device(self):
        at = self.fix_at(self.now())
        stamp = time.strftime('%Y-%m-%dT%H:%M:%S.000+00:00', time.gmtime(at))
        return {'id': 4711, 'uuid': UUID, 'name': 'Horloge Pietje', 'serial_number': '9876543210', 'phone_number': '+31612345678',
                'status': 'GPS', 'simcard': {'balance_cents': 500},
                'last_location': {'latitude': f'{51.97 + (at - START) * 1e-5:.6f}', 'longitude': '5.750000', 'address': 'Dorpsstraat 1',
                                  'battery_percentage': 82 - max(0, int(at - START)) // 600, 'last_location_update': stamp,
                                  'last_communication': stamp}}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, body='', kind='text/html', **headers):
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k.replace('_', '-'), v)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())

    def do_POST(self):
        site = self.server
        form = urllib.parse.parse_qsl(self.rfile.read(int(self.headers['Content-Length'])).decode(), keep_blank_values=True)
        site.posts.append((self.path, form))
        good = {'authenticity_token': 'a+b/c==', 'user[login]': 'tim@voorbeeld.nl', 'user[password]': "gehe'm $1 #x\\"}
        if self.path != one2track.LOGIN_PATH or 'begin=1' not in self.headers.get('Cookie', ''):
            return self.reply(422, 'token klopt niet')
        if {k: v for k, v in form if k in good} != good:
            return self.reply(422, LOGIN_PAGE.format(action=site.action))
        session = f's{len(site.sessions) + 1}'
        site.sessions.add(session)
        self.reply(302, Location=site.after_login, Set_Cookie=f'_iadmin={session}; path=/')

    def do_GET(self):
        site = self.server
        site.seen.append((site.now(), self.path, self.headers.get('Accept')))
        if site.fail:
            return self.reply(*site.fail[0], **site.fail[1])
        if self.path == one2track.LOGIN_PATH:
            return self.reply(200, LOGIN_PAGE.format(action=site.action), Set_Cookie='begin=1; path=/')
        cookie = self.headers.get('Cookie', '')
        as_json = 'json' in self.headers.get('Accept', '')
        if not any(f'_iadmin={s}' in cookie for s in site.sessions):
            if as_json:
                return self.reply(401, '{"error":"You need to sign in or sign up before continuing."}', 'application/json')
            return self.reply(302, Location=one2track.LOGIN_PATH)
        if self.path == '/users/tim%40voorbeeld.nl/devices':
            if as_json:
                return self.reply(200, json.dumps([{'device': site.device()}]), 'application/json')
            return self.reply(200, f'<a href="/devices/{UUID}/functions/0048/send">Uitzetten</a><a href="/devices/{UUID}">Horloge Pietje</a>')
        if self.path == f'/devices/{UUID}':
            return self.reply(200, f'<a data-method="delete" href="/auth/users/sign_out">Uit</a><a href="/devices/{UUID}/functions">Functies</a>')
        if self.path == f'/devices/{UUID}/functions':
            return self.reply(200, ''.join(
                f'<form action="/devices/{UUID}/functions" method="post"><input type="hidden" name="_method" value="patch">'
                f'<input type="hidden" name="function[code]" value="{code}"><b>{text}</b><input type="submit"></form>'
                for code, text in (('0039', 'Zoek Horloge Pietje'), ('0048', 'Uitzetten'))))
        self.reply(404, 'niet gevonden')


@pytest.fixture()
def portal(monkeypatch):
    for name in ('http_proxy', 'HTTP_PROXY', 'all_proxy', 'ALL_PROXY'):
        monkeypatch.delenv(name, raising=False)
    site = Portal()
    threading.Thread(target=site.serve_forever, daemon=True).start()
    yield site
    site.shutdown()
    site.server_close()


@pytest.fixture()
def tool(tmp_path, monkeypatch):
    monkeypatch.setenv('ONE2TRACK_DATA', str(tmp_path / 'one2track'))
    spec = importlib.util.spec_from_file_location('one2track_tool', ROOT / 'scripts' / 'one2track-test.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def client_for(portal, password="gehe'm $1 #x\\"):
    return one2track.One2track('tim@voorbeeld.nl', password, portal.url)


# ----------------------------------------------------------------------------------------- client
def test_login_like_a_browser_and_read_the_watch(portal):
    client = client_for(portal)
    [watch] = client.watches()
    assert client.account == 'tim@voorbeeld.nl' and client.logins == 1
    [(path, form)] = portal.posts
    assert path == one2track.LOGIN_PATH
    assert form == [('utf8', '\u2713'), ('authenticity_token', 'a+b/c=='), ('user[login]', 'tim@voorbeeld.nl'),
                    ('user[password]', "gehe'm $1 #x\\"), ('user[remember_me]', '0'), ('commit', '')]
    fix = one2track.read_fix(watch, START)
    assert (fix.lat, fix.lon, fix.at, fix.kind, fix.battery) == (pytest.approx(51.9697), 5.75, START - 30, 'GPS', 82)


def test_wrong_password_is_tried_only_once(portal):
    with pytest.raises(one2track.LoginFailed):
        client_for(portal, 'fout').watches()
    assert len(portal.posts) == 1


def test_expired_session_logs_in_again(portal):
    client = client_for(portal)
    client.watches()
    portal.sessions.clear()
    assert len(client.watches()) == 1 and client.logins == 2


@pytest.mark.parametrize('leak', ['action', 'after_login'])
def test_login_never_goes_to_another_site(portal, leak):
    other = Portal()
    threading.Thread(target=other.serve_forever, daemon=True).start()
    setattr(portal, leak, other.url + one2track.LOGIN_PATH)
    try:
        with pytest.raises(one2track.PortalChanged):
            client_for(portal).watches()
        assert other.seen == [] and other.posts == []
    finally:
        other.shutdown()
        other.server_close()
    with pytest.raises(ValueError):
        one2track.One2track('a', 'b', 'http://www.one2trackgps.com')


def test_trouble_at_one2track_has_its_own_message(portal):
    client = client_for(portal)
    client.watches()
    portal.fail = (429, 'rustig'), {'Retry_After': '120'}
    with pytest.raises(one2track.SlowDown) as slow:
        client.watches()
    assert slow.value.wait == 120
    portal.fail = (503, 'druk'), {'Retry_After': time.strftime('%a, %d %b %Y %H:%M:%S GMT', time.gmtime(time.time() + 1800))}
    with pytest.raises(one2track.SlowDown) as slow:
        client.watches()
    assert 1790 <= slow.value.wait <= 1801
    portal.fail = (429, 'rustig'), {'Retry_After': 'straks'}
    with pytest.raises(one2track.SlowDown) as slow:
        client.watches()
    assert slow.value.wait == 300
    portal.fail = (503, 'storing'), {}
    with pytest.raises(one2track.Unreachable, match='503'):
        client.watches()
    portal.fail = (200, '<h1>Nieuwe voorwaarden</h1>'), {}
    with pytest.raises(one2track.PortalChanged, match='www.one2trackgps.com'):
        client.watches()
    with pytest.raises(one2track.Unreachable):
        one2track.One2track('a', 'b', 'http://127.0.0.1:9').watches()


@pytest.mark.parametrize('text, expected', [
    ('2026-12-28T13:00:00.000+01:00', START), ('2026-12-28T12:00:00Z', START), ('2026-12-28 12:00:00 UTC', START),
    ('2026-12-28 13:00:00 +0100', START), (START, START), (str(START * 1000), START),
    ('28-12-2026 13:00', START), ('2026-12-28T12:00:00', START),       # no zone: Dutch time, UTC
    ('gisteren', None), ('', None), (None, None), (True, None),
])
def test_times(text, expected, monkeypatch):
    monkeypatch.setenv('TZ', 'CET-1CEST,M3.5.0,M10.5.0/3')
    time.tzset()
    try:
        assert one2track.parse_time(text, START + 20) == expected
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.mark.parametrize('loc', [None, {}, {'latitude': None, 'longitude': 5}, {'latitude': '0.0', 'longitude': '0.0'}, 'x'])
def test_watch_without_position(loc):
    assert one2track.read_fix({'last_location': loc}, START) is None


# ----------------------------------------------------------------------------------------- test tool
class FakeTime:
    def __init__(self):
        self.t = float(START)

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def run(tool, portal, fix_at):
    (tool.DATA).mkdir(exist_ok=True)
    clock = FakeTime()
    portal.now, portal.fix_at = clock, fix_at
    result = tool.measure(client_for(portal), UUID, clock=clock, sleep=clock.sleep)
    return result, (tool.DATA / 'uitslag.txt').read_text()


def every(seconds, delay=8):
    return lambda now: START + (now - START - delay) // seconds * seconds


def test_live_mode_is_usable(tool, portal):
    normal, live = every(600), every(20)
    result, text = run(tool, portal, lambda now: live(now) if now - START > 600 else normal(now))
    assert result.status == 'klaar' and 'Status:      klaar, 29 van 30 min' in text
    assert 'OORDEEL: Bruikbaar als runner, zolang de live-stand aan staat.' in text
    assert 'Live-stand:  elke 60 s' in text and 'Accu:        82% -> 80%' in text


def test_never_two_requests_within_a_minute(tool, portal):
    """One2track asked for that. It goes for the pages with buttons too; only logging in takes a few in a row."""
    run(tool, portal, every(20))
    first = next(i for i, (_, _, accept) in enumerate(portal.seen) if accept == 'application/json')
    login, rest = portal.seen[:first], portal.seen[first:]
    assert [path for _, path, _ in login] == [one2track.LOGIN_PATH, '/users/tim%40voorbeeld.nl/devices']
    assert login[0][0] - START >= 65                    # the login step of the start script asked just before this
    times = [t for t, _, _ in rest]
    assert len(times) == 27 and min(b - a for a, b in zip(times, times[1:])) >= 65
    assert [accept for _, _, accept in rest[:5]] == ['application/json', *['text/html'] * 3, 'application/json']


def test_verdict_counts_how_long_a_position_stays_on_the_map(tool):
    """A position every 2 minutes that also arrives 70 seconds late is shown for minutes: that is not 'usable'."""
    measured = tool.Run(START, 30, 65)
    for i in range(1, 25):
        now = START + 65 * i
        at = (now - 70) // 120 * 120
        measured.add(now, one2track.Fix(52.0, 5.7, at, str(at), 'GPS', 80))
    live = [s for s in measured.samples if s.new]
    assert all(s.gap == 120 for s in live)
    # the oldest it gets on the map: 120 s apart + 70 s late + up to 65 s until we ask again
    assert 240 <= max(old for _, old in (s.replaced for s in live)) <= 255
    assert 'OORDEEL: Matig als runner' in measured.report()


def test_normal_mode_alone_is_called_too_slow(tool, portal):
    _, text = run(tool, portal, every(600))
    assert 'Live-stand:  niet gezien' in text and 'Gewoon:      elke 10 min' in text
    assert 'OORDEEL: Alleen de gewone stand gezien. Een wandelende runner kan dan 910 m verder zijn' in text


def test_result_can_be_shared_and_no_button_is_pressed(tool, portal):
    _, text = run(tool, portal, every(20))
    for private in ('51.9', '5.75', 'Pietje', 'tim', 'voorbeeld', UUID, '4711', '9876543210', '612345678', 'gehe', 'Dorpsstraat'):
        assert private not in text
    assert 'knop 0039 "Zoek <..>": form /devices/<..>/functions [_method, function[code]]' in text
    assert 'locatie opvragen (0039): staat op de website' in text and 'tijdnotatie: 9999-99-99T99:99:99.999+99:99' in text
    assert [path for path, _ in portal.posts] == [one2track.LOGIN_PATH]
    assert {path for _, path, _ in portal.seen} == {one2track.LOGIN_PATH, '/users/tim%40voorbeeld.nl/devices',
                                                    f'/devices/{UUID}', f'/devices/{UUID}/functions'}


def test_button_that_only_exists_in_a_script(tool, portal, monkeypatch):
    buttons = tool._Buttons
    monkeypatch.setattr(tool, '_Buttons', lambda _: buttons(
        '<style>a{color:#003900}</style><script>var knoppen = [{"code": "0039"}]; var lat = 51.97;</script>'))
    _, text = run(tool, portal, every(20))
    assert 'locatie opvragen (0039): staat alleen in een script' in text and '51.97' not in text


def test_unknown_page_or_time_notation_does_not_spoil_the_measurement(tool, portal, monkeypatch):
    monkeypatch.setattr(tool, '_Buttons', lambda html: 1 / 0)
    monkeypatch.setattr(one2track, 'parse_time', lambda value, now: None)
    result, text = run(tool, portal, every(20))
    assert result.status == 'klaar' and 'knoppen bekijken lukte niet (ZeroDivisionError)' in text
    assert 'Live-stand:  elke 65 s' in text and 'tijdnotatie van One2track is onbekend' in text


def run_with_trouble(tool, portal, planned):
    """planned: {number of the pause: the answer One2track gives after it}"""
    clock, turn = FakeTime(), iter(range(100))
    portal.now, portal.fix_at = clock, every(20)
    tool.DATA.mkdir()

    def sleep(seconds):
        clock.sleep(seconds)
        portal.fail = planned.get(next(turn))

    result = tool.measure(client_for(portal), UUID, clock=clock, sleep=sleep)
    return result, (tool.DATA / 'uitslag.txt').read_text(), [t - START for t, _, _ in portal.seen]


def test_measurement_survives_a_hiccup_and_slows_down_when_asked(tool, portal):
    result, text, times = run_with_trouble(tool, portal, {
        6: ((503, ''), {}), 9: ((429, ''), {'Retry_After': '400'})})
    assert result.status == 'klaar' and 'storing (fout 503)' in text and 'remt ons af, wacht 7 min' in text
    assert max(b - a for a, b in zip(times, times[1:])) == 400


@pytest.mark.parametrize('pause', [1, 5])                # at a page with buttons, at a position
def test_a_long_wait_is_respected_everywhere(tool, portal, pause):
    result, text, times = run_with_trouble(tool, portal, {pause: ((429, ''), {'Retry_After': '1800'})})
    assert times[-1] == 65 * (pause + 1)                 # not a single request after "come back in half an hour"
    assert result.status == 'klaar' and 'wacht 30 min' in text and f'{round(65 * (pause if pause > 1 else 1) / 60)} van 30 min' in text
    assert ('knoppen: niet allemaal bekeken' in text) == (pause == 1)


def test_measurement_stops_when_one2track_stays_away(tool, portal):
    portal.fail = (503, ''), {}
    clock = FakeTime()
    tool.DATA.mkdir()
    result = tool.measure(client_for(portal), UUID, clock=clock, sleep=clock.sleep)
    assert result.status == 'afgebroken' and len(portal.seen) == tool.MAX_FAILURES
    assert 'Nog niets gemeten' in (tool.DATA / 'uitslag.txt').read_text()


def test_login_is_asked_once_and_kept_private(tool, portal, capsys):
    def connect(username, password):
        return one2track.One2track(username, password, portal.url)

    names, words = iter(['tim@voorbeeld.nl', ' tim@voorbeeld.nl ']), iter(['fout', "gehe'm $1 #x\\"])
    assert tool.login(connect, lambda _: next(names), lambda _: next(words)) == 0
    kept = tool.DATA / 'login.json'
    assert json.loads(kept.read_text()) == {'username': 'tim@voorbeeld.nl', 'password': "gehe'm $1 #x\\", 'watch': UUID}
    assert kept.stat().st_mode & 0o777 == 0o600 and tool.DATA.stat().st_mode & 0o777 == 0o700
    assert 'gehe' not in capsys.readouterr().out
    assert tool.login(connect, pytest.fail, pytest.fail) == 0                      # second time: nothing to type
    before = len(portal.posts)
    kept.unlink()
    assert tool.login(connect, lambda _: 'tim', lambda _: 'fout') == 1             # three tries, then stop
    assert len(portal.posts) - before == 3


def test_choosing_between_watches(tool, capsys):
    answers = iter(['', '3', '2'])
    assert tool.choose([{'name': 'A'}, {'name': 'B'}], lambda _: next(answers))['name'] == 'B'


# ----------------------------------------------------------------------------------------- start script
def test_start_script_stays_away_from_the_game(tmp_path):
    if not shutil.which('bash'):
        pytest.skip('bash unavailable')
    site, log = tmp_path / 'VenTrax', tmp_path / 'docker.log'
    (site / 'scripts').mkdir(parents=True)
    (site / 'instance').mkdir()
    (site / 'instance' / 'venfaye.db').write_text('spel')
    (site / '.env').write_text('SECRET_KEY=geheim\n')
    for name in ('one2track.py', 'scripts/one2track-test.py', 'scripts/one2track-test.sh'):
        shutil.copy(ROOT / name, site / name)
    fake = tmp_path / 'bin' / 'docker'
    fake.parent.mkdir()
    fake.write_text('''#!/bin/bash
echo "$*" >> "$DOCKER_LOG"
case "$*" in
  "container inspect"*) [[ -f "$DOCKER_LOG.on" ]] && echo true || exit 1;;
  "ps -q"*) printf 'spel\\nander\\n';;
  "inspect -f {{.Image}} spel") echo sha256:vandaag;;
  "run "*" meet") touch "$DOCKER_LOG.on"; echo "Status:      loopt nog" > "$PWD/instance/one2track/uitslag.txt";;
  "stop "*|"rm "*) rm -f "$DOCKER_LOG.on";;
esac
''')
    fake.chmod(0o755)
    env = {**os.environ, 'PATH': f'{fake.parent}:{os.environ["PATH"]}', 'DOCKER_LOG': str(log)}

    def script(*args):
        return subprocess.run(['bash', str(site / 'scripts' / 'one2track-test.sh'), *args], env=env, cwd=tmp_path,
                              capture_output=True, text=True)

    assert script('uitslag').returncode == 1
    started = script()
    assert started.returncode == 0, started.stderr
    assert f'cd {site} && bash scripts/one2track-test.sh uitslag' in started.stdout
    assert 'loopt al een meting' in script().stdout
    assert 'onderbroken' not in script('uitslag').stdout
    assert 'Gestopt' in script('stop').stdout and 'onderbroken' in script('uitslag').stdout
    runs = [line for line in log.read_text().splitlines() if line.startswith('run ')]
    assert [line.split()[-1] for line in runs] == ['login', 'meet']
    for line in runs:
        assert 'sha256:vandaag' in line and f'{site}/instance/one2track:/data' in line
        assert '.env' not in line and f'{site}/instance:' not in line and 'venfaye' not in line
    assert not any(word in log.read_text() for word in ('compose up', 'restart', 'build'))
    assert script('wis').returncode == 0 and not (site / 'instance' / 'one2track').exists()
    assert (site / 'instance' / 'venfaye.db').read_text() == 'spel' and script('onzin').returncode == 2
