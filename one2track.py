"""
One2track GPS watch: read the position of your own watch.

Standard library only and no Flask or database, so it can be tested on its own (tests/test_one2track.py) and
used without rebuilding the image (scripts/one2track-test.sh).

How it works
  There is no public API. We log in on the web portal (www.one2trackgps.com) with the owner's own account, the
  way a browser does, and read the list of watches that the portal itself draws on its map.

Fair use
  One2track wrote in May 2024 that reading the portal is fine for the time being, and asked to keep more than a
  minute between requests: https://community.home-assistant.io/t/one2track-integration/686861
  MIN_INTERVAL_SEC follows from that request; callers wait that long between calls of watches() and look(). Please
  do not lower it. Only a login takes a few requests in a row, just like in a browser.

Read only: nothing in here sends a command to the watch.
"""
import http.client
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from typing import Optional

BASE_URL = 'https://www.one2trackgps.com'
LOGIN_PATH = '/auth/users/sign_in'
MIN_INTERVAL_SEC = 65                 # see "Fair use" above
TIMEOUT_SEC = 20
MAX_BODY = 5_000_000
USER_AGENT = 'VenTrax-GPS (leest eigen horloge)'

ACCOUNT_RE = re.compile(r'/users/([^/"\'?#\s<>]+)/devices')
KINDS = {'GPS': 'GPS', 'WIFI': 'WIFI', 'WI-FI': 'WIFI', 'LBS': 'LBS'}


# ----------------------------------------------------------------------------------------- errors
class One2trackError(Exception):
    """The message is Dutch and safe to show: it never holds the password or a location."""


class LoginFailed(One2trackError):
    """Wrong user name or password. Never retry this by itself: the account could get locked."""


class PortalChanged(One2trackError):
    """The portal answered something we do not understand."""


class Unreachable(One2trackError):
    """Network trouble or an error at One2track; trying again later may help."""


class SlowDown(Unreachable):
    """One2track asked us to slow down."""

    def __init__(self, wait):
        super().__init__('One2track vraagt om minder vaak op te vragen.')
        self.wait = wait


# ----------------------------------------------------------------------------------------- html
@dataclass
class Form:
    action: str
    fields: list = field(default_factory=list)      # attributes of each input/button, in page order


class _Forms(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms, self._open = [], None

    def handle_starttag(self, tag, attrs):
        attrs = {k: v or '' for k, v in attrs}
        if tag == 'form':
            self._open = Form(attrs.get('action', ''))
            self.forms.append(self._open)
        elif self._open is not None and tag in ('input', 'button'):
            attrs.setdefault('type', 'submit' if tag == 'button' else 'text')
            self._open.fields.append(attrs)

    def handle_endtag(self, tag):
        if tag == 'form':
            self._open = None


def login_form(html):
    """The form with a password box, or None when the page is no login page."""
    parser = _Forms()
    parser.feed(html)
    for form in parser.forms:
        if any(f['type'].lower() == 'password' and f.get('name') for f in form.fields):
            return form
    return None


def fill_login(form, username, password):
    """What a browser would send. The hidden fields hold the token that protects the form, so they go along.
    Boxes that are not ticked stay that way: agreeing to something is up to the owner."""
    kinds = [f['type'].lower() for f in form.fields]
    secret = kinds.index('password')
    names = [i for i in range(secret) if kinds[i] in ('text', 'email', 'tel') and form.fields[i].get('name')]
    if not names:
        raise PortalChanged('De inlogpagina van One2track ziet er anders uit dan verwacht.')
    data, sent_button = [], False
    for i, (kind, attrs) in enumerate(zip(kinds, form.fields)):
        if not attrs.get('name') or kind in ('button', 'reset', 'image', 'file'):
            continue
        if kind in ('checkbox', 'radio') and 'checked' not in attrs:
            continue
        if kind == 'submit':
            if sent_button:
                continue
            sent_button = True
        value = username if i == names[-1] else password if i == secret else attrs.get('value', '')
        data.append((attrs['name'], value))
    return data


# ----------------------------------------------------------------------------------------- positions
@dataclass
class Fix:
    lat: float
    lon: float
    at: Optional[float]               # when the watch was there (epoch seconds); None = unknown notation
    stamp: str                        # the time as One2track wrote it: another value means a new position
    kind: str                         # GPS, WIFI, LBS (phone masts) or ?
    battery: Optional[int]


def parse_time(value, now):
    """Epoch seconds, or None when we do not know the notation. A time without a zone is read both as UTC and as
    local time; the most recent one that is not in the future wins."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if re.fullmatch(r'\d{10}(\d{3})?(\.\d+)?', text):
        number = float(text)
        return number / 1000 if number > 1e11 else number
    text = re.sub(r'\s*(Z|UTC)$', '+00:00', text)
    moment = None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        for notation in ('%Y-%m-%d %H:%M:%S %z', '%d-%m-%Y %H:%M:%S', '%d-%m-%Y %H:%M', '%d/%m/%Y %H:%M:%S'):
            try:
                moment = datetime.strptime(text, notation)
                break
            except ValueError:
                pass
    if moment is None:
        return None
    if moment.tzinfo:
        return moment.timestamp()
    options = [moment.replace(tzinfo=timezone.utc).timestamp(), moment.timestamp()]
    return max([t for t in options if t <= now + 90] or [min(options)])


def read_fix(watch, now):
    """The last known position of a watch from One2track.watches(), or None when there is none."""
    loc = watch.get('last_location') or {}
    try:
        lat, lon = float(loc['latitude']), float(loc['longitude'])
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)) or (lat == 0 and lon == 0):
        return None
    stamp = loc.get('last_location_update') or loc.get('last_communication')
    kind = str(loc.get('location_type') or watch.get('status') or '').upper()
    try:
        battery = round(float(loc.get('battery_percentage')))
    except (TypeError, ValueError):
        battery = None
    return Fix(lat, lon, parse_time(stamp, now), str(stamp or f'{lat},{lon}'), KINDS.get(kind, '?'), battery)


def distance_m(a, b):
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000.0 * math.asin(math.sqrt(h))


# ----------------------------------------------------------------------------------------- portal
@dataclass
class Page:
    status: int
    url: str
    body: str


def _asked_delay(retry_after):
    """The Retry-After header in seconds. It is a number or a date; without a usable one we wait five minutes."""
    text = (retry_after or '').strip()
    if text.isdigit():
        return int(text)
    try:
        return max(0, math.ceil(parsedate_to_datetime(text).timestamp() - time.time()))
    except (TypeError, ValueError):
        return 300


def _account_in(page):
    return ACCOUNT_RE.search(page.url) or ACCOUNT_RE.search(page.body)


def _origin(url):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or {'https': 443, 'http': 80}.get(parts.scheme)


class _StayOnPortal(urllib.request.HTTPRedirectHandler):
    """Follow redirects within the portal only."""

    def __init__(self, origin):
        self.origin = origin

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _origin(newurl) != self.origin:
            raise PortalChanged('One2track stuurt door naar een andere site. Voor de zekerheid stop ik hier.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class One2track:
    def __init__(self, username, password, base_url=BASE_URL):
        self.origin = _origin(base_url)
        if self.origin[0] != 'https' and self.origin[1] != '127.0.0.1':     # plain http only for the tests
            raise ValueError('One2track alleen via https')
        self.base = base_url.rstrip('/')
        self.username, self.password = username, password
        self.account = None           # the name in /users/<account>/devices; None = not logged in
        self.logins = 0

    def _fetch(self, url, data=None, accept='text/html'):
        url = urllib.parse.urljoin(self.base + '/', url)
        if _origin(url) != self.origin:                                     # never send the login anywhere else
            raise PortalChanged('One2track verwijst naar een andere site. Voor de zekerheid stop ik hier.')
        body = None if data is None else urllib.parse.urlencode(data).encode()
        request = urllib.request.Request(url, data=body, headers={
            'User-Agent': USER_AGENT, 'Accept': accept, 'Accept-Language': 'nl'})
        try:
            with self._opener.open(request, timeout=TIMEOUT_SEC) as reply:
                page = Page(reply.status, reply.geturl(), reply.read(MAX_BODY).decode('utf-8', 'replace'))
        except urllib.error.HTTPError as reply:
            retry_after = reply.headers.get('Retry-After')
            if reply.code == 429 or (reply.code == 503 and retry_after):
                raise SlowDown(_asked_delay(retry_after)) from None
            if reply.code >= 500:
                raise Unreachable(f'One2track heeft een storing (fout {reply.code}).') from None
            page = Page(reply.code, reply.geturl() or url, reply.read(MAX_BODY).decode('utf-8', 'replace'))
        except (OSError, http.client.HTTPException) as problem:             # URLError and timeouts are OSErrors
            raise Unreachable('One2track is niet bereikbaar.') from problem
        return page

    def login(self):
        self.account = None
        self.logins += 1
        self._opener = urllib.request.build_opener(
            _StayOnPortal(self.origin), urllib.request.HTTPCookieProcessor(CookieJar()))
        page = self._fetch(LOGIN_PATH)
        form = login_form(page.body)
        if form is None:
            raise PortalChanged('De inlogpagina van One2track ziet er anders uit dan verwacht.')
        page = self._fetch(urllib.parse.urljoin(page.url, form.action),
                           fill_login(form, self.username, self.password))
        if login_form(page.body) is not None:
            raise LoginFailed('One2track weigert deze login. Klopt de gebruikersnaam of het wachtwoord niet?')
        if page.status >= 400:
            raise PortalChanged(f'Inloggen bij One2track lukt niet (fout {page.status}).')
        found = _account_in(page) or _account_in(self._fetch('/'))
        self.account = urllib.parse.unquote(found.group(1)) if found else self.username

    def look(self, path=None, accept='text/html'):
        """Read a page behind the login, the list of watches by default. Logs in (again) when that is needed."""
        for _ in range(2):
            if self.account is None:
                self.login()
            page = self._fetch(path or f'/users/{urllib.parse.quote(self.account, safe="")}/devices', accept=accept)
            if page.status != 401 and login_form(page.body) is None:
                return page
            self.account = None                                             # the session has expired
        raise PortalChanged('One2track blijft om een nieuwe login vragen.')

    def watches(self):
        """The watches on this account, as the portal describes them."""
        page = self.look(accept='application/json')
        try:
            data = json.loads(page.body) if page.status == 200 else None
        except ValueError:
            data = None
        if isinstance(data, dict):
            data = data.get('devices')
        if not isinstance(data, list):
            raise PortalChanged(f'One2track gaf geen lijst met horloges terug (antwoord {page.status}). '
                                'Log eens in op www.one2trackgps.com: misschien moet je daar iets bevestigen.')
        return [w.get('device', w) for w in data if isinstance(w, dict)]
