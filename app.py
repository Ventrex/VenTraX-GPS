"""
VenTrax - Real-time GPS hunting game
WebSockets: native gevent-websocket (fixes the threading/greenlet conflict)
"""
import os, json, random, string, math, time, threading, io, base64, html, mimetypes, ipaddress, secrets, re, socket
from datetime import datetime, timedelta, timezone
from functools import wraps, lru_cache
from zipfile import ZipFile, BadZipFile

from flask import (Flask, render_template, request, redirect, url_for,
                   flash, jsonify, send_from_directory, send_file, session)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import text as sql_text
from sqlalchemy.exc import IntegrityError
from flask_login import (LoginManager, UserMixin, login_user, logout_user,
                         login_required, current_user)
from flask_mail import Mail, Message
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from itsdangerous import URLSafeTimedSerializer
from PIL import Image, ImageDraw
import qrcode
from qrcode.image.styledpil import StyledPilImage
import requests as http_requests
import vxpush

# gevent-websocket (NOT flask-sock â€” that causes greenlet threading conflicts)
import gevent
from gevent.queue import Full, Queue
from geventwebsocket import WebSocketError
from geventwebsocket.handler import WebSocketHandler

# â”€â”€ App â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'venfaye-dev-secret-change-in-prod')
_db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'venfaye.db')
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', f'sqlite:///{_db_path}')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER']  = os.path.join(os.path.dirname(__file__), 'static', 'uploads')
app.config['BG_FOLDER']      = os.path.join(os.path.dirname(__file__), 'static', 'backgrounds')
app.config['MAX_CONTENT_LENGTH'] = 8 * 1024 * 1024

# Mail config â€” set via environment variables or .env
app.config['MAIL_SERVER']   = os.environ.get('MAIL_SERVER',   'smtp.gmail.com')
app.config['MAIL_PORT']     = int(os.environ.get('MAIL_PORT', '587'))
app.config['MAIL_USE_TLS']  = os.environ.get('MAIL_USE_TLS', 'true').lower() == 'true'
app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME', '')
app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD', '')
app.config['MAIL_DEFAULT_SENDER'] = os.environ.get('MAIL_DEFAULT_SENDER', 'noreply@venfaye.nl')
app.config['BASE_URL'] = os.environ.get('BASE_URL', os.environ.get('APP_URL', 'http://localhost:5001'))

# Cloudflare Turnstile (bot protection on registration) - see docs/CLOUDFLARE_SECURITY.md.
# Leave TURNSTILE_SECRET_KEY empty for local dev: the check is then skipped (logged loudly)
# instead of locking registration entirely.
app.config['TURNSTILE_SITE_KEY']   = os.environ.get('TURNSTILE_SITE_KEY', '')
app.config['TURNSTILE_SECRET_KEY'] = os.environ.get('TURNSTILE_SECRET_KEY', '')

# Extra CIDRs (comma-separated) to trust for CF-Connecting-IP, on top of Cloudflare's own
# ranges - e.g. a local reverse proxy sitting between Cloudflare and this app. Never trust
# X-Forwarded-For; only Cloudflare's own header, and only from a verified hop.
app.config['TRUSTED_PROXY_CIDRS'] = [c.strip() for c in os.environ.get('TRUSTED_PROXY_CIDRS', '').split(',') if c.strip()]

ALLOWED_IMG   = {'png', 'jpg', 'jpeg', 'webp'}
ALLOWED_AUDIO = {'webm', 'ogg', 'mp3', 'm4a', 'wav'}
AUDIO_FOLDER  = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'audio')
# Code chars â€” no confusable chars (0/O, 1/I/L, 2/Z, 5/S, 6/G, 8/B)
CODE_CHARS = 'ACDEFHJKMNPQRTUVWXY3479'

for _d in [app.config['UPLOAD_FOLDER'], app.config['BG_FOLDER'],
           os.path.join(os.path.dirname(__file__), 'instance'),
           os.path.join(os.path.dirname(__file__), 'logs'),
           os.path.join(os.path.dirname(__file__), 'static', 'qr'),
           os.path.join(os.path.dirname(__file__), 'static', 'fonts')]:
    os.makedirs(_d, exist_ok=True)

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message = 'Log in om verder te gaan.'
mail = Mail(app)
serializer = URLSafeTimedSerializer(app.config['SECRET_KEY'])

# â”€â”€ Client IP (Cloudflare-aware) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# Cloudflare's published IPv4/IPv6 ranges (https://www.cloudflare.com/ips/).
# Update this list if Cloudflare changes it - see docs/CLOUDFLARE_SECURITY.md.
CLOUDFLARE_IP_RANGES = [
    '173.245.48.0/20', '103.21.244.0/22', '103.22.200.0/22', '103.31.4.0/22',
    '141.101.64.0/18', '108.162.192.0/18', '190.93.240.0/20', '188.114.96.0/20',
    '197.234.240.0/22', '198.41.128.0/17', '162.158.0.0/15', '104.16.0.0/13',
    '104.24.0.0/14', '172.64.0.0/13', '131.0.72.0/22',
    '2400:cb00::/32', '2606:4700::/32', '2803:f800::/32', '2405:b500::/32',
    '2405:8100::/32', '2a06:98c0::/29', '2c0f:f248::/32',
]

def _parse_cidrs(cidrs):
    nets = []
    for c in cidrs:
        try:
            nets.append(ipaddress.ip_network(c, strict=False))
        except ValueError:
            app.logger.warning(f"Ignoring invalid CIDR in trusted-proxy config: {c!r}")
    return nets

_CLOUDFLARE_NETWORKS = _parse_cidrs(CLOUDFLARE_IP_RANGES)

def _trusted_forwarder_networks():
    return _CLOUDFLARE_NETWORKS + _parse_cidrs(app.config['TRUSTED_PROXY_CIDRS'])

def get_client_ip():
    """Real client IP, Cloudflare-aware.

    Only trusts the CF-Connecting-IP header when the request's actual TCP peer
    (request.remote_addr - not spoofable by the client) is itself a known
    Cloudflare edge IP, or an operator-configured trusted proxy (TRUSTED_PROXY_CIDRS).
    Otherwise - e.g. the app is reachable directly, bypassing Cloudflare - falls back to
    the real peer address and never trusts X-Forwarded-For for security decisions.
    """
    peer = request.remote_addr
    if peer:
        try:
            peer_ip = ipaddress.ip_address(peer)
            if any(peer_ip in net for net in _trusted_forwarder_networks()):
                cf_ip = request.headers.get('CF-Connecting-IP', '').strip()
                if cf_ip:
                    try:
                        ipaddress.ip_address(cf_ip)  # validate it's a real IP, not garbage
                        return cf_ip
                    except ValueError:
                        pass
        except ValueError:
            pass
    return peer or 'unknown'

# Stoere schuilnamen pool
CODENAMES_HUNTERS = [
    'Batman','Wolverine','Inspector Gadget','James Bond','Terminator',
    'RoboCop','Snake Eyes','Ghost Rider','Punisher','Nick Fury',
    'John Wick','El Diablo','Dredd','Hawkeye','Falcon',
]
CODENAMES_RUNNERS = [
    'Deadpool','Blade Runner','Flash','Quicksilver','Nightcrawler',
    'Phantom','Shadow','Ghost','Specter','Venom',
    'Black Panther','Spiderman','Neo','Trinity','Morpheus',
]

# â”€â”€ WebSocket Hub â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

BADGE_DEFS = {
    # FontAwesome icon names. Keep these ASCII to avoid broken emoji encoding.
    'first_catch':    {'icon': 'fa-crosshairs', 'name': 'Eerste Vangst', 'desc': 'Je eerste runner gepakt'},
    'hunter_x5':      {'icon': 'fa-trophy', 'name': 'Jager Elite', 'desc': '5 runners gepakt in totaal'},
    'hunter_x20':     {'icon': 'fa-crown', 'name': 'Meesterjager', 'desc': '20 runners gepakt in totaal'},
    'speed_hunter':   {'icon': 'fa-bolt', 'name': 'Bliksemjager', 'desc': 'Runner gepakt binnen 15 min'},
    'targetmaster':   {'icon': 'fa-bullseye', 'name': 'Targetmaster', 'desc': '5 targets succesvol ingezet'},
    'survivor':       {'icon': 'fa-person-running', 'name': 'Overlever', 'desc': 'Eerste spel gewonnen als runner'},
    'ghost':          {'icon': 'fa-eye-slash', 'name': 'Spook', 'desc': 'Offline knop 3x gebruikt in 1 spel'},
    'speedster_warn': {'icon': 'fa-triangle-exclamation', 'name': 'Te Snel!', 'desc': 'Meer dan 20 km/u geregistreerd'},
    'first_game':     {'icon': 'fa-gamepad', 'name': 'Eerste Spel', 'desc': 'Je eerste VenTrax spel gespeeld'},
    'sharpshooter':   {'icon': 'fa-user-check', 'name': 'Scherpschutter', 'desc': 'Echte naam correct geraden'},
    'veteran':        {'icon': 'fa-star', 'name': 'Veteraan', 'desc': '10 spellen gespeeld'},
    'legend':         {'icon': 'fa-star-of-life', 'name': 'Legende', 'desc': '50 spellen gespeeld'},
    'point_machine':  {'icon': 'fa-coins', 'name': 'Puntenmachine', 'desc': '1000 punten totaal behaald'},
    'marathon':       {'icon': 'fa-route', 'name': 'Marathon', 'desc': '50km gelopen in alle spellen samen'},
    'photographer':   {'icon': 'fa-camera', 'name': 'Fotograaf', 'desc': '10 fotos geplaatst'},
    'emergency':      {'icon': 'fa-triangle-exclamation', 'name': 'Noodknop', 'desc': 'Noodknop gebruikt'},
    'chatty':         {'icon': 'fa-comments', 'name': 'Babbelaar', 'desc': '50 chatberichten gestuurd'},
    'loot_first':     {'icon': 'fa-box-open', 'name': 'Eerste Dropbox', 'desc': 'Je eerste dropbox geopend'},
    'loot_x10':       {'icon': 'fa-boxes-stacked', 'name': 'Verzamelaar', 'desc': '10 dropboxes geopend'},
    'loot_rare':      {'icon': 'fa-gem', 'name': 'Zeldzame Vondst', 'desc': 'Een zeldzame dropbox-beloning gevonden'},
}

def award_badge(user_id, badge_type, game_id=None):
    """Award a badge if not already earned. Returns True if newly awarded."""
    with db.session.no_autoflush:
        existing = Badge.query.filter_by(user_id=user_id, badge_type=badge_type).first()
        if existing:
            return False
        badge = Badge(user_id=user_id, badge_type=badge_type, game_id=game_id)
        db.session.add(badge)
        return True

def check_badges_after_game(user_id, game_id):
    """Check and award all applicable badges after a game."""
    user = User.query.get(user_id)
    if not user: return []
    new_badges = []
    # Games played
    if user.total_games >= 1  and award_badge(user_id, 'first_game',   game_id): new_badges.append('first_game')
    if user.total_games >= 10 and award_badge(user_id, 'veteran',      game_id): new_badges.append('veteran')
    if user.total_games >= 50 and award_badge(user_id, 'legend',       game_id): new_badges.append('legend')
    # Points
    if user.total_points >= 1000 and award_badge(user_id, 'point_machine', game_id): new_badges.append('point_machine')
    # Distance (km)
    if user.total_distance >= 50000 and award_badge(user_id, 'marathon', game_id): new_badges.append('marathon')
    # Catches
    if user.runners_caught >= 1  and award_badge(user_id, 'first_catch', game_id): new_badges.append('first_catch')
    if user.runners_caught >= 5  and award_badge(user_id, 'hunter_x5',   game_id): new_badges.append('hunter_x5')
    if user.runners_caught >= 20 and award_badge(user_id, 'hunter_x20',  game_id): new_badges.append('hunter_x20')
    # Runner wins
    if user.runner_wins >= 1 and award_badge(user_id, 'survivor', game_id): new_badges.append('survivor')
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
    return new_badges

class WSHub:
    """Live messages to the phones in a game. Every phone has its own queue and writer, so a phone that sleeps or has
    a bad connection never holds up the others. A message may get lost: the screens refresh themselves as well."""
    QUEUE = 50
    SEND_SEC = 10

    def __init__(self):
        self._rooms = {}                                # code -> {ws: (user id, queue, writer)}

    def join(self, code, ws, user_id=None):
        """Returns the queue of this phone."""
        box = Queue(self.QUEUE)
        self._rooms.setdefault(code, {})[ws] = (user_id, box, gevent.spawn(self._write, code, ws, box))
        return box

    def leave(self, code, ws):
        room = self._rooms.get(code, {})
        writer = room.pop(ws, (None, None, None))[2]
        if not room:
            self._rooms.pop(code, None)
        if writer and writer is not gevent.getcurrent():
            writer.kill(block=False)

    def broadcast(self, code, event, data, only=None):
        """only: ids of the players who may get it (a team chat, say); left out: everybody in the game."""
        msg = json.dumps({'event': event, 'data': data})
        for ws, (user_id, box, _) in list(self._rooms.get(code, {}).items()):
            if only is None or user_id in only:
                try:
                    box.put_nowait(msg)
                except Full:                            # has not read anything for ages
                    self.hang_up(ws)

    def _write(self, code, ws, box):
        while True:
            msg = box.get()
            try:
                with gevent.Timeout(self.SEND_SEC):
                    ws.send(msg)
            except (Exception, gevent.Timeout):
                self.leave(code, ws)
                self.hang_up(ws)
                return

    @staticmethod
    def hang_up(ws):
        """Break the line, also when the phone does not answer any more. Whoever waits for this phone wakes up."""
        try:
            ws.handler.socket.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass

    def count(self, code):
        return len(self._rooms.get(code, {}))

hub = WSHub()

# â”€â”€ WebSocket routes (native gevent-websocket, NO flask-sock) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def log_activity(event, detail=None, user_id=None, game_id=None, flag=False):
    """Write to ActivityLog. Safe to call from anywhere."""
    try:
        ip = get_client_ip() if request else None
    except Exception:
        ip = None
    try:
        uid = user_id or (current_user.id if current_user.is_authenticated else None)
    except Exception:          # called from a background greenlet: there is no request/user
        uid = user_id
    entry = ActivityLog(
        user_id=uid,
        game_id=game_id,
        event=event, detail=detail, ip_address=ip, flag=flag
    )
    db.session.add(entry)
    # Don't commit here â€” let caller commit

WS_SILENT_SEC = 70              # a phone says something every 25 s; silent for longer = gone

@app.route('/ws/<code>', websocket=True)                # without websocket=True Werkzeug refuses every live connection
def ws_game(code):
    ws = request.environ.get('wsgi.websocket')
    if ws is None:
        return 'WebSocket required', 400
    user_id = current_user.id if current_user.is_authenticated else None
    game = Game.query.filter_by(code=code).first()
    plays = bool(user_id and game and GamePlayer.query.filter_by(game_id=game.id, user_id=user_id).first())
    db.session.remove()                                 # stays open for hours: never keep a database connection
    if not plays:
        ws.close()
        return '', 403
    box = hub.join(code, ws, user_id)
    try:
        while True:
            raw = None
            with gevent.Timeout(WS_SILENT_SEC, False):
                raw = ws.receive()
            if raw is None:
                break
            if not box.full():
                box.put_nowait('{"event": "pong"}')
    except WebSocketError:
        pass
    finally:
        hub.leave(code, ws)
        hub.hang_up(ws)
    return ''

@app.route('/ws/news')
def ws_news():
    ws = request.environ.get('wsgi.websocket')
    if ws is None:
        return 'WebSocket required', 400
    hub.join('__news__', ws)
    try:
        while True:
            try:
                raw = ws.receive()
            except WebSocketError:
                break
            if raw is None:
                break
            try:
                msg = json.loads(raw)
                if msg.get('event') == 'ping':
                    ws.send(json.dumps({'event': 'pong'}))
            except Exception:
                pass
    finally:
        hub.leave('__news__', ws)
    return ''

# â”€â”€ Models â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
class SiteSetting(db.Model):
    key   = db.Column(db.String(80), primary_key=True)
    value = db.Column(db.Text, nullable=True)

    @staticmethod
    def get(key, default=None):
        r = SiteSetting.query.get(key)
        return r.value if r else default

    @staticmethod
    def set(key, value):
        r = SiteSetting.query.get(key)
        if r:
            r.value = value
        else:
            db.session.add(SiteSetting(key=key, value=value))
        db.session.commit()


class User(UserMixin, db.Model):
    id              = db.Column(db.Integer, primary_key=True)
    username        = db.Column(db.String(80), unique=True, nullable=False)
    email           = db.Column(db.String(120), unique=True, nullable=True)
    password_hash   = db.Column(db.String(256), nullable=False)
    is_admin        = db.Column(db.Boolean, default=False)
    is_owner        = db.Column(db.Boolean, default=False)
    email_verified  = db.Column(db.Boolean, default=False)
    # New-registration-only gate (see register()). Existing rows default to False
    # (no new column = no new obligation) so no existing account is ever restricted
    # by this. Distinct from email_verified/admin_ban_user's use of it for bans.
    requires_email_verification = db.Column(db.Boolean, default=False)
    created_at      = db.Column(db.DateTime, default=datetime.utcnow)
    total_points    = db.Column(db.Float,   default=0.0)
    hunter_wins     = db.Column(db.Integer, default=0)
    runner_wins     = db.Column(db.Integer, default=0)
    total_games     = db.Column(db.Integer, default=0)
    total_distance  = db.Column(db.Float,   default=0.0)
    runners_caught  = db.Column(db.Integer, default=0)  # for leaderboard
    is_guest        = db.Column(db.Boolean, default=False)
    guest_game_id   = db.Column(db.Integer, nullable=True)
    is_bot          = db.Column(db.Boolean, default=False)   # computer-controlled player (cannot log in)

    games    = db.relationship('GamePlayer', back_populates='user', foreign_keys='GamePlayer.user_id', lazy='dynamic')
    posts    = db.relationship('Post',       back_populates='author', lazy='dynamic')
    articles = db.relationship('NewsArticle', back_populates='author',
                               foreign_keys='NewsArticle.user_id',    lazy='dynamic')

    def set_password(self, pw):   self.password_hash = generate_password_hash(pw)
    def check_password(self, pw): return check_password_hash(self.password_hash, pw)

    @property
    def avatar_letter(self): return self.username[0].upper()

    def get_reset_token(self):
        return serializer.dumps(self.email, salt='pw-reset')

    @staticmethod
    def verify_reset_token(token, max_age=3600):
        try:
            email = serializer.loads(token, salt='pw-reset', max_age=max_age)
        except Exception:
            return None
        return User.query.filter_by(email=email).first()

    def get_verify_token(self):
        return serializer.dumps(self.email, salt='email-verify')


class Game(db.Model):
    id                  = db.Column(db.Integer, primary_key=True)
    name                = db.Column(db.String(120), nullable=False)
    code                = db.Column(db.String(6),   unique=True, nullable=False)
    creator_id          = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    status              = db.Column(db.String(20), default='lobby')  # lobby/active/finished
    difficulty          = db.Column(db.String(10), default='custom')
    points_multiplier   = db.Column(db.Float, default=1.0)     # kept for old rows; = runner multiplier on new games
    hunter_multiplier   = db.Column(db.Float, nullable=True)   # points per metre/catch for hunters
    runner_multiplier   = db.Column(db.Float, nullable=True)   # ... for runners (fair: harder for you = more points)

    def multiplier_for(self, role):
        m = self.hunter_multiplier if role == 'hunter' else self.runner_multiplier
        return m if m is not None else (self.points_multiplier or 1.0)

    # Basic
    duration_minutes    = db.Column(db.Integer, default=120)
    headstart_minutes   = db.Column(db.Integer, default=5)

    # Hunter
    hunter_interval_sec = db.Column(db.Integer, default=600)
    target_enabled      = db.Column(db.Boolean, default=True)
    target_duration_sec = db.Column(db.Integer, default=300)
    target_cooldown_sec = db.Column(db.Integer, default=600)
    target_uses_per_runner = db.Column(db.Integer, default=0)  # 0 = unlimited

    # Runner
    runner_interval_sec = db.Column(db.Integer, nullable=True)
    show_distance       = db.Column(db.Boolean, default=False)
    offline_uses        = db.Column(db.Integer, default=1)   # how many offline buttons per runner
    max_offline_sec     = db.Column(db.Integer, default=120)
    offline_button      = db.Column(db.Boolean, default=True)
    team_mode           = db.Column(db.Boolean, default=False)
    live_tracking       = db.Column(db.Boolean, default=False)
    pause_allowed       = db.Column(db.Boolean, default=True)
    max_pause_sec       = db.Column(db.Integer, default=120)

    # Special features
    feat_hacker         = db.Column(db.Boolean, default=False)
    feat_glitch         = db.Column(db.Boolean, default=False)
    feat_photo_missions = db.Column(db.Boolean, default=False)
    feat_emergency      = db.Column(db.Boolean, default=True)
    speed_limit_kmh     = db.Column(db.Float, default=15.0)  # above this, points reduced
    bike_allowed        = db.Column(db.Boolean, default=False)

    created_at       = db.Column(db.DateTime, default=datetime.utcnow)
    started_at       = db.Column(db.DateTime, nullable=True)
    ended_at         = db.Column(db.DateTime, nullable=True)
    countdown_until  = db.Column(db.DateTime, nullable=True)  # 5s countdown before start

    creator = db.relationship('User', foreign_keys=[creator_id])
    players = db.relationship('GamePlayer',   back_populates='game', lazy='dynamic', cascade='all, delete-orphan')
    posts   = db.relationship('Post',         back_populates='game', lazy='dynamic', cascade='all, delete-orphan')
    targets = db.relationship('Target',       back_populates='game', lazy='dynamic', cascade='all, delete-orphan')
    location_pings = db.relationship('LocationPing', back_populates='game', lazy='dynamic', cascade='all, delete-orphan')

    @property
    def effective_elapsed(self):
        if not self.started_at: return 0
        elapsed = (datetime.utcnow() - self.started_at).total_seconds()
        pause_state = get_game_pause_state(self)
        paused_sec = float(pause_state.get('total_paused_sec') or 0)
        if pause_state.get('active') and pause_state.get('paused_since'):
            try:
                paused_sec += max(0, (datetime.utcnow() - datetime.fromisoformat(pause_state['paused_since'])).total_seconds())
            except Exception:
                pass
        return max(0, elapsed - paused_sec)

    @property
    def is_headstart_over(self):
        return self.effective_elapsed > self.headstart_minutes * 60

    @property
    def is_finished(self):
        if not self.started_at: return False
        return self.effective_elapsed > self.duration_minutes * 60

    @property
    def progress_pct(self):
        if not self.started_at or self.duration_minutes == 0: return 0
        return min(100, self.effective_elapsed / (self.duration_minutes * 60) * 100)


class GamePlayer(db.Model):
    id               = db.Column(db.Integer, primary_key=True)
    game_id          = db.Column(db.Integer, db.ForeignKey('game.id'), nullable=False)
    user_id          = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    role             = db.Column(db.String(10), nullable=False)
    codename         = db.Column(db.String(40), nullable=True)  # random alias
    real_name_revealed = db.Column(db.Boolean, default=False)   # hunters can unmask
    is_ready         = db.Column(db.Boolean,  default=False)
    gps_enabled      = db.Column(db.Boolean,  default=False)
    camera_enabled   = db.Column(db.Boolean,  default=False)
    is_caught        = db.Column(db.Boolean,  default=False)
    caught_by        = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    caught_at        = db.Column(db.DateTime, nullable=True)
    points           = db.Column(db.Float,    default=0.0)
    distance         = db.Column(db.Float,    default=0.0)
    last_lat         = db.Column(db.Float,    nullable=True)
    last_lon         = db.Column(db.Float,    nullable=True)
    last_accuracy    = db.Column(db.Float,    nullable=True)
    last_speed_ms    = db.Column(db.Float,    nullable=True)  # m/s from GPS
    last_seen        = db.Column(db.DateTime, nullable=True)
    max_lives        = db.Column(db.Integer, nullable=True)  # NULL = role default, until start
    lives_left       = db.Column(db.Integer, nullable=True)
    last_hit_at      = db.Column(db.DateTime, nullable=True)
    last_shot_at     = db.Column(db.DateTime, nullable=True)
    last_gps_at      = db.Column(db.DateTime, nullable=True)   # time of the last real location update
    joined_at        = db.Column(db.DateTime, default=datetime.utcnow)
    bot_difficulty   = db.Column(db.String(8), nullable=True)
    bot_pace         = db.Column(db.String(8), nullable=True)
    persona_id       = db.Column(db.Integer, nullable=True)     # chosen ThemePersona (looks only, no effect on play)

    # Offline system
    offline_uses_left  = db.Column(db.Integer, default=1)
    is_offline         = db.Column(db.Boolean, default=False)
    offline_since      = db.Column(db.DateTime, nullable=True)

    # Pause
    is_paused          = db.Column(db.Boolean, default=False)
    paused_since       = db.Column(db.DateTime, nullable=True)
    total_paused_sec   = db.Column(db.Integer,  default=0)
    pause_reason       = db.Column(db.String(200), nullable=True)

    # Target cooldown (per hunter)
    target_used_at     = db.Column(db.DateTime, nullable=True)
    target_uses_on     = db.Column(db.Text, default='{}')  # JSON {runner_id: count}

    # Special abilities used
    hacker_active      = db.Column(db.Boolean, default=False)
    hacker_until       = db.Column(db.DateTime, nullable=True)

    # Emergency
    emergency_at       = db.Column(db.DateTime, nullable=True)

    game        = db.relationship('Game', back_populates='players')
    user        = db.relationship('User', back_populates='games', foreign_keys=[user_id])
    caught_user = db.relationship('User', foreign_keys=[caught_by])


class Target(db.Model):
    id           = db.Column(db.Integer, primary_key=True)
    game_id      = db.Column(db.Integer, db.ForeignKey('game.id'), nullable=False)
    hunter_id    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    runner_id    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    activated_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at   = db.Column(db.DateTime, nullable=True)
    is_active    = db.Column(db.Boolean,  default=True)
    game   = db.relationship('Game', back_populates='targets')
    hunter = db.relationship('User', foreign_keys=[hunter_id])
    runner = db.relationship('User', foreign_keys=[runner_id])


class LocationPing(db.Model):
    """Throttled GPS breadcrumb trail per player, used to sketch each player's
    route in the end-of-game summary email. Not every raw update is stored -
    see _maybe_log_location_ping() - to keep the table from growing unbounded."""
    id          = db.Column(db.Integer, primary_key=True)
    game_id     = db.Column(db.Integer, db.ForeignKey('game.id'), nullable=False)
    user_id     = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    lat         = db.Column(db.Float, nullable=False)
    lon         = db.Column(db.Float, nullable=False)
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow)
    game = db.relationship('Game', back_populates='location_pings')


class Post(db.Model):
    id             = db.Column(db.Integer, primary_key=True)
    game_id        = db.Column(db.Integer, db.ForeignKey('game.id'), nullable=False)
    user_id        = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    caption        = db.Column(db.String(500), nullable=True)
    image_filename = db.Column(db.String(256), nullable=True)
    audio_filename = db.Column(db.String(256), nullable=True)
    lat            = db.Column(db.Float, nullable=True)
    lon            = db.Column(db.Float, nullable=True)
    share_location = db.Column(db.Boolean, default=False)
    mission_id     = db.Column(db.Integer, nullable=True)  # linked photo mission
    approved       = db.Column(db.Boolean, nullable=True)  # None=pending, True/False
    points_awarded = db.Column(db.Float, default=0.0)
    created_at     = db.Column(db.DateTime, default=datetime.utcnow)
    likes          = db.Column(db.Integer,  default=0)
    game   = db.relationship('Game', back_populates='posts')
    author = db.relationship('User', back_populates='posts')
    liked_by = db.relationship('PostLike', back_populates='post',
                               lazy='dynamic', cascade='all, delete-orphan')


class PostLike(db.Model):
    id      = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('post.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    post    = db.relationship('Post', back_populates='liked_by')


class NewsArticle(db.Model):
    id             = db.Column(db.Integer, primary_key=True)
    user_id        = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title          = db.Column(db.String(200), nullable=False)
    content        = db.Column(db.Text, nullable=False)
    image_filename = db.Column(db.String(256), nullable=True)
    photo_consent  = db.Column(db.Boolean, default=False)
    status         = db.Column(db.String(20), default='pending')
    approved_by    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    approved_at    = db.Column(db.DateTime, nullable=True)
    created_at     = db.Column(db.DateTime, default=datetime.utcnow)
    likes          = db.Column(db.Integer,  default=0)
    author   = db.relationship('User', foreign_keys=[user_id], back_populates='articles')
    approver = db.relationship('User', foreign_keys=[approved_by])
    liked_by = db.relationship('NewsLike', back_populates='article',
                               lazy='dynamic', cascade='all, delete-orphan')


class NewsLike(db.Model):
    id         = db.Column(db.Integer, primary_key=True)
    article_id = db.Column(db.Integer, db.ForeignKey('news_article.id'), nullable=False)
    user_id    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    article    = db.relationship('NewsArticle', back_populates='liked_by')

class Report(db.Model):
    """Player bug reports, tips, ideas."""
    id          = db.Column(db.Integer, primary_key=True)
    user_id     = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    type        = db.Column(db.String(20), default='bug')  # bug/tip/idea/cheat
    title       = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    game_code   = db.Column(db.String(6), nullable=True)
    status      = db.Column(db.String(20), default='open')  # open/reviewing/resolved/closed
    admin_note  = db.Column(db.Text, nullable=True)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)
    resolved_at = db.Column(db.DateTime, nullable=True)
    author      = db.relationship('User', foreign_keys=[user_id])


class ActivityLog(db.Model):
    """Audit log for admin / anti-cheat monitoring."""
    id          = db.Column(db.Integer, primary_key=True)
    user_id     = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    game_id     = db.Column(db.Integer, db.ForeignKey('game.id'), nullable=True)
    event       = db.Column(db.String(60), nullable=False)
    detail      = db.Column(db.Text, nullable=True)
    ip_address  = db.Column(db.String(45), nullable=True)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)
    flag        = db.Column(db.Boolean, default=False)   # flagged as suspicious
    user        = db.relationship('User', foreign_keys=[user_id])


class Changelog(db.Model):
    """Public-facing changelog entries."""
    id          = db.Column(db.Integer, primary_key=True)
    version     = db.Column(db.String(20), nullable=False)   # e.g. "1.5.0"
    title       = db.Column(db.String(200), nullable=False)
    body        = db.Column(db.Text, nullable=False)          # markdown-ish
    type        = db.Column(db.String(20), default='update')  # update/fix/feature/security
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)
    published   = db.Column(db.Boolean, default=True)



class ChatMessage(db.Model):
    id         = db.Column(db.Integer, primary_key=True)
    game_id    = db.Column(db.Integer, db.ForeignKey('game.id'), nullable=False)
    user_id    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    team       = db.Column(db.String(10), nullable=False)  # 'hunter'/'runner'/'all'
    message    = db.Column(db.String(500), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    author     = db.relationship('User', foreign_keys=[user_id])



class GameCatalog(db.Model):
    """Platform game registry â€” each entry is a playable game type."""
    id          = db.Column(db.Integer, primary_key=True)
    slug        = db.Column(db.String(40), unique=True, nullable=False)  # e.g. 'ventrax'
    name        = db.Column(db.String(80), nullable=False)               # e.g. 'VenTrax'
    tagline     = db.Column(db.String(200), nullable=True)
    description = db.Column(db.Text, nullable=True)
    icon        = db.Column(db.String(40), default='fa-crosshairs')      # FontAwesome icon
    color       = db.Column(db.String(20), default='#e11d48')
    logo_file   = db.Column(db.String(120), nullable=True)               # static/img/<file>
    is_active   = db.Column(db.Boolean, default=True)
    coming_soon = db.Column(db.Boolean, default=False)
    sort_order  = db.Column(db.Integer, default=0)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)

class Badge(db.Model):
    """Achievement badges earned by players."""
    id          = db.Column(db.Integer, primary_key=True)
    user_id     = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    badge_type  = db.Column(db.String(40), nullable=False)  # e.g. 'first_catch', 'speedster'
    earned_at   = db.Column(db.DateTime, default=datetime.utcnow)
    game_id     = db.Column(db.Integer, db.ForeignKey('game.id'), nullable=True)
    user        = db.relationship('User', foreign_keys=[user_id])

# -- Sound themes (admin-managed) ----------------------------------------------
# Every game event that can make a sound. `synth` names the built-in fallback that
# plays when a theme has no uploaded clip for the event, so a brand new theme
# already works. Order here is the order shown in the admin portal.
SOUND_EVENTS = [
    ('snowball_hit', 'Acties', 'Sneeuwbal raak', 'Virtuele sneeuwbal heeft een hunter geraakt.', False),
    ('snowball_miss', 'Acties', 'Sneeuwbal mis', 'Virtuele sneeuwbal heeft niemand geraakt.', False),
    ('life_hit', 'Gevaar', 'Leven verloren', 'Waarschuwing wanneer een speler een leven verliest.', False),
    ('gps_lost', 'Gevaar', 'GPS onderbroken', 'Locatie of verbinding is onderbroken.', False),
    # key, group, label, description, loop
    ('intro',        'Spelverloop', 'Start van het spel',            'Muziek bij het aftellen en de eerste minuten (bv. je 28-seconden muziekje).', False),
    ('countdown_tick','Spelverloop','Aftellen 3-2-1',               'Korte tik bij elke seconde van het aftellen.', False),
    ('go',           'Spelverloop', 'Echte start: Hunters zoeken',   'Voorsprong is voorbij, de Hunters mogen gaan zoeken.', False),
    ('end',          'Spelverloop', 'Einde van het spel',            'Het spel is afgelopen.', False),
    ('end_win',      'Spelverloop', 'Einde: gewonnen',               'Optioneel: speelt i.p.v. "Einde" als jouw team wint.', False),
    ('end_lose',     'Spelverloop', 'Einde: verloren',               'Optioneel: speelt i.p.v. "Einde" als jouw team verliest.', False),
    ('site_music',   'Sfeer',       'Achtergrondmuziek op de site',  'Speelt zacht en herhaalt zolang je op de site bent (niet in de lobby of tijdens het spel). Zonder eigen muziek speelt de ingebouwde themamuziek of sfeertoon.', True),
    ('ambient',      'Sfeer',       'Sfeergeluid (willekeurig)',     'Sfeergeluiden die af en toe willekeurig worden afgespeeld tijdens het spel.', False),
    ('hunter_near',  'Gevaar',      'Hunter in de buurt',            'Runner: een Hunter is dichtbij (afstand stel je per thema in).', False),
    ('hunter_close', 'Gevaar',      'Hunter heel dichtbij',          'Runner: een Hunter is bijna bij je. Wordt vaker herhaald.', False),
    ('zone_out',     'Gevaar',      'Je loopt buiten de zone',       'Waarschuwing zodra je buiten het speelveld bent.', False),
    ('zone_back',    'Gevaar',      'Terug in de zone',              'Je bent weer binnen het speelveld.', False),
    ('zone_shrink',  'Gevaar',      'Zone wordt kleiner',            'De krimpende zone wordt aangekondigd of gaat in.', False),
    ('speed_warning','Gevaar',      'Niet rennen',                   'Waarschuwing bij te hoge snelheid.', False),
    ('caught',       'Acties',      'Runner gepakt',                 'Iemand is gepakt.', False),
    ('mission_new', 'Acties',      'Nieuwe missie',                 'Er verschijnt een nieuwe missie op de kaart.', False),
    ('mission_done','Acties',      'Missie gelukt',                 'Een runner heeft een missie voltooid.', False),
    ('lootbox_open', 'Acties',      'Lootbox openen',                'Een dropbox/lootbox wordt geopend.', False),
    ('offline_start','Acties',      'Offline knop gebruikt',         'Een Runner gaat offline.', False),
    ('offline_end',  'Acties',      'Offline knop voorbij',          'De offline tijd is afgelopen.', False),
    ('target_start', 'Acties',      'Target knop gebruikt',          'Er is een target gezet.', False),
    ('target_end',   'Acties',      'Target knop voorbij',           'De target-tijd is afgelopen.', False),
    ('power',        'Acties',      'Class power gebruikt',          'Een speciale kracht wordt ingezet.', False),
    ('hazard',       'Acties',      'Val geactiveerd',               'Landmijn, laser of tripwire gaat af.', False),
    ('location_reveal','Acties',    'Locatie gedeeld',               'Hunters krijgen een nieuwe locatie van de runners (runner: jouw locatie is nu bekend).', False),
    ('freeze',       'Acties',      'Bevroren',                      'Een runner is bevroren met de freezegun.', False),
    ('tracked',      'Acties',      'Tracker-dart raak',             'Een runner heeft een tracker: hunters zien hem live.', False),
    ('item',         'Acties',      'Item gebruikt',                 'Een EMP of Medkit wordt gebruikt.', False),
    ('mission_fail', 'Acties',      'Missie mislukt',                'De tijd van een missie is op of de runner stopt ermee.', False),
    ('shelter',      'Acties',      'Schuilkelder',                  'Een runner stapt een schuilkelder in.', False),
    ('pause',        'Overig',      'Pauze',                         'Het spel wordt gepauzeerd.', False),
    ('resume',       'Overig',      'Pauze voorbij',                 'Het spel gaat verder.', False),
    ('chat',         'Overig',      'Chatbericht',                   'Nieuw chatbericht.', False),
    ('photo',        'Overig',      'Nieuwe foto',                   'Nieuwe foto in de feed.', False),
    ('badge',        'Overig',      'Badge behaald',                 'Je hebt een badge verdiend.', False),
    ('emergency',    'Overig',      'Noodknop',                      'Iemand heeft de noodknop gebruikt.', False),
    ('player_left',  'Overig',      'Speler weg',                    'Iemand heeft het spel verlaten.', False),
]
SOUND_EVENT_KEYS = [e[0] for e in SOUND_EVENTS]
SOUND_SKINS = [('classic', 'Standaard (neutraal)'), ('halloween', 'Halloween (eng)'), ('christmas', 'Kerst (feestelijk)')]
ALLOWED_SOUND_EXT = {'mp3', 'ogg', 'wav', 'm4a', 'aac', 'webm'}
SOUND_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'audio', 'themes')


from sqlalchemy import event as _sa_event

@_sa_event.listens_for(Game, 'after_delete')
def _purge_state_of_deleted_game(mapper, connection, target):
    _GROUNDS.pop(target.code, None)
    connection.execute(SiteSetting.__table__.delete().where(SiteSetting.__table__.c.key.in_(game_state_keys(target.id))))


class SoundTheme(db.Model):
    """A named set of sounds (and an optional look) that a game can use."""
    id          = db.Column(db.Integer, primary_key=True)
    slug        = db.Column(db.String(40), unique=True, nullable=False)
    name        = db.Column(db.String(80), nullable=False)
    description = db.Column(db.String(300), nullable=True)
    skin        = db.Column(db.String(20), default='classic')     # visual style: classic / halloween
    synth       = db.Column(db.Boolean, default=True)             # use built-in synth sounds where no clip is uploaded
    volume      = db.Column(db.Integer, default=80)               # master volume 0-100
    near_m      = db.Column(db.Integer, default=100)              # "hunter in de buurt" distance (m)
    close_m     = db.Column(db.Integer, default=30)               # "hunter heel dichtbij" distance (m)
    ambient_min = db.Column(db.Integer, default=45)               # seconds between ambient sounds (min)
    ambient_max = db.Column(db.Integer, default=150)              # ... (max)
    is_default  = db.Column(db.Boolean, default=False)
    # Look & feel of the whole site while this theme is active
    accent      = db.Column(db.String(9),  nullable=True)
    bg_color    = db.Column(db.String(9),  nullable=True)
    font_head   = db.Column(db.String(40), nullable=True)
    font_body   = db.Column(db.String(40), nullable=True)
    font_head_file = db.Column(db.String(120), nullable=True)   # uploaded font (static/fonts), overrides font_head
    font_body_file = db.Column(db.String(120), nullable=True)
    radius      = db.Column(db.Integer,    nullable=True)
    bg_image    = db.Column(db.String(200), nullable=True)   # file in the backgrounds folder
    bg_overlay  = db.Column(db.Integer,    nullable=True)    # 30-95 (% darkening over the image)
    logo        = db.Column(db.String(200), nullable=True)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)
    clips = db.relationship('SoundClip', back_populates='theme', cascade='all, delete-orphan',
                            order_by='SoundClip.id')


class SoundClip(db.Model):
    id          = db.Column(db.Integer, primary_key=True)
    theme_id    = db.Column(db.Integer, db.ForeignKey('sound_theme.id'), nullable=False)
    event       = db.Column(db.String(30), nullable=False)
    filename    = db.Column(db.String(200), nullable=False)       # inside SOUND_FOLDER
    label       = db.Column(db.String(120), nullable=True)        # original filename, for display
    volume      = db.Column(db.Integer, default=100)              # 0-100, relative to the theme volume
    theme = db.relationship('SoundTheme', back_populates='clips')


class ThemePersona(db.Model):
    """A character a player can pick in the lobby (per theme and role), e.g. a horror hunter or runner."""
    id        = db.Column(db.Integer, primary_key=True)
    theme_id  = db.Column(db.Integer, db.ForeignKey('sound_theme.id'), nullable=False)
    role      = db.Column(db.String(10), nullable=False)          # hunter / runner
    name      = db.Column(db.String(60), nullable=False)
    blurb     = db.Column(db.String(160), nullable=True)
    icon      = db.Column(db.String(40), nullable=True)           # Font Awesome icon when there is no picture
    image     = db.Column(db.String(200), nullable=True)          # file in the backgrounds folder
    sort_order = db.Column(db.Integer, default=0)
    kind      = db.Column(db.String(8), nullable=True)            # good / bad
    gender    = db.Column(db.String(8), nullable=True)            # guy / girl


class CmsPage(db.Model):
    """Admin-editable page, served at /p/<slug>."""
    id           = db.Column(db.Integer, primary_key=True)
    slug         = db.Column(db.String(60), unique=True, nullable=False)
    title        = db.Column(db.String(120), nullable=False)
    body         = db.Column(db.Text, nullable=True)              # HTML, written by admins only
    published    = db.Column(db.Boolean, default=True)
    show_in_nav  = db.Column(db.Boolean, default=False)
    sort_order   = db.Column(db.Integer, default=0)
    updated_at   = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# Editable texts: key -> (group, label, default). Overrides live in SiteSetting as "txt:<key>".
SITE_TEXTS = {
    'home.hero_title_a': ('Home', 'Titel (eerste deel)', 'Ven'),
    'home.hero_title_b': ('Home', 'Titel (gekleurd deel)', 'Trax'),
    'home.hero_sub':     ('Home', 'Ondertitel', 'Het echte GPS-jachtspel. Speel buiten met vrienden, kies je missie en maak van de buurt een avontuur.'),
    'home.banner':       ('Home', 'Mededeling bovenaan (leeg = verbergen)', ''),
    'home.leaderboard':  ('Home', 'Kop leaderboard', 'Leaderboard'),
    'home.games':        ('Home', 'Kop spelkeuze', 'Kies je spel'),
    'home.news':         ('Home', 'Kop nieuws', 'Recent Nieuws'),
    'nav.home':          ('Menu', 'Menu: Home', 'Home'),
    'nav.guide':         ('Menu', 'Menu: Handleiding', 'Handleiding'),
    'nav.dashboard':     ('Menu', 'Menu: Dashboard', 'Dashboard'),
    'nav.news':          ('Menu', 'Menu: Nieuws', 'Nieuws'),
    'footer.text':       ('Footer', 'Footer tekst', ''),
    'guide.title':       ('Handleiding', 'Titel', 'Zo speel je VenTrax'),
    'guide.intro':       ('Handleiding', 'Introductie', 'Houd het simpel: join de lobby, zet GPS aan, kies je rol en wacht op de start. Tijdens het spel zie je live waar je bent, wat je moet doen en wanneer je extra informatie krijgt.'),
    'guide.1_title':     ('Handleiding', 'Stap 1 titel', '1. Eerst in de lobby'),
    'guide.1_text':      ('Handleiding', 'Stap 1 tekst', 'Open de spelcode of QR-code, kies je rol en zet GPS aan voordat je klaar bent.'),
    'guide.2_title':     ('Handleiding', 'Stap 2 titel', '2. Tijdens het spel'),
    'guide.2_text':      ('Handleiding', 'Stap 2 tekst', 'Blijf in beweging en kijk naar je kaart. Runners zien hun info onderin, Hunters zien hun targets links.'),
    'guide.3_title':     ('Handleiding', 'Stap 3 titel', '3. Target of gepakt'),
    'guide.3_text':      ('Handleiding', 'Stap 3 tekst', 'Wanneer een Hunter jou target, zie je meteen een waarschuwing. De Hunter ziet ook hoe lang dat target nog duurt.'),
    'guide.4_title':     ('Handleiding', 'Stap 4 titel', '4. Spel afgelopen'),
    'guide.4_text':      ('Handleiding', 'Stap 4 tekst', 'Na afloop zie je het eindscherm met winst, punten en samenvatting. Daarna kun je terug naar het dashboard.'),
    'login.title':       ('Inloggen', 'Kop inlogscherm', 'Welkom terug'),
}


def site_text(key, default=None):
    meta = SITE_TEXTS.get(key)
    fallback = default if default is not None else (meta[2] if meta else '')
    from flask import g, has_request_context
    if has_request_context():
        if not hasattr(g, '_site_texts'):          # one query per request instead of one per text
            g._site_texts = {r.key[4:]: r.value for r in SiteSetting.query.filter(SiteSetting.key.like('txt:%')).all()}
        val = g._site_texts.get(key)
    else:
        val = SiteSetting.get('txt:' + key, None)
    return fallback if val is None else val



# â”€â”€ Helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@login_manager.user_loader
def load_user(uid): return User.query.get(int(uid))

def allowed_file(f): return '.' in f and f.rsplit('.', 1)[1].lower() in ALLOWED_IMG

def upload_too_large(file, max_bytes=6 * 1024 * 1024):
    try:
        pos = file.stream.tell()
        file.stream.seek(0, os.SEEK_END)
        size = file.stream.tell()
        file.stream.seek(pos)
        return size > max_bytes
    except Exception:
        return False

def gen_code():
    while True:
        c = ''.join(secrets.choice(CODE_CHARS) for _ in range(6))
        if not Game.query.filter_by(code=c).first():
            return c

def admin_required(f):
    @wraps(f)
    def d(*a, **kw):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash('Admin rechten vereist.', 'danger')
            return redirect(url_for('dashboard'))
        return f(*a, **kw)
    return d

STALE_PLAYER_MINUTES   = 10   # no sign of life for this long during a game = player is out
CATCH_MAX_DISTANCE_M   = 5    # arm's length plus rounding; the GPS error of both phones comes on top (catch_reach_m)
CATCH_GPS_SLACK_M      = 20   # at most this much GPS error per phone is allowed for
CATCH_MIN_PROGRESS_PCT = 50   # tagging only allowed once the game is this far along
FINAL_PHASE_PCT        = 75   # last quarter: hunters get the locations (and runners the distance) twice as often

def haversine(lat1, lon1, lat2, lon2):
    R = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))

def speed_ms_to_kmh(ms): return ms * 3.6 if ms else 0

def calc_points(dist_m, speed_ms, multiplier):
    """
    Points with tiered speed penalty:
    0-10 km/h  : normal  (1pt per 100m)
    10 km/h    : 1pt per 150m
    11 km/h    : 1pt per 200m
    12 km/h    : 1pt per 250m
    13 km/h    : 1pt per 300m
    14 km/h    : 1pt per 350m
    15+ km/h   : 1pt per 400m
    """
    speed_kmh = speed_ms_to_kmh(speed_ms or 0)
    if speed_kmh < 10:
        meters_per_pt = 100
    elif speed_kmh < 11:
        meters_per_pt = 150
    elif speed_kmh < 12:
        meters_per_pt = 200
    elif speed_kmh < 13:
        meters_per_pt = 250
    elif speed_kmh < 14:
        meters_per_pt = 300
    elif speed_kmh < 15:
        meters_per_pt = 350
    else:
        meters_per_pt = 400
    pts = (dist_m / meters_per_pt) * multiplier
    return round(pts, 2)  # always 2 decimal places

def save_image(file, folder, max_size=(1400, 1400)):
    fn  = secure_filename(file.filename)
    ext = fn.rsplit('.', 1)[1].lower() if '.' in fn else 'jpg'
    if ext not in ALLOWED_IMG:
        raise ValueError('unsupported image type')
    if upload_too_large(file):
        raise ValueError('image too large')
    img  = Image.open(file)
    img.thumbnail(max_size, Image.LANCZOS)
    has_alpha = img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info)
    if has_alpha and ext in ('png', 'webp'):            # icons with a transparent background stay transparent
        img = img.convert('RGBA')
    elif img.mode != 'RGB':
        img = img.convert('RGB')
    name = f"{int(time.time())}_{random.randint(1000,9999)}.{ext}"
    path = os.path.join(folder, name)
    img.save(path, quality=88, optimize=True)
    return name

def save_audio(file, folder):
    fn  = secure_filename(file.filename)
    ext = fn.rsplit('.', 1)[1].lower() if '.' in fn else 'webm'
    if ext not in ALLOWED_AUDIO:
        raise ValueError('unsupported audio type')
    if upload_too_large(file, max_bytes=10 * 1024 * 1024):
        raise ValueError('audio too large')
    os.makedirs(folder, exist_ok=True)
    name = f"{int(time.time())}_{random.randint(1000,9999)}.{ext}"
    file.save(os.path.join(folder, name))
    return name

ROUTE_TILE_URL = os.environ.get('ROUTE_TILE_URL') or \
    'https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}'
ROUTE_TILE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'tiles')
ROUTE_TILE_BUDGET_SEC = 12          # one e-mail never waits longer than this for map tiles

def _world_px(lat, lon, z):
    """Web-Mercator pixel position of a point at zoom z (256 px tiles)."""
    lat = max(-85.0, min(85.0, float(lat)))
    n = 256 * (2 ** z)
    x = (float(lon) + 180.0) / 360.0 * n
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y

def _fetch_tile(z, x, y, budget):
    """One map tile (from the disk cache when we have it). None when it cannot be loaded in time."""
    n = 2 ** z
    x %= n
    if y < 0 or y >= n:
        return None
    path = os.path.join(ROUTE_TILE_DIR, str(z), str(x), f'{y}.png')
    try:
        if os.path.exists(path):
            return Image.open(path).convert('RGB')
    except Exception:
        pass
    if budget['left'] <= 0 or budget.get('failed', 0) >= 3:
        return None
    t0 = time.time()
    try:
        r = http_requests.get(ROUTE_TILE_URL.format(z=z, x=x, y=y), timeout=min(4.0, max(0.5, budget['left'])),
                              headers={'User-Agent': 'VenTrax/1.0 (route map in game report)'})
        if r.status_code != 200:
            raise ValueError(f'http {r.status_code}')
        img = Image.open(io.BytesIO(r.content)).convert('RGB')
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            img.save(path, format='PNG')
        except Exception:
            pass
        return img
    except Exception:
        budget['failed'] = budget.get('failed', 0) + 1
        return None
    finally:
        budget['left'] -= time.time() - t0

ROUTE_COLORS = {'hunter': (37, 99, 235), 'runner': (16, 185, 129)}

def render_route_sketch(points, size=(360, 360), routes=None, playfield=None, budget=None):
    """Draw a player's route (or several routes) on a street map, as a PNG for the e-mail.
    points: [(lat, lon), ...] for one route; routes: [{'points': [...], 'color': (r, g, b)}] for several.
    The map tiles come from the internet (and are cached); without them the route is drawn on a plain background."""
    routes = routes or [{'points': points, 'color': (37, 99, 235)}]
    routes = [r for r in routes if len(r.get('points') or []) >= 2]
    if not routes:
        return None
    budget = budget if budget is not None else {'left': ROUTE_TILE_BUDGET_SEC}
    w, h = size
    pad = 28
    every = [p for r in routes for p in r['points']]
    field = [(p['lat'], p['lng']) for p in (playfield or {}).get('points') or []]
    lats = [p[0] for p in every]; lons = [p[1] for p in every]
    # zoom: the closest that still shows the whole route (at most street level)
    z = 18
    while z > 3:
        x0, y0 = _world_px(max(lats), min(lons), z)
        x1, y1 = _world_px(min(lats), max(lons), z)
        if (x1 - x0) <= w - 2 * pad and (y1 - y0) <= h - 2 * pad:
            break
        z -= 1
    x0, y0 = _world_px(max(lats), min(lons), z)
    x1, y1 = _world_px(min(lats), max(lons), z)
    left, top = (x0 + x1) / 2 - w / 2, (y0 + y1) / 2 - h / 2
    img = Image.new('RGB', size, (241, 245, 249))
    got = 0
    for ty in range(int(top // 256), int((top + h) // 256) + 1):
        for tx in range(int(left // 256), int((left + w) // 256) + 1):
            tile = _fetch_tile(z, tx, ty, budget)
            if tile is not None:
                img.paste(tile, (int(tx * 256 - left), int(ty * 256 - top)))
                got += 1
    if got:                                                   # soften the map a bit so the routes stand out
        img = Image.blend(img, Image.new('RGB', size, (255, 255, 255)), 0.25)
    draw = ImageDraw.Draw(img, 'RGBA')
    def to_xy(lat, lon):
        x, y = _world_px(lat, lon, z)
        return (x - left, y - top)
    if len(field) >= 3:
        fxy = [to_xy(a, b) for a, b in field]
        draw.line(fxy + [fxy[0]], fill=(14, 165, 233, 200), width=3)
    for r in routes:
        xy = [to_xy(lat, lon) for lat, lon in r['points']]
        col = tuple(r.get('color') or (37, 99, 235))
        draw.line(xy, fill=(255, 255, 255, 230), width=7, joint='curve')     # white edge: readable on any map
        draw.line(xy, fill=col + (255,), width=4, joint='curve')
        (sx, sy), (ex, ey) = xy[0], xy[-1]
        draw.ellipse([sx - 7, sy - 7, sx + 7, sy + 7], fill=(16, 185, 129, 255), outline=(255, 255, 255, 255), width=2)
        draw.ellipse([ex - 7, ey - 7, ex + 7, ey + 7], fill=(239, 68, 68, 255), outline=(255, 255, 255, 255), width=2)
    if got:
        draw.rectangle([w - 132, h - 16, w, h], fill=(255, 255, 255, 190))
        draw.text((w - 128, h - 14), 'Kaart: Esri', fill=(71, 85, 105, 255))
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()

def theme_codenames(theme, role):
    """Names from the theme's characters (Admin > Personages) for this side. Empty = use the standard hero names."""
    if not theme:
        return []
    want = persona_map(theme.id)[role]
    return [p.name for p in ThemePersona.query.filter_by(theme_id=theme.id).order_by(ThemePersona.sort_order, ThemePersona.id).all()
            if persona_kind(p) == want]

def assign_codename(role, game_id):
    """Assign a unique codename per role per game."""
    pool = CODENAMES_HUNTERS if role == 'hunter' else CODENAMES_RUNNERS
    game = db.session.get(Game, game_id)
    themed = theme_codenames(get_game_sound_theme(game), role) if game else []
    pool = themed or pool                    # Halloween: scary characters, other games: heroes like John Wick
    taken = {p.codename for p in GamePlayer.query.filter_by(game_id=game_id, role=role).all()
             if p.codename}
    available = [n for n in pool if n not in taken]
    if not available:
        # Fallback: add number suffix
        return random.choice(pool) + str(random.randint(2, 99))
    return random.choice(available)

def generate_qr(code, base_url):
    """Generate QR code PNG for game join URL, return filename."""
    url = f"{base_url}/join?code={code}"
    qr = qrcode.QRCode(version=2, box_size=10, border=3,
                       error_correction=qrcode.constants.ERROR_CORRECT_H)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#e11d48", back_color="white")
    pil_img = img.convert('RGB')
    center = (pil_img.width // 2, pil_img.height // 2)
    from PIL import ImageDraw
    draw = ImageDraw.Draw(pil_img)
    r = pil_img.width // 8
    draw.ellipse([center[0]-r, center[1]-r, center[0]+r, center[1]+r], fill='white')
    logo_path = os.path.join(os.path.dirname(__file__), 'static', 'img', 'logo_round.png')
    if os.path.exists(logo_path):
        try:
            logo = Image.open(logo_path).convert('RGBA')
            size = int(r * 1.75)
            logo.thumbnail((size, size), Image.LANCZOS)
            lx = center[0] - logo.width // 2
            ly = center[1] - logo.height // 2
            pil_img.paste(logo, (lx, ly), logo)
        except Exception as e:
            app.logger.warning(f"QR logo overlay failed: {e}")
            draw.ellipse([center[0]-r+4, center[1]-r+4, center[0]+r-4, center[1]+r-4], fill='#e11d48')
    else:
        draw.ellipse([center[0]-r+4, center[1]-r+4, center[0]+r-4, center[1]+r-4], fill='#e11d48')

    fname = f"qr_{code}.png"
    fpath = os.path.join(os.path.dirname(__file__), 'static', 'qr', fname)
    pil_img.save(fpath)
    return fname

def _playfield_key(game_id):
    return f'playfield:{game_id}'

def _profile_playfield_key(user_id):
    return f'profile_playfield:{user_id}'

def _profile_playfields_key(user_id):
    return f'profile_playfields:{user_id}'

def _global_playfields_key():
    return 'global_playfields'

def _game_templates_key(user_id):
    return f'game_templates:{user_id}'

def _extras_key(game_id):
    return f'game_extras:{game_id}'

def _lootboxes_key(game_id):
    return f'game_lootboxes:{game_id}'

def _classes_key(game_id):
    return f'game_classes:{game_id}'

def _effects_key(game_id):
    return f'game_effects:{game_id}'

def _runner_snapshot_key(game_id):
    return f'runner_location_snapshots:{game_id}'

def _lootbox_stats_key(user_id):
    return f'lootbox_stats:{user_id}'

def _game_end_result_key(game_id):
    return f'game_end_result:{game_id}'

def _zone_state_key(game_id):
    return f'zone_state:{game_id}'

def _pause_state_key(game_id):
    return f'pause_state:{game_id}'

_GAME_STATE_PREFIXES = ('playfield', 'game_extras', 'game_lootboxes', 'game_classes', 'game_effects', 'runner_location_snapshots',
                        'game_end_result', 'zone_state', 'pause_state', 'missions', 'zone_shrink', 'hunter_visible', 'push_subscriptions')

def game_state_keys(game_id):
    return [f'{p}:{game_id}' for p in _GAME_STATE_PREFIXES]

def purge_game_state(game_id):
    """Per-game settings (zone state, life bars, missions ...) are stored under the game id. SQLite hands out the
    id of a deleted game again, so a new game must never inherit what an old game left behind."""
    SiteSetting.query.filter(SiteSetting.key.in_(game_state_keys(game_id))).delete(synchronize_session=False)
    SiteSetting.query.filter(SiteSetting.key.like(f'photo_award:{game_id}:%')).delete(synchronize_session=False)

def get_game_pause_state(game):
    try:
        data = json.loads(SiteSetting.get(_pause_state_key(game.id), '{}') or '{}')
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def save_game_pause_state(game, state):
    SiteSetting.set(_pause_state_key(game.id), json.dumps(state or {}))

def _pause_snapshot_ready(game, pause_state):
    """Return True when all active players are back within the pause snapshot radius."""
    snapshot = pause_state.get('snapshot') if isinstance(pause_state, dict) else {}
    if not pause_state or not pause_state.get('active') or not isinstance(snapshot, dict):
        return False
    for p in game.players:
        if p.is_caught:
            continue
        snap = snapshot.get(str(p.user_id))
        if not snap:
            return False
        if p.last_lat is None or p.last_lon is None:
            return False
        try:
            dist = haversine(float(p.last_lat), float(p.last_lon), float(snap['lat']), float(snap['lon']))
        except Exception:
            return False
        if dist > 10:
            return False
    return True

def maybe_resume_game_from_pause(game, broadcast=True):
    """Auto-resume a paused game once everyone is back within the stored radius."""
    pause_state = get_game_pause_state(game)
    if not pause_state.get('active'):
        return False
    if not _pause_snapshot_ready(game, pause_state):
        return False
    now = datetime.utcnow()
    started_at = pause_state.get('started_at')
    total_paused_sec = int(pause_state.get('total_paused_sec') or 0)
    if started_at:
        try:
            total_paused_sec += max(0, int((now - datetime.fromisoformat(started_at)).total_seconds()))
        except Exception:
            pass
    pause_state['active'] = False
    pause_state['paused_since'] = None
    pause_state['total_paused_sec'] = total_paused_sec
    pause_state['resumed_at'] = now.isoformat()
    save_game_pause_state(game, pause_state)
    for p in game.players:
        p.is_paused = False
        p.paused_since = None
        p.pause_reason = None
    db.session.commit()
    if broadcast:
        hub.broadcast(game.code, 'runner_unpaused', {
            'user_id': None,
            'forced': True,
            'game_paused': False,
        })
    return True

def sweep_stale_players(game, broadcast=True):
    """Mark players as out when they have not been reachable for STALE_PLAYER_MINUTES.
    The clock only starts at the game start: phones that sat in the lobby with a locked screen have an old
    last_seen, and must not be thrown out the moment the game begins."""
    if not game or game.status != 'active':
        return []
    now = datetime.utcnow()
    cutoff = now - timedelta(minutes=STALE_PLAYER_MINUTES)
    timed_out = []
    for p in game.players.all():
        if p.is_caught:
            continue
        seen = max(p.last_seen, game.started_at) if (p.last_seen and game.started_at) else p.last_seen
        if seen and seen < cutoff:
            p.is_caught = True
            p.is_offline = False
            p.is_paused = False
            p.offline_since = None
            p.paused_since = None
            p.pause_reason = None
            timed_out.append({
                'user_id': p.user_id,
                'username': p.user.username,
                'codename': p.codename or p.user.username,
                'role': p.role,
            })
    if timed_out:
        db.session.commit()
        for item in timed_out:
            if broadcast:
                hub.broadcast(game.code, 'player_left', {
                    'user_id': item['user_id'],
                    'username': item['username'],
                    'codename': item['codename'],
                    'reason': 'timeout',
                    'timeout': True,
                })
    return timed_out

CLASS_LOADOUTS = [
    {'id': 'signal_scout', 'name': 'Signal Scout', 'power': 'Echo', 'requires': 'echo',
     'desc': 'Laat zien hoe ver en in welke richting de dichtstbijzijnde tegenstander zit.'},
    {'id': 'codekraker', 'name': 'Codekraker', 'power': 'Hack', 'requires': 'hacker',
     'desc': 'Geeft een korte intel-hint over een tegenstander en recente chat.'},
    {'id': 'bomexpert', 'name': 'Bomexpert', 'power': 'Landmijn', 'requires': 'landmine',
     'desc': 'Ontmantelt een landmijn dichtbij je of plaatst anders een eigen landmijn.'},
    {'id': 'laserwachter', 'name': 'Laserwachter', 'power': 'Laser detectie', 'requires': 'laser',
     'desc': 'Plaatst een laser die waarschuwt als een tegenstander dichtbij komt.'},
    {'id': 'saboteur', 'name': 'Saboteur', 'power': 'Tripwire', 'requires': 'tripwire',
     'desc': 'Plaatst een tripwire bij je positie om tegenstanders te verrassen.'},
    {'id': 'glitcher', 'name': 'Glitcher', 'power': 'Glitch', 'requires': 'glitch',
     'desc': 'Verstoort tijdelijk de kaartinformatie van tegenstanders.'},
    {'id': 'spoorzoeker', 'name': 'Spoorzoeker', 'power': 'Richtinggevoel', 'requires': None,
     'desc': 'Geeft richting en afstand naar de dichtstbijzijnde tegenstander.'},
    {'id': 'lokvogel', 'name': 'Lokvogel', 'power': 'Lokaas', 'requires': 'decoy', 'sides': ['runner'],
     'desc': 'Zet 2 minuten een nep-versie van jezelf op de kaart van de hunters. Welke is echt?'},
    {'id': 'trackerschutter', 'name': 'Trackerschutter', 'power': 'Tracker-dart', 'requires': None, 'sides': ['hunter'],
     'desc': 'Schiet een tracker op de dichtste runner binnen 25 m. Alle hunters zien hem dan 90 seconden live.'},
]

def class_sides(c):
    return c.get('sides') or ['hunter', 'runner']

def class_loadouts_for(side):
    return [c for c in CLASS_LOADOUTS if side in class_sides(c)]

def zone_step(value):
    """How much smaller the zone gets each time, as the form sends it: '50' = metres, '30%' = share of the area."""
    value = str(value or '').strip()
    number = int(value.rstrip('%')) if value.rstrip('%').isdecimal() else 0
    if value.endswith('%'):
        return {'zone_step_m': 0, 'zone_shrink_pct': max(10, min(60, number))}
    return {'zone_step_m': max(10, min(500, number or 50)), 'zone_shrink_pct': 30}

def save_game_extras(game, form):
    def form_int(name, default, lo, hi):
        try:
            value = int(form.get(name, default) or default)
        except Exception:
            value = default
        return max(lo, min(hi, value))

    dropbox_min_m = form_int('dropbox_min_m', 500, 50, 5000)
    dropbox_max_m = form_int('dropbox_max_m', 1500, 100, 10000)
    if dropbox_max_m < dropbox_min_m:
        dropbox_min_m, dropbox_max_m = dropbox_max_m, dropbox_min_m

    def on_unless_off(name):
        """A switch that is on by default. The form adds a hidden 'off' after the checkbox, so 'switched off' differs
        from 'this form does not have the switch'."""
        if name not in form:
            return True
        return 'on' in (form.getlist(name) if hasattr(form, 'getlist') else [form.get(name)])

    def pick_classes(name):
        valid = [c['id'] for c in class_loadouts_for(name.split('_', 1)[1])]
        raw = form.getlist(name) if hasattr(form, 'getlist') else (form.get(name) or [])
        ids = [i for i in valid if i in raw]
        return ids or valid           # every side always has at least one class

    extras = {
        'game_style': form.get('game_style') if form.get('game_style') in ('classic','adventure','battlefield','stealth','survival','zombie','custom') else 'classic',
        'classes_hunter': pick_classes('classes_hunter'),
        'classes_runner': pick_classes('classes_runner'),
        'dropboxes': form.get('extra_dropboxes') == 'on',
        'landmine': form.get('extra_landmine') == 'on',
        'laser': form.get('extra_laser') == 'on',
        'tripwire': form.get('extra_tripwire') == 'on',
        'hacker': form.get('feat_hacker') == 'on',
        'glitch': form.get('feat_glitch') == 'on',
        'echo': form.get('extra_echo') == 'on',
        'shelters': form_int('shelters', 2, 1, 3) if form.get('extra_shelter') == 'on' else 0,
        'shelter_key': on_unless_off('shelter_key'),
        'run_live': on_unless_off('run_live'),
        'final_sprint': on_unless_off('final_sprint'),
        'guest_join': form.get('guest_join') == 'on',
        'snowball_enabled': form.get('snowball_enabled') == 'on',
        'hunter_lives': form_int('hunter_lives', 1, 1, 10),
        'runner_lives': form_int('runner_lives', 1, 1, 10),
        'catch_mode': form.get('catch_mode') if form.get('catch_mode') in CATCH_MODES else 'tag',
        'classes_enabled': form.get('classes_enabled') == 'on',
        'sound_theme': (resolve_sound_theme(form.get('sound_theme')) or get_default_sound_theme()).id,
        'class_theme': form.get('class_theme') or 'street',
        'class_cooldown_sec': form_int('class_cooldown_sec', 180, 60, 1800),
        'dropboxes_per_team': form_int('dropboxes_per_team', 2, 1, 5),
        'dropboxes_global': form_int('dropboxes_global', 1, 0, 3),
        'dropbox_min_m': dropbox_min_m,
        'dropbox_max_m': dropbox_max_m,
        'dropbox_wait_enabled': form.get('dropbox_wait_enabled') == 'on',
        'dropbox_wait_sec': form_int('dropbox_wait_sec', 20, 5, 120),
        'missions': form.get('missions') == 'on',
        'mission_hold_sec': form_int('mission_hold_sec', 45, 15, 180),
        'mission_duration_min': form_int('mission_duration_min', 12, 4, 40),
        'mission_points': form_int('mission_points', 5, 1, 20),
        'mission_hunters_see': form.get('mission_hunters_see', 'on') == 'on' if 'mission_hunters_see' in form else True,
        'shrinking_zone': form.get('shrinking_zone') == 'on',
        'zone_first_min': form_int('zone_first_min', 10, 1, 120),
        'zone_interval_min': form_int('zone_interval_min', 0, 0, 60),      # 0 = automatic: spread over the whole game
        **zone_step(form.get('zone_step')),                                # zone_step_m 0 = use zone_shrink_pct
        'zone_min_m': form_int('zone_min_m', 350, 50, 1000) if form.get('zone_min_m', '0') != '0' else 0,   # 0 = automatic
        'zone_transition_min': form_int('zone_transition_min', 3, 3, 15),
    }
    if extras['game_style'] == 'zombie':
        zombie = SoundTheme.query.filter_by(slug='zombiesurvival').first()
        if zombie:
            extras['sound_theme'] = zombie.id
        extras.update(dropboxes=True, shrinking_zone=True, catch_mode='tag',
                      runner_lives=form_int('runner_lives',3,1,10), hunter_lives=form_int('hunter_lives',1,1,10))
    SiteSetting.set(_extras_key(game.id), json.dumps(extras))
    return extras

def get_game_extras(game):
    raw = SiteSetting.get(_extras_key(game.id), '')
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}

def get_available_classes(extras):
    # Classes are special powers. When random classes are enabled, pick from the
    # full class pool so players do not all receive Echo when only Echo is ticked.
    return CLASS_LOADOUTS[:]

def class_pool(extras, role):
    """Classes a side may get: the ones the maker ticked for that side (always at least one)."""
    pool = class_loadouts_for(role)
    by_id = {c['id']: c for c in pool}
    ids = extras.get('classes_' + role) or [c['id'] for c in pool]
    return [by_id[i] for i in ids if i in by_id] or pool[:]

def assign_game_classes(game):
    extras = get_game_extras(game)
    if not extras.get('classes_enabled'):
        SiteSetting.set(_classes_key(game.id), json.dumps({}))
        return {}
    try:
        assigned = json.loads(SiteSetting.get(_classes_key(game.id), '{}') or '{}')
        if not isinstance(assigned, dict):
            assigned = {}
    except Exception:
        assigned = {}
    players = list(game.players)
    role_of = {str(p.user_id): p.role for p in players}
    for p in players:
        key = str(p.user_id)
        pool = class_pool(extras, p.role)
        cur = assigned.get(key)
        if isinstance(cur, dict) and cur.get('id') in {c['id'] for c in pool}:
            continue
        used = {v.get('id') for k, v in assigned.items()
                if k != key and isinstance(v, dict) and role_of.get(k) == p.role}
        cls = random.choice([c for c in pool if c['id'] not in used] or pool)      # different classes per side when possible
        assigned[key] = {
            'id': cls['id'],
            'name': cls['name'],
            'power': cls['power'],
            'desc': cls.get('desc', ''),
            'cooldown_sec': int(extras.get('class_cooldown_sec') or 180),
            'theme': extras.get('class_theme') or 'street',
        }
    SiteSetting.set(_classes_key(game.id), json.dumps(assigned))
    return assigned

def get_player_class(game, user_id):
    try:
        assigned = json.loads(SiteSetting.get(_classes_key(game.id), '{}') or '{}')
    except Exception:
        assigned = {}
    cls = assigned.get(str(user_id))
    if not cls:
        return None
    loadout = next((c for c in CLASS_LOADOUTS if c['id'] == cls.get('id')), None)
    if loadout and not cls.get('desc'):
        cls = dict(cls)
        cls['desc'] = loadout.get('desc', '')
    return cls

def get_game_effects(game):
    base = {'cooldowns': {}, 'hazards': [], 'glitches': {}}
    try:
        raw = json.loads(SiteSetting.get(_effects_key(game.id), '{}') or '{}')
        if isinstance(raw, dict):
            base.update(raw)
    except Exception:
        pass
    return base

def save_game_effects(game, effects):
    SiteSetting.set(_effects_key(game.id), json.dumps(effects))

def _now_ts():
    return time.time()

def utc_iso(dt):
    if not dt:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat(timespec='milliseconds') + 'Z'

def class_cooldown_remaining(game, user_id):
    effects = get_game_effects(game)
    until = float(effects.get('cooldowns', {}).get(str(user_id), 0) or 0)
    return max(0, int(math.ceil(until - _now_ts())))

def set_class_cooldown(game, user_id, seconds):
    effects = get_game_effects(game)
    effects.setdefault('cooldowns', {})[str(user_id)] = _now_ts() + int(seconds)
    save_game_effects(game, effects)

def _bearing_text(from_lat, from_lon, to_lat, to_lon):
    y = math.sin(math.radians(to_lon - from_lon)) * math.cos(math.radians(to_lat))
    x = (math.cos(math.radians(from_lat)) * math.sin(math.radians(to_lat)) -
         math.sin(math.radians(from_lat)) * math.cos(math.radians(to_lat)) * math.cos(math.radians(to_lon - from_lon)))
    deg = (math.degrees(math.atan2(y, x)) + 360) % 360
    names = ['noord', 'noordoost', 'oost', 'zuidoost', 'zuid', 'zuidwest', 'west', 'noordwest']
    return names[int((deg + 22.5) // 45) % 8]

def _opponents(game, player):
    return [p for p in game.players if p.role != player.role and not p.is_caught and p.last_lat is not None and p.last_lon is not None]

def _nearest_opponent(game, player):
    if player.last_lat is None or player.last_lon is None:
        return None, None
    candidates = _opponents(game, player)
    if not candidates:
        return None, None
    best = min(candidates, key=lambda p: haversine(player.last_lat, player.last_lon, p.last_lat, p.last_lon))
    return best, haversine(player.last_lat, player.last_lon, best.last_lat, best.last_lon)

def loot_shield_left(game, user_id, effects=None):
    """Remaining seconds of the rare two-minute loot shield (not zone safety)."""
    effects = get_game_effects(game) if effects is None else effects
    until = (effects.get('shields') or {}).get(str(user_id), 0)
    return max(0, math.ceil(float(until or 0) - _now_ts()))


def check_hazard_triggers(game, player, code):
    if player.last_lat is None or player.last_lon is None:
        return []
    effects = get_game_effects(game)
    changed = False
    messages = []
    for h in effects.get('hazards', []):
        if h.get('owner_role') == player.role:
            continue
        triggered = h.setdefault('triggered_by', [])
        if player.user_id in triggered:
            continue
        try:
            dist = haversine(player.last_lat, player.last_lon, float(h['lat']), float(h['lng']))
        except Exception:
            continue
        if dist > 35:
            continue
        triggered.append(player.user_id)
        changed = True
        kind = h.get('kind')
        if kind in ('landmine', 'tripwire') and loot_shield_left(game, player.user_id, effects):
            messages.append('Schild beschermd tegen een digitale val!')
            continue
        if kind == 'landmine':
            player.points -= 8
            msg = f'{player.codename or player.user.username} liep in een landmijn: -8 punten'
        elif kind == 'laser':
            msg = f'Laser detectie: {player.codename or player.user.username} gedetecteerd'
        else:
            player.points -= 3
            msg = f'Tripwire geactiveerd door {player.codename or player.user.username}: -3 punten'
        messages.append(msg)
        hub.broadcast(code, 'hazard_triggered', {
            'kind': kind,
            'target_id': player.user_id,
            'target_codename': player.codename or player.user.username,
            'owner_id': h.get('owner_id'),
            'owner_codename': h.get('codename'),
            'message': msg,
            'lat': player.last_lat,
            'lon': player.last_lon,
        })
    if changed:
        save_game_effects(game, effects)
    return messages

def _point_in_poly(lat, lng, points):
    inside = False
    j = len(points) - 1
    for i in range(len(points)):
        yi, xi = points[i]['lat'], points[i]['lng']
        yj, xj = points[j]['lat'], points[j]['lng']
        if ((xi > lng) != (xj > lng)):
            y_cross = (yj - yi) * (lng - xi) / ((xj - xi) or 1e-12) + yi
            if lat < y_cross:
                inside = not inside
        j = i
    return inside

def _point_segment_distance_m(lat, lng, a, b):
    """Approximate distance from lat/lng point to a polygon segment in meters."""
    lat0 = math.radians(lat)
    mx = 111320.0 * math.cos(lat0)
    my = 110540.0
    px, py = lng * mx, lat * my
    ax, ay = float(a['lng']) * mx, float(a['lat']) * my
    bx, by = float(b['lng']) * mx, float(b['lat']) * my
    dx, dy = bx - ax, by - ay
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy)

def forbidden_penetration_m(pf, lat, lng):
    """How deep (m) a position is inside a forbidden area; 0 when it is in none."""
    deepest = 0.0
    for it in (pf or {}).get('forbidden') or []:
        if it.get('type') == 'circle':
            d = botlib.haversine(lat, lng, it['lat'], it['lng'])
            deepest = max(deepest, it['radius'] - d)
        elif it.get('type') == 'line':
            pts = it['points']
            d = min(_point_segment_distance_m(lat, lng, pts[i], pts[i + 1]) for i in range(len(pts) - 1))
            deepest = max(deepest, it['width'] / 2.0 - d)
    return deepest

def in_forbidden_area(game, lat, lng):
    pf = get_playfield(game)
    return bool(pf) and forbidden_penetration_m(pf, float(lat), float(lng)) > 0

def playfield_outside_distance_m(game, lat, lng):
    pf = get_playfield(game)
    pts = pf.get('points') if pf else None
    if not pts or len(pts) < 3:
        return 0
    lat = float(lat); lng = float(lng)
    if _point_in_poly(lat, lng, pts):
        pen = forbidden_penetration_m(pf, lat, lng)
        # inside a forbidden area counts like being outside the field (always past the 5 m GPS margin)
        return max(6.0, pen) if pen > 0 else 0
    return min(_point_segment_distance_m(lat, lng, pts[i], pts[(i + 1) % len(pts)])
               for i in range(len(pts)))

def playfield_status(game, lat, lng):
    pf = get_playfield(game)
    if not pf or len(pf.get('points') or []) < 3:
        return 'none'
    if not _point_in_poly(float(lat), float(lng), pf['points']):
        return 'outside'
    return 'forbidden' if forbidden_penetration_m(pf, float(lat), float(lng)) > 0 else 'inside'

def off_field(game, player):
    """Outside the field or in a forbidden area, further than the GPS error can explain."""
    return playfield_outside_distance_m(game, player.last_lat, player.last_lon) > zone_margin_m(player.last_accuracy)

def final_phase_at(game):
    """Game time in seconds at which the last quarter starts, or None when this game does not use it."""
    if not get_game_extras(game).get('final_sprint', True):
        return None
    return (game.duration_minutes or 0) * 60 * FINAL_PHASE_PCT / 100

def in_final_phase(game):
    at = final_phase_at(game)
    return at is not None and game.effective_elapsed >= at

def hunter_interval_now(game):
    """Seconds between two location updates for the hunters (half as long in the last quarter)."""
    return (int(game.hunter_interval_sec or 0) or 600) / (2 if in_final_phase(game) else 1)

def runner_interval_now(game):
    """Seconds between two distance updates for the runners (half as long in the last quarter), None = off."""
    return game.runner_interval_sec / 2 if game.runner_interval_sec and in_final_phase(game) else game.runner_interval_sec

def location_clock(game):
    """When do the hunters get the runners' locations? Seconds count from the end of the head start.
    -> elapsed, slot (number of the last update), start (when it was), next (when the next one comes), interval.
    In the last quarter updates come after half the time: 10 minutes becomes 5."""
    interval = int(game.hunter_interval_sec or 0)
    if interval <= 0:
        interval = 600
    headstart = int(game.headstart_minutes or 0) * 60
    elapsed = max(0, int(game.effective_elapsed or 0) - headstart)
    slot = elapsed // interval
    clock = {'elapsed': elapsed, 'slot': slot, 'start': slot * interval, 'next': (slot + 1) * interval, 'interval': interval}
    switch = final_phase_at(game)
    if switch is None:
        return clock
    switch -= headstart
    last = int(switch // interval)                       # the last update on the old clock ...
    half = interval / 2
    first = last * interval + half                       # ... and the first one on the fast clock
    if first < switch:
        first += half
    if elapsed < last * interval:
        return clock
    if elapsed < first:
        return {**clock, 'slot': last, 'start': last * interval, 'next': first, 'interval': first - last * interval}
    n = int((elapsed - first) // half)
    return {**clock, 'slot': last + 1 + n, 'start': first + n * half, 'next': first + (n + 1) * half, 'interval': half}

def get_runner_snapshot(game, player):
    if player.last_lat is None or player.last_lon is None:
        return None
    if game.live_tracking:
        return {'lat': player.last_lat, 'lon': player.last_lon, 'live': True, 'slot': None, 'observed_at': utc_iso(player.last_gps_at or player.last_seen)}
    clock = location_clock(game)
    elapsed, slot = clock['elapsed'], clock['slot']
    try:
        snapshots = json.loads(SiteSetting.get(_runner_snapshot_key(game.id), '{}') or '{}')
        if not isinstance(snapshots, dict):
            snapshots = {}
    except Exception:
        snapshots = {}
    key = str(player.user_id)
    current = snapshots.get(key) or {}
    if current.get('slot') != slot or current.get('lat') is None or current.get('lon') is None:
        delayed_slot = current.get('delayed_slot')
        pend = current.get('pending')
        if pend and pend.get('slot') == slot:
            if elapsed < float(pend['at']):                           # schuilkelder: the hunters keep the old spot
                if current.get('lat') is None:
                    return None
                return {'lat': current['lat'], 'lon': current['lon'], 'live': False, 'slot': current.get('slot'),
                        'delayed_until': float(pend['at']), 'observed_at': current.get('observed_at') or current.get('captured_at')}
            delayed_slot = slot
        elif current.get('slot') != slot:
            at = _shelter_delay(game, player, slot, clock['start'], current)
            if at is not None:
                current = {**current, 'pending': {'slot': slot, 'at': at}}
                snapshots[key] = current
                SiteSetting.set(_runner_snapshot_key(game.id), json.dumps(snapshots))
                if current.get('lat') is None:
                    return None
                return {'lat': current['lat'], 'lon': current['lon'], 'live': False, 'slot': current.get('slot'),
                        'delayed_until': at, 'observed_at': current.get('observed_at') or current.get('captured_at')}
        current = {
            'slot': slot,
            'lat': player.last_lat,
            'lon': player.last_lon,
            'captured_at': utc_iso(datetime.utcnow()),
            'observed_at': utc_iso(player.last_gps_at or player.last_seen),
            'delayed_slot': delayed_slot,
        }
        snapshots[key] = current
        SiteSetting.set(_runner_snapshot_key(game.id), json.dumps(snapshots))
    return {'lat': current['lat'], 'lon': current['lon'], 'live': False, 'slot': slot, 'observed_at': current.get('observed_at') or current.get('captured_at')}

# -- Running gives you away: whoever keeps running is live on the map of the other side ------------
RUN_KMH = 10                    # running starts here (also where points per metre start to drop)
RUN_STOP_KMH = 8                # slower than this is walking again
RUN_MIN_SEC = 5                 # that long in a row, so one GPS jump does not give anybody away
RUN_HOLD_SEC = 12               # the other side keeps seeing you this long after the last running update
RUN_MAX_ACCURACY_M = 35         # worse GPS says nothing about speed
_RUNS = {}                      # (game id, user id) -> {'since', 'last', 'until', 'spot'}; seconds matter, so memory only

def run_live_on(game):
    """Not with bikes (cycling is faster than running) and pointless when the hunters see everything live anyway."""
    return bool(get_game_extras(game).get('run_live', True)) and not game.bike_allowed and not game.live_tracking

def is_running(game, player):
    return float(_RUNS.get((game.id, player.user_id), {}).get('until', 0)) > _now_ts()

def track_running(game, player, speed_ms, accuracy, moved_m, gap_sec):
    """Every location update: is this player running? Phones without a speed: use the distance since the last fix."""
    key = (game.id, player.user_id)
    if player.is_caught or player.is_paused or not game.is_headstart_over or not run_live_on(game):
        _RUNS.pop(key, None)
        return False
    now = _now_ts()
    st = _RUNS.setdefault(key, {})
    kmh = None
    if accuracy <= RUN_MAX_ACCURACY_M:
        if speed_ms is not None:
            kmh = speed_ms_to_kmh(speed_ms)
        elif 2 <= gap_sec <= 15 and accuracy <= 20:
            kmh = speed_ms_to_kmh(max(0, moved_m - accuracy / 2) / gap_sec)
    was = is_running(game, player)
    if kmh is not None:
        if kmh >= RUN_KMH or (was and kmh >= RUN_STOP_KMH):
            if 'since' not in st or now - st.get('last', 0) > 15:
                st['since'] = now
            st['last'] = now
            if was or now - st['since'] >= RUN_MIN_SEC:
                st['until'] = now + RUN_HOLD_SEC
        elif kmh < RUN_STOP_KMH:
            st.pop('since', None)
    if not is_running(game, player):
        return False
    if not player.is_offline:                                   # the offline button still hides you
        st['spot'] = {'lat': player.last_lat, 'lon': player.last_lon, 'observed_at': utc_iso(player.last_gps_at)}
        if not was:
            hub.broadcast(game.code, 'player_running', {'user_id': player.user_id, 'role': player.role,
                                                        'codename': player.codename or player.user.username})
    return True

def forget_runs(game):
    for key in [k for k in _RUNS if k[0] == game.id]:
        _RUNS.pop(key, None)

def released_spot(game, player):
    """What the hunters know about a runner: the last location update, or where he was last seen running if that is
    newer. Without this the marker would jump back to an older spot as soon as the runner walks again."""
    snap = get_runner_snapshot(game, player)
    seen = _RUNS.get((game.id, player.user_id), {}).get('spot')
    if snap and seen and not snap.get('live') and seen['observed_at'] > (snap.get('observed_at') or ''):
        snap = {**snap, 'lat': seen['lat'], 'lon': seen['lon'], 'observed_at': seen['observed_at']}
    return snap

def runner_location_view(game, me):
    """Runner: when do the hunters get my location next, and what spot do they see right now?"""
    if me.role != 'runner' or game.live_tracking or not game.is_headstart_over:
        return None
    clock = location_clock(game)
    elapsed = clock['elapsed']
    out = {'interval': int(clock['interval']), 'next_in': int(math.ceil(clock['next'] - elapsed)), 'view': None}
    snap = released_spot(game, me) if me.last_lat is not None else None
    if snap:
        out['view'] = {'lat': snap['lat'], 'lon': snap['lon'], 'slot': snap.get('slot')}
        if snap.get('delayed_until'):
            out['delayed_in'] = max(0, int(math.ceil(snap['delayed_until'] - elapsed)))
    sin = (get_game_effects(game).get('shelter_in') or {}).get(str(me.user_id))
    if sin and sin.get('key'):
        if not sin.get('until'):                                      # show the moment they really get it
            out.update(next_in=out['next_in'] + SHELTER_PROTECT_SEC, interval=out['interval'] + SHELTER_PROTECT_SEC, sheltered=True)
    elif sin:
        out['shelter'] = {'protect_left': max(0, int(float(sin.get('since') or 0) + SHELTER_PROTECT_SEC - elapsed))}
    return out

def award_lootbox_badges(user_id, rare=False, game_id=None):
    try:
        stats = json.loads(SiteSetting.get(_lootbox_stats_key(user_id), '{}') or '{}')
        if not isinstance(stats, dict):
            stats = {}
    except Exception:
        stats = {}
    stats['count'] = int(stats.get('count') or 0) + 1
    if rare:
        stats['rare'] = int(stats.get('rare') or 0) + 1
    SiteSetting.set(_lootbox_stats_key(user_id), json.dumps(stats))
    if stats['count'] >= 1:
        award_badge(user_id, 'loot_first', game_id)
    if stats['count'] >= 10:
        award_badge(user_id, 'loot_x10', game_id)
    if rare:
        award_badge(user_id, 'loot_rare', game_id)
    return stats

def get_game_end_result(game):
    try:
        data = json.loads(SiteSetting.get(_game_end_result_key(game.id), '{}') or '{}')
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

ZONE_LIFE_DRAIN_SEC = 90      # seconds outside the field until the life bar is empty (time to walk back)
ZONE_LIFE_RECOVER_SEC = 240   # seconds inside the field to fill an empty life bar again

def zone_margin_m(accuracy):
    """GPS is not exact: you only count as outside when you are further out than the GPS error (max 25 m) plus 5 m."""
    try:
        return 5 + max(0.0, min(25.0, float(accuracy or 0)))
    except (TypeError, ValueError):
        return 5

def update_zone_pressure(game, player, outside_distance_m, forbidden=False, accuracy=0, recovering=False, old_position=None, gps_gap=0):
    """Life bar of a player: it drains while outside the field (or in a forbidden area) and slowly
    refills inside. `seconds` is the used part of the bar (0 = full life, limit_sec = empty = out)."""
    limit_sec = ZONE_LIFE_DRAIN_SEC
    margin_m = zone_margin_m(accuracy)
    now_ts = _now_ts()
    try:
        state = json.loads(SiteSetting.get(_zone_state_key(game.id), '{}') or '{}')
        if not isinstance(state, dict):
            state = {}
    except Exception:
        state = {}
    key = str(player.user_id)
    item = state.get(key) or {'seconds': 0, 'last_ts': now_ts}
    seconds = float(item.get('seconds') or 0)
    last_ts = float(item.get('last_ts') or now_ts)
    delta = max(0, min(15, now_ts - last_ts))
    was_outside = bool(item.get('outside'))
    outside = outside_distance_m > margin_m or bool(forbidden and outside_distance_m > 5)
    transition = zone_state(game).get('last_transition') or {}
    phase = int(transition.get('phase') or 0)
    # Once per phase, only upon a real GPS gap and a previously safe location.
    if recovering:
        delta = 0
        old = transition.get('previous_points') or []
        if (phase and phase > int(item.get('grace_phase') or 0) and old_position and old
                and float(accuracy or 0)<=50
                and outside and not forbidden and zonelib.point_in_polygon(*old_position, old)
                and player.last_lat is not None and player.last_lon is not None
                and zonelib.point_in_polygon(player.last_lat,player.last_lon,old)
                and game.effective_elapsed - gps_gap <= transition['at']
                and not in_forbidden_area(game, *old_position)
                and 0 <= game.effective_elapsed - transition['at'] <= 180):
            item['grace_phase'] = phase
            item['grace_until'] = game.effective_elapsed + min(180, max(60, math.ceil(outside_distance_m / (4/3.6) * 1.35 + 60)))
    previous_field=transition.get('previous_points') or []
    outside_previous=bool(previous_field and player.last_lat is not None and player.last_lon is not None
                          and not zonelib.point_in_polygon(player.last_lat,player.last_lon,previous_field))
    if forbidden or (float(accuracy or 0)<=50 and (not outside or outside_previous)):
        item.pop('grace_until', None)
    grace = max(0, int((item.get('grace_until') or 0) - game.effective_elapsed))
    if float(accuracy or 0)>50:
        # Poor GPS is a warning, not proof someone left the field.
        delta=0
        outside=outside or was_outside
    if outside and grace:
        pass
    elif outside:
        seconds = min(limit_sec, seconds + delta)
    else:
        seconds = max(0.0, seconds - delta * limit_sec / ZONE_LIFE_RECOVER_SEC)
        if seconds < 1.0:
            seconds = 0.0                                   # a sliver is not worth a bar
    item.update({
        'seconds': seconds,
        'last_ts': now_ts,
        'outside': outside,
        'just_left': outside and not was_outside,
        'outside_m': round(float(outside_distance_m or 0), 1),
        'forbidden': bool(forbidden) and outside,
        'limit_sec': limit_sec,
        'margin_m': margin_m,
        'uncertain': float(accuracy or 0)>50,
    })
    state[key] = item
    SiteSetting.set(_zone_state_key(game.id), json.dumps(state))
    return item

def get_zone_pressure(game, user_id):
    try:
        state = json.loads(SiteSetting.get(_zone_state_key(game.id), '{}') or '{}')
        item = state.get(str(user_id)) or {}
    except Exception:
        item = {}
    limit_sec = int(item.get('limit_sec') or 30)
    seconds = float(item.get('seconds') or 0)
    return {
        'seconds': round(seconds, 1),
        'limit_sec': limit_sec,
        'margin_m': int(item.get('margin_m') or 5),
        'outside_m': float(item.get('outside_m') or 0),
        'outside': bool(item.get('outside')),
        'forbidden': bool(item.get('forbidden')),
        'grace_remaining': max(0, int((item.get('grace_until') or 0) - game.effective_elapsed)),
        'uncertain': bool(item.get('uncertain')),
        'pct': round(min(100, (seconds / max(1, limit_sec)) * 100), 1),
    }

def _destination_point(lat, lng, meters, bearing_deg):
    r = 6371000.0
    br = math.radians(bearing_deg)
    lat1 = math.radians(lat); lon1 = math.radians(lng)
    lat2 = math.asin(math.sin(lat1) * math.cos(meters / r) +
                     math.cos(lat1) * math.sin(meters / r) * math.cos(br))
    lon2 = lon1 + math.atan2(math.sin(br) * math.sin(meters / r) * math.cos(lat1),
                             math.cos(meters / r) - math.sin(lat1) * math.sin(lat2))
    return round(math.degrees(lat2), 7), round(math.degrees(lon2), 7)

def _lootbox_center(game):
    coords = [(p.last_lat, p.last_lon) for p in game.players
              if p.last_lat is not None and p.last_lon is not None]
    if coords:
        return sum(c[0] for c in coords) / len(coords), sum(c[1] for c in coords) / len(coords)
    pf = get_playfield(game)
    if pf and pf.get('points'):
        pts = pf['points']
        return sum(p['lat'] for p in pts) / len(pts), sum(p['lng'] for p in pts) / len(pts)
    return 52.15, 5.38

# -- Boxes, shelters and mission points lie on a path and never in the water (map data, see ground.py) --
import ground as groundlib

MAP_TILES_URL = os.environ.get('MAP_TILES_URL') or 'https://tiles.openfreemap.org/planet'
GROUND_WAIT_SEC = 45            # boxes appear when the map is there; after this long without it they come anyway
GROUND_RETRY_SEC = 90
GROUND_TRIES = 6
_GROUNDS = {}                   # game code -> {'ground', 'centre', 'state', 'since', 'tries'}; memory only

def _loot_distances(game):
    """Without a play field: how far from the players a box may lie (min, max) in metres."""
    extras = get_game_extras(game)
    try:
        min_m, max_m = int(extras.get('dropbox_min_m', 500) or 500), int(extras.get('dropbox_max_m', 1500) or 1500)
    except (TypeError, ValueError):
        min_m, max_m = 500, 1500
    min_m, max_m = max(50, min(5000, min_m)), max(100, min(10000, max_m))
    return min(min_m, max_m), max(min_m, max_m)

def _ground_bbox(game):
    """Area of the map this game needs: the play field, or everything within box distance of the players."""
    pf = get_playfield(game)
    if pf:
        return botlib.bbox_of([(p['lat'], p['lng']) for p in pf['points']], margin_m=60)
    if not any(p.last_lat is not None and p.last_lon is not None for p in game.players):
        return None
    return botlib.bbox_of([_lootbox_center(game)], margin_m=min(3000, _loot_distances(game)[1]) + 60)

def _load_ground(code, bbox):
    """Greenlet: download and work out the map in a thread, so the server keeps answering."""
    import gevent
    st = _GROUNDS.get(code)
    if st is None:                                              # the game is over already
        return
    try:
        st['ground'] = gevent.get_hub().threadpool.spawn(groundlib.load, bbox, MAP_TILES_URL, OVERPASS_URL, TERRAIN_CACHE_DIR).get()
        st['state'] = 'ready'
    except Exception as e:
        st['state'] = 'failed'
        app.logger.warning(f'Map data for game {code} not available (try {st["tries"]}): {e}. Boxes may lie in the water.')

def game_ground(game):
    """Dry, reachable ground around this game (ground.Ground), or None while it is not known. Starts the download."""
    if MAP_TILES_URL.lower() == 'off' or game.status != 'active':
        return None
    st = _GROUNDS.setdefault(game.code, {'ground': None, 'state': 'new', 'since': _now_ts(), 'tries': 0})
    pf = get_playfield(game)
    start = st['state'] == 'new' or (st['state'] == 'failed' and st['tries'] < GROUND_TRIES
                                     and _now_ts() - st['last_try'] > GROUND_RETRY_SEC)
    if st['state'] == 'ready' and not pf:                       # no field: follow the players when they walk away
        centre = _lootbox_center(game)
        start = botlib.haversine(*centre, *st['centre']) > _loot_distances(game)[1] / 2
    bbox = _ground_bbox(game) if start else None
    if bbox:
        import gevent
        st.update(state='loading', tries=st['tries'] + 1, last_try=_now_ts(), centre=_lootbox_center(game))
        gevent.spawn(_load_ground, game.code, bbox)
    return st['ground']

def ground_pending(game):
    """True in the first seconds of a game, while the map is still on its way."""
    if game_ground(game) or game.status != 'active':
        return False
    st = _GROUNDS.get(game.code)
    return bool(st) and st['state'] in ('new', 'loading') and st['tries'] <= 1 and _now_ts() - st['since'] < GROUND_WAIT_SEC

def warm_up_ground(game):
    """Lobby: fetch the map of the drawn field already, so the boxes are there the moment the game starts."""
    if MAP_TILES_URL.lower() == 'off' or not get_playfield(game):
        return
    import gevent
    bbox = _ground_bbox(game)
    def fetch():
        try:
            gevent.get_hub().threadpool.spawn(groundlib.fetch, bbox, MAP_TILES_URL, OVERPASS_URL, TERRAIN_CACHE_DIR).get()
        except Exception as e:
            app.logger.info(f'Map data not loaded in the lobby yet: {e}')
    gevent.spawn(fetch)

def _random_lootbox_point(game):
    """Random spot for a box, shelter or mission: in the field, not in a forbidden area and (map known) on dry ground."""
    pf = get_playfield(game)
    ground = game_ground(game)
    if ground:
        near = {} if pf else dict(zip(('near', 'min_m', 'max_m'), (_lootbox_center(game), *_loot_distances(game))))
        spot = ground.spot(*((pf['points'], pf.get('forbidden')) if pf else ()), **near)
        if spot:
            return spot
    if pf and len(pf.get('points') or []) >= 3:
        pts = pf['points']
        min_lat = min(p['lat'] for p in pts); max_lat = max(p['lat'] for p in pts)
        min_lng = min(p['lng'] for p in pts); max_lng = max(p['lng'] for p in pts)
        inside = None
        for _ in range(200):
            lat = random.uniform(min_lat, max_lat)
            lng = random.uniform(min_lng, max_lng)
            if _point_in_poly(lat, lng, pts):
                inside = round(lat, 7), round(lng, 7)
                if forbidden_penetration_m(pf, lat, lng) <= 0:
                    return inside
        if inside:
            return inside
    return _destination_point(*_lootbox_center(game), random.uniform(*_loot_distances(game)), random.uniform(0, 360))

THEMED_LOOT = {
    'kerst': ('Cadeaupakket', 'Kerststerren', 'Sneeuwradar', 'Kerstmagie', 'Wintermantel', 'Sneeuwstorm', 'Warme chocolademelk'),
    'sinterklaas': ('Pakjeszak', 'Chocolademunten', 'Pakjesspoor', 'Pepernotenboost', 'Magische mantel', 'Pepernotenwolk', 'Speculaas'),
    'halloween': ('Griezelkist', 'Spookmunten', 'Geestenradar', 'Heksendrank', 'Spookmantel', 'Vloekgolf', 'Geneesdrank'),
    'pasen': ('Paasmand', 'Gouden eieren', 'Eierspoor', 'Lentekracht', 'Beschermend ei', 'Lenteflits', 'Wortelsap'),
    'koningsdag': ('Oranje verrassingskist', 'Oranjemunten', 'Feestradar', 'Koningsboost', 'Oranje schild', 'Confettigolf', 'EHBO-set'),
    'oudennieuw': ('Feestpakket', 'Geluksmunten', 'Lichtsignaal', 'Nieuwjaarsboost', 'Feestschild', 'Lichtflits', 'EHBO-set'),
    'zomer': ('Strandtas', 'Zonneschelpen', 'Strandradar', 'Zonneboost', 'Zonneschild', 'Watergolf', 'Verfrissing'),
    'gaming': ('Power-up kist', 'XP', 'Minimap-scan', 'Overdrive', 'Forcefield', 'Stun pulse', 'Health pack'),
    'film': ('Rekwisietenkoffer', 'Filmsterren', 'Spoorzoeker', 'Actieboost', 'Stuntschild', 'Lichtflits', 'EHBO-kit'),
    'neon': ('Datakluis', 'Credits', 'Scanner', 'Overclock', 'Energieschild', 'EMP', 'Medkit'),
    'zombiesurvival': ('Voorraadkist', 'Overlevingspunten', 'Infectiescanner', 'Adrenaline', 'Pantservest', 'Stoorzender', 'EHBO-kit'),
}
def loot_theme(game):
    theme = get_game_sound_theme(game)
    words = THEMED_LOOT.get(theme.slug if theme else '', ('Dropbox','Punten','Intel','Power','Schild','EMP','Medkit'))
    return dict(zip(('box','points','intel','cooldown','shield','emp','medkit'), words))

def get_game_lootboxes(game):
    extras = get_game_extras(game)
    if not extras.get('dropboxes'):
        return []
    raw = SiteSetting.get(_lootboxes_key(game.id), '')
    try:
        boxes = json.loads(raw) if raw else []
    except Exception:
        boxes = []
    if isinstance(boxes, dict):
        boxes = boxes.get('boxes', [])
    if ground_pending(game):
        return []
    known = game_ground(game) is not None
    if boxes:
        pf = get_playfield(game)
        moved = False
        for b in boxes:                                 # a smaller field, or a spot from before the map was known
            if not _point_ok(game, pf, float(b['lat']), float(b['lng'])) or (known and not b.get('dry')):
                b['lat'], b['lng'] = _random_lootbox_point(game)
                b['dry'] = known
                moved = True
        if moved:
            SiteSetting.set(_lootboxes_key(game.id), json.dumps(boxes))
        return boxes
    total = int(extras.get('dropboxes_global') or 0) + int(extras.get('dropboxes_per_team') or 0) * 2
    total = max(0, min(13, total))
    teams = (['all'] * int(extras.get('dropboxes_global') or 0) +
             ['hunter'] * int(extras.get('dropboxes_per_team') or 0) +
             ['runner'] * int(extras.get('dropboxes_per_team') or 0))
    if extras.get('game_style') == 'zombie':
        teams = ['runner'] * total
    boxes = []
    for i, team in enumerate(teams[:total], start=1):
        lat, lng = _random_lootbox_point(game)
        boxes.append({
            'id': i,
            'team': team,
            'lat': lat,
            'lng': lng,
            'dry': known,
            'status': 'available',
            'label': 'Algemeen' if team == 'all' else ('Hunters' if team == 'hunter' else 'Runners'),
        })
    SiteSetting.set(_lootboxes_key(game.id), json.dumps(boxes))
    return boxes

def lootboxes_for(game, player):
    """The boxes on this player's map. Runners: their own and the general ones. Hunters: all of them, so they know
    where runners will go; `mine` tells which ones they can open."""
    return [{**{k: b.get(k) for k in ('id', 'team', 'lat', 'lng', 'label')}, 'mine': b.get('team') in ('all', player.role)}
            for b in get_game_lootboxes(game) if player.role == 'hunter' or b.get('team') in ('all', 'runner')]

@app.route('/api/game/<code>/lootbox/<int:box_id>/claim', methods=['POST'])
@login_required
def api_claim_lootbox(code, box_id):
    game = Game.query.filter_by(code=code).first_or_404()
    me = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    if game.status != 'active': return jsonify(error='Spel niet actief'), 400
    if me.is_caught or me.is_offline or me.is_paused or get_game_pause_state(game).get('active'):
        return jsonify(error='Nu niet beschikbaar'), 400
    if me.last_lat is None or me.last_lon is None or gps_age(me) is None or gps_age(me) > 25:
        return jsonify(error='Wacht op actuele GPS'), 400
    words = loot_theme(game)
    if get_game_extras(game).get('game_style') == 'zombie' and me.role != 'runner':
        return jsonify(error='Alleen overlevenden kunnen voorraden verzamelen.'), 403
    boxes = get_game_lootboxes(game)
    box = next((b for b in boxes if int(b.get('id', -1)) == box_id), None)
    if not box: return jsonify(error='Dropbox niet gevonden'), 404
    if box.get('team') not in ('all', me.role):
        return jsonify(error='Deze dropbox is niet voor jouw team'), 403
    dist = haversine(me.last_lat, me.last_lon, float(box['lat']), float(box['lng']))
    if dist > 10:
        return jsonify(error=f'Te ver weg: {round(dist)}m'), 400

    rewards = [
        ('points_small', 40), ('points_medium', 25), ('intel', 18),
        ('cooldown', 10), ('points_big', 5), ('shield', 2), ('emp', 6),
    ]
    if get_playfield(game):
        rewards.append(('medkit', 7))                                # only useful when there is a life bar
    if me.role == 'runner' and shelters_locked(game):
        rewards.append(('key', 40))                                  # about one in three boxes
    count = random.choices([1, 2, 3], weights=[65, 28, 7], k=1)[0]
    effects = get_game_effects(game)
    messages = []
    details = []                                                    # what the player sees in the reveal
    total_points = 0
    rare_reward = False
    for _ in range(count):
        effect = random.choices([r[0] for r in rewards], weights=[r[1] for r in rewards], k=1)[0]
        if effect == 'points_small':
            pts = 1 if box.get('team') == 'all' else 2
            total_points += pts
            messages.append(f'+{pts} punten')
            details.append({'type': 'points_small', 'title': f'+{pts} punten', 'sub': 'Bonuspunten', 'rare': False})
        elif effect == 'points_medium':
            pts = 3 if box.get('team') == 'all' else 4
            total_points += pts
            messages.append(f'+{pts} punten')
            details.append({'type': 'points_medium', 'title': f'+{pts} punten', 'sub': 'Bonuspunten', 'rare': False})
        elif effect == 'points_big':
            pts = 6 if box.get('team') == 'all' else 8
            total_points += pts
            rare_reward = True
            messages.append(f'zeldzame bonus +{pts} punten')
            details.append({'type': 'points_big', 'title': f'+{pts} punten', 'sub': 'Zeldzame bonus!', 'rare': True})
        elif effect == 'cooldown':
            effects.setdefault('cooldowns', {})[str(current_user.id)] = _now_ts()
            messages.append('class-power direct klaar')
            details.append({'type': 'cooldown', 'title': 'Power direct klaar', 'sub': 'Je class-kracht is meteen weer te gebruiken', 'rare': False})
        elif effect == 'intel':
            opp, d = _nearest_opponent(game, me)
            if opp:
                intel = f'dichtste tegenstander {round(d)}m richting {_bearing_text(me.last_lat, me.last_lon, opp.last_lat, opp.last_lon)}'
            else:
                intel = 'geen tegenstander met GPS gevonden'
            messages.append('intel: ' + intel)
            details.append({'type': 'intel', 'title': 'Intel', 'sub': intel, 'rare': False})
        elif effect == 'shield':
            effects.setdefault('shields', {})[str(current_user.id)] = _now_ts() + 120
            rare_reward = True
            messages.append('zeldzaam schild voor 2 minuten')
            details.append({'type': 'shield', 'title': 'Schild', 'sub': 'Beschermd voor 2 minuten', 'rare': True})
        elif effect in ITEM_INFO:
            if not give_item(effects, current_user.id, effect):
                total_points += 2
                messages.append(f"+2 punten (je zak met {ITEM_INFO[effect]['name']} zit vol)")
                details.append({'type': 'points_small', 'title': '+2 punten', 'sub': f"Je zak met {ITEM_INFO[effect]['name']} zit vol", 'rare': False})
            elif effect == 'key':
                messages.append('een sleutel voor een schuilkelder')
                details.append({'type': 'key', 'title': 'Sleutel gevonden!', 'sub': 'Voor een schuilkelder: ga erin staan en tik op de sleutel', 'rare': True})
            else:
                rare_reward = rare_reward or effect == 'emp'
                messages.append(f"{ITEM_INFO[effect]['name']} (knop op de kaart)")
                details.append({'type': effect, 'title': ITEM_INFO[effect]['name'], 'sub': 'Zit in je zak: gebruik hem met de knop op de kaart', 'rare': effect == 'emp'})
    if total_points:
        me.points += total_points
        current_user.total_points += total_points
    award_lootbox_badges(current_user.id, rare_reward, game.id)
    save_game_effects(game, effects)
    mission_pts = mission_on_lootbox(game, me, current_user)
    if mission_pts:
        messages.append(f'missie gehaald +{_fmt_pts(mission_pts)}')
        details.append({'type': 'points_big', 'title': f'+{_fmt_pts(mission_pts)} punten', 'sub': 'Missie gehaald', 'rare': True})
    for detail in details:
        kind = detail['type']
        if kind.startswith('points_'):
            detail['title'] = detail['title'].replace('punten', words['points'].lower())
        elif kind in words:
            detail['title'] = words[kind]
    msg = words['box'] + ' geopend: ' + ', '.join(messages)
    for old, new in (('EMP', words['emp']), ('Medkit', words['medkit']), ('intel:', words['intel']+':'), ('schild', words['shield'].lower())):
        msg = msg.replace(old, new)

    new_lat, new_lng = _random_lootbox_point(game)
    box.update({'lat': new_lat, 'lng': new_lng, 'dry': game_ground(game) is not None, 'status': 'available',
                'claimed_by': current_user.id})
    SiteSetting.set(_lootboxes_key(game.id), json.dumps(boxes))
    db.session.commit()
    hub.broadcast(code, 'lootbox_claimed', {
        'user_id': current_user.id,
        'codename': me.codename or current_user.username,
        'box_id': box_id,
        'message': f"{me.codename or current_user.username} heeft een {words['box'].lower()} geopend.",    # not what was in it
    })
    return jsonify(success=True, message=msg, points=round(me.points, 2), lootboxes=lootboxes_for(game, me), rewards=details,
                   items=items_view(effects, current_user.id, game), mission_done=mission_pts)

def game_icons():
    """Pictures the admin uploaded for the game screen: map markers, lootbox rewards, class powers."""
    keys = ['img_marker_hunter', 'img_marker_runner', 'img_loot_box'] + [k for k, _ in IMAGE_SLOTS_FLAT if k.startswith('img_loot_')] \
           + [f'img_class_{c["id"]}' for c in CLASS_LOADOUTS]
    out = {}
    for k in keys:
        u = site_image(k)
        if u:
            out[k[4:]] = u                                  # 'marker_hunter', 'loot_emp', 'class_codekraker'
    theme = getattr(__import__('flask').g,'theme_override',None)
    if theme_skin(theme)=='christmas':
        for key in ('gift-open','mission','shelter','snowball','shield','lightning','tracker','compass'):
            out[key.replace('-','_')]=f'/static/img/vx-christmas-item-{key}.webp'
    elif theme and theme.slug in SEASONAL_PACKS:
        for key, card in {'gift_open':'loot','mission':'missions','shelter':'survival','shield':'survival',
                          'lightning':'gadgets','tracker':'hunter','compass':'adventure'}.items():
            filename = seasonal_asset(theme.slug, card)
            if filename:
                out[key] = '/backgrounds/' + filename
    return out

# -- Items (EMP, Medkit), Lokaas, schuilkelders and the ways of catching ----------------------------
ITEM_MAX = 2                    # at most 2 of the same item in your pocket
ITEM_INFO = {
    'emp': {'name': 'EMP', 'icon': 'fa-bolt-lightning',
            'desc': 'Zet de powers van tegenstanders binnen 50 m terug op cooldown en ruimt hun vallen op.'},
    'medkit': {'name': 'Medkit', 'icon': 'fa-kit-medical', 'desc': 'Vult je levensbalk meteen helemaal op.'},
    'key': {'name': 'Sleutel', 'icon': 'fa-key',
            'desc': 'Opent één keer een schuilkelder. Blijf in de cirkel: je volgende locatie komt dan 90 seconden later bij de hunters.'},
}
EMP_RADIUS_M = 50
DECOY_SEC = 120                 # Lokaas: how long the fake runner stays on the hunters' map
SHELTER_RADIUS_M = 20
SHELTER_WOBBLE_M = 15           # opened with a key: GPS wobbling at the edge does not throw you out
SHELTER_PROTECT_SEC = 90        # a location update that falls within 90 s after entering comes at entering + 90 s
CATCH_MODES = ('tag', 'lasso', 'freeze')
CATCH_MODE_NAME = {'tag': 'Tikken', 'lasso': 'Lasso', 'freeze': 'Freezegun'}
LASSO_RANGE_M = 20
LASSO_SURE_M = 8                # closer than this the lasso always hits
LASSO_MIN_CHANCE = 0.5          # chance at the edge of the range
LASSO_COOLDOWN_SEC = 60
FREEZE_RANGE_M = 25
FREEZE_SEC = 20
FREEZE_GRAB_M = 8
FREEZE_BREAK_M = 20             # moving further than this while frozen = caught
FREEZE_COOLDOWN_SEC = 90
FREEZE_IMMUNE_SEC = 30
CATCH_GPS_FRESH_SEC = 45        # only runners with a recent GPS position can be lassoed / frozen
CLASS_MIN_COOLDOWN = {'codekraker': 300, 'bomexpert': 300, 'laserwachter': 300, 'saboteur': 360,
                      'glitcher': 300, 'lokvogel': 300, 'trackerschutter': 300}
TRACKER_RANGE_M = 25
TRACKER_SEC = 90

def tracker_left(effects, runner_id):
    tr = (effects.get('trackers') or {}).get(str(runner_id))
    if not tr:
        return 0
    return max(0, int(math.ceil(float(tr['until']) - _now_ts())))

def class_cooldown_for(cls):
    return max(int(cls.get('cooldown_sec') or 180), CLASS_MIN_COOLDOWN.get(cls.get('id'), 180))

def player_items(effects, user_id):
    inv = (effects.get('items') or {}).get(str(user_id)) or {}
    return {k: int(v) for k, v in inv.items() if k in ITEM_INFO and int(v or 0) > 0}

def give_item(effects, user_id, item):
    inv = effects.setdefault('items', {}).setdefault(str(user_id), {})
    if int(inv.get(item, 0) or 0) >= ITEM_MAX:
        return False
    inv[item] = int(inv.get(item, 0) or 0) + 1
    return True

def items_view(effects, user_id, game=None):
    words = loot_theme(game) if game else {}
    return [{'id': k, 'count': n, **ITEM_INFO[k], 'name': words.get(k, ITEM_INFO[k]['name'])} for k, n in player_items(effects, user_id).items()]

@app.route('/api/game/<code>/item', methods=['POST'])
@login_required
def api_use_item(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    if game.status != 'active': return jsonify(error='Spel niet actief'), 400
    if get_game_pause_state(game).get('active'): return jsonify(error='Pauze actief'), 400
    if me.is_caught: return jsonify(error='Je bent al af'), 400
    item = (request.get_json(silent=True) or {}).get('item')
    effects = get_game_effects(game)
    if player_items(effects, current_user.id).get(item, 0) <= 0:
        return jsonify(error='Dat heb je niet'), 400
    if item == 'emp':
        if me.last_lat is None: return jsonify(error='GPS nog niet klaar'), 400
        now = _now_ts()
        hit = []
        for p in game.players:
            if p.role == me.role or p.is_caught or p.last_lat is None:
                continue
            if haversine(me.last_lat, me.last_lon, p.last_lat, p.last_lon) > EMP_RADIUS_M:
                continue
            cls = get_player_class(game, p.user_id)
            if cls:
                effects.setdefault('cooldowns', {})[str(p.user_id)] = now + class_cooldown_for(cls)
            (effects.get('decoys') or {}).pop(str(p.user_id), None)
            hit.append(p)
        traps = [h for h in effects.get('hazards', []) if h.get('owner_role') != me.role and
                 haversine(me.last_lat, me.last_lon, float(h['lat']), float(h['lng'])) <= EMP_RADIUS_M]
        if not hit and not traps:
            return jsonify(error='Geen tegenstander of val binnen 50 m. Je EMP is bewaard.'), 400
        effects['hazards'] = [h for h in effects.get('hazards', []) if h not in traps]
        parts = []
        if hit: parts.append(f'{len(hit)} tegenstander' + ('s' if len(hit) > 1 else '') + ' uitgeschakeld')
        if traps: parts.append(f'{len(traps)} val' + ('len' if len(traps) > 1 else '') + ' opgeruimd')
        msg = 'EMP! ' + ' en '.join(parts) + '.'
        hub.broadcast(code, 'emp_blast', {'user_id': current_user.id, 'codename': me.codename or current_user.username,
                                          'hit_ids': [p.user_id for p in hit], 'message': msg})
    elif item == 'medkit':
        zp = get_zone_pressure(game, current_user.id)
        if zp['seconds'] <= 0:
            return jsonify(error='Je leven is al vol. Je medkit is bewaard.'), 400
        try:
            zs = json.loads(SiteSetting.get(_zone_state_key(game.id), '{}') or '{}')
        except Exception:
            zs = {}
        it = zs.get(str(current_user.id)) or {}
        it.update({'seconds': 0.0, 'last_ts': _now_ts()})
        zs[str(current_user.id)] = it
        SiteSetting.set(_zone_state_key(game.id), json.dumps(zs))
        msg = 'Medkit gebruikt: je leven is weer vol.' + (' Ga wel terug in het veld!' if zp.get('outside') else '')
    elif item == 'key':
        if me.role != 'runner': return jsonify(error='Alleen runners kunnen schuilen'), 400
        if not game.is_headstart_over:
            return jsonify(error='Wacht tot de voorsprong voorbij is. Je sleutel is bewaard.'), 400
        shelter = shelter_at(game, me.last_lat, me.last_lon) if me.last_lat is not None else None
        if not shelter:
            return jsonify(error=f'Je staat niet bij een schuilkelder (binnen {SHELTER_RADIUS_M} m). Je sleutel is bewaard.'), 400
        rel = _runner_rel_elapsed(game)
        cur = (effects.get('shelter_in') or {}).get(str(current_user.id)) or {}
        if cur.get('id') == shelter['id'] and rel < float(cur.get('until') or math.inf):
            return jsonify(error='Deze schuilkelder is al open. Je sleutel is bewaard.'), 400
        effects.setdefault('shelter_in', {})[str(current_user.id)] = {'id': shelter['id'], 'since': rel, 'key': True}
        msg = f'De schuilkelder is open! Blijf in de cirkel: je volgende locatie komt {SHELTER_PROTECT_SEC} seconden later bij de hunters.'
    else:
        return jsonify(error='Onbekend item'), 400
    effects['items'][str(current_user.id)][item] -= 1
    save_game_effects(game, effects)
    db.session.commit()
    return jsonify(success=True, message=msg, items=items_view(effects, current_user.id, game),
                   zone_pressure=get_zone_pressure(game, current_user.id))

# ---- Schuilkelders: fixed spots everybody sees; inside one your location update comes later --------
def get_game_shelters(game):
    ex = get_game_extras(game)
    n = int(ex.get('shelters') or 0)
    if n <= 0 or game.live_tracking:
        return []
    effects = get_game_effects(game)
    sh = effects.get('shelters')
    if isinstance(sh, list) and len(sh) == n:
        return sh
    if game.status != 'active' or not any(p.last_lat is not None for p in game.players) or ground_pending(game):
        return []                                                    # wait until we know where the game is
    pf = get_playfield(game)
    spots = []
    for i in range(n):
        best = None; pick = None
        for attempt in range(80):
            lat, lng = _random_lootbox_point(game)
            if pf and forbidden_penetration_m(pf, lat, lng) > 0:
                continue
            best = best or (lat, lng)
            if all(haversine(lat, lng, s['lat'], s['lng']) >= 150 for s in spots):
                pick = (lat, lng); break
        lat, lng = pick or best or _random_lootbox_point(game)
        spots.append({'id': i + 1, 'lat': lat, 'lng': lng, 'radius': SHELTER_RADIUS_M})
    effects['shelters'] = spots
    save_game_effects(game, effects)
    return spots

def shelters_locked(game):
    """Shelters need a key from a lootbox. Without lootboxes nobody could find one, so then they are simply open."""
    ex = get_game_extras(game)
    return bool(ex.get('shelters') and ex.get('dropboxes') and ex.get('shelter_key')) and not game.live_tracking

def shelter_at(game, lat, lon):
    return next((s for s in get_game_shelters(game) if haversine(lat, lon, s['lat'], s['lng']) <= s['radius']), None)

def _runner_rel_elapsed(game):
    """Game time since the end of the head start (the clock of the location updates)."""
    return max(0.0, float(game.effective_elapsed or 0) - int(game.headstart_minutes or 0) * 60)

def update_shelter(game, me, lat, lon):
    """Runner location update: remember when the runner entered a shelter (forget it on leaving)."""
    if me.role != 'runner' or me.is_caught or not game.is_headstart_over:
        return None
    shelters = get_game_shelters(game)
    if not shelters:
        return None
    rel = _runner_rel_elapsed(game)
    effects = get_game_effects(game)
    st = effects.setdefault('shelter_in', {})
    key = str(me.user_id)
    inside = shelter_at(game, lat, lon)
    cur = st.get(key)
    just = False
    if shelters_locked(game):
        opened = next((s for s in shelters if cur and s['id'] == cur.get('id')), None)
        if (opened and rel < float(cur.get('until') or math.inf)
                and haversine(lat, lon, opened['lat'], opened['lng']) <= opened['radius'] + SHELTER_WOBBLE_M):
            return {'id': opened['id'], 'open': True}
        if st.pop(key, None):                                         # walked away, or the key has done its work
            save_game_effects(game, effects)
        if not inside:
            return None
        return {'id': inside['id'], 'locked': True, 'has_key': bool(player_items(effects, me.user_id).get('key'))}
    if inside and (not cur or cur.get('id') != inside['id']):
        st[key] = {'id': inside['id'], 'since': rel}; just = True
        save_game_effects(game, effects)
    elif not inside and cur:
        st.pop(key, None)
        save_game_effects(game, effects)
    if not inside:
        return None
    return {'id': inside['id'], 'just_entered': just,
            'protect_left': max(0, int(float(st[key]['since']) + SHELTER_PROTECT_SEC - rel))}

def _shelter_delay(game, player, slot, boundary, current):
    """When the runner sits in a shelter at the moment the hunters would get the location (`boundary`) and entered
    it less than 90 s before, the update comes 90 s after entering. Never two updates in a row.
    Opened with a key: the update comes 90 s late, however long you waited for it. One key = one update."""
    if game.live_tracking or slot <= 0:
        return None
    effects = get_game_effects(game)
    sin = (effects.get('shelter_in') or {}).get(str(player.user_id))
    since = float((sin or {}).get('since') or 0)
    if not sin or since > boundary + 2:
        return None
    if sin.get('key'):
        if sin.get('until'):
            return None
        sin['until'] = boundary + SHELTER_PROTECT_SEC
        save_game_effects(game, effects)
        return sin['until']
    if current.get('delayed_slot') is not None and int(current['delayed_slot']) == slot - 1:
        return None
    return since + SHELTER_PROTECT_SEC if boundary - since < SHELTER_PROTECT_SEC else None

# ---- Ways of catching -------------------------------------------------------------------------
def catch_min_progress(game):
    return 0 if get_game_extras(game).get('game_style') == 'zombie' else CATCH_MIN_PROGRESS_PCT

def catch_mode(game):
    m = get_game_extras(game).get('catch_mode') or 'tag'
    return m if m in CATCH_MODES else 'tag'

def catch_reach_m(hunter, runner):
    """How far apart two phones may be on the map and still count as next to each other. One phone is easily 5 to
    15 m off, so the accuracy both phones report is added to arm's length (never more than 20 m per phone)."""
    return CATCH_MAX_DISTANCE_M + sum(min(CATCH_GPS_SLACK_M, 10 if p.last_accuracy is None else max(0, p.last_accuracy))
                                      for p in (hunter, runner))

def grab_slack_m(hunter, runner):
    """The same idea for the lasso and the freezegun, which already reach further: at most 10 m extra."""
    return min(10, ((hunter.last_accuracy or 0) + (runner.last_accuracy or 0)) / 2)

# When GPS cannot tell (bad reception, a phone that slept), the runner answers 'were you tagged?' on the own phone.
CATCH_ASK_M = 100               # further away than this (plus what you can run since the last fix): just too far
CATCH_ASK_SEC = 60              # the question stays open this long
CATCH_NO_SEC = 30               # after 'no' the hunter has to wait this long before asking again

def catch_question(effects, runner_id):
    """The open question on a runner's phone: {'by': hunter id, 'until': ts}, or None."""
    q = (effects.get('catch_ask') or {}).get(str(runner_id))
    return q if q and not q.get('denied') and float(q['until']) > _now_ts() else None

def catch_ask_view(game, effects, me):
    q = catch_question(effects, me.user_id) if me.role == 'runner' and not me.is_caught else None
    by = q and GamePlayer.query.filter_by(game_id=game.id, user_id=q['by']).first()
    return {'by_codename': by.codename or by.user.username, 'left': int(math.ceil(float(q['until']) - _now_ts()))} if by else None

def ask_runner_if_caught(game, me, runner):
    """Hunter `me` says he tagged `runner`, but GPS cannot confirm it. Put the question on the runner's phone."""
    effects = get_game_effects(game)
    now = _now_ts()
    name = runner.codename or 'de runner'
    old = (effects.get('catch_ask') or {}).get(str(runner.user_id)) or {}
    left = int(math.ceil(float(old.get('until') or 0) - now))
    if left > 0 and old.get('denied'):
        return jsonify(error=f'{name} zegt dat het niet klopt. Probeer het over {left}s opnieuw.'), 400
    if left <= 0 or old.get('by') != me.user_id:
        effects.setdefault('catch_ask', {})[str(runner.user_id)] = {'by': me.user_id, 'until': now + CATCH_ASK_SEC}
        save_game_effects(game, effects)
        db.session.commit()
        hub.broadcast(game.code, 'catch_ask', {'runner_id': runner.user_id, 'hunter_id': me.user_id,
                                               'by_codename': me.codename, 'seconds': CATCH_ASK_SEC})
    return jsonify(success=True, asked=True, caught=False,
                   message=f'De GPS is nu niet precies genoeg. Op de telefoon van {name} staat een vraag: tik daar op Ja.')


# Discrete lives are separate from the existing regenerating out-of-zone bar.
def role_lives(game, role):
    return max(1, min(10, int(get_game_extras(game).get(role + '_lives', 1))))

def player_max_lives(player):
    return player.max_lives if player.max_lives is not None else role_lives(player.game, player.role)

def lives_remaining(player):
    return 0 if player.is_caught else (player.lives_left if player.lives_left is not None else player_max_lives(player))

# Virtual runners must be visible nearby, just as a physical runner would be.
# This is a distance-based approximation, not line-of-sight through buildings.
BOT_SIGHT_RADIUS_M = 75

def nearby_bot_sighting(game, observer, runner, paused=False):
    """Viewer-private live position, never a shared hunter snapshot."""
    if (game.status != 'active' or game.is_finished or not game.is_headstart_over
            or observer.role != 'hunter' or observer.is_caught or observer.is_paused
            or paused or runner.role != 'runner' or not runner.user.is_bot
            or runner.is_caught or runner.is_offline or runner.is_paused):
        return None
    age, bot_age = gps_age(observer), gps_age(runner)
    if (not observer.gps_enabled or not runner.gps_enabled
            or age is None or age > 25 or bot_age is None or bot_age > 12):
        return None
    coords = (observer.last_lat, observer.last_lon, runner.last_lat, runner.last_lon)
    if any(v is None or not math.isfinite(v) for v in coords):
        return None
    distance = haversine(*coords)
    if distance > BOT_SIGHT_RADIUS_M:
        return None
    return {'lat': runner.last_lat, 'lon': runner.last_lon,
            'observed_at': utc_iso(runner.last_gps_at), 'distance': round(distance)}

def gps_age(player):
    if not player.last_gps_at:
        return None
    return max(0, int((datetime.utcnow() - player.last_gps_at).total_seconds()))

def fix_datetime(data):
    # Client timestamp has already passed validated_fix. Repeated delivery of a
    # cached position must not extend the age of the server-side GPS fix.
    if data.get('fix_at') is not None:
        return datetime.fromtimestamp(float(data['fix_at']) / 1000, tz=timezone.utc).replace(tzinfo=None)
    return datetime.utcnow()

def validated_fix(data):
    try:
        lat, lon = float(data['lat']), float(data['lon'])
        acc = float(data.get('accuracy', 0))
        speed = float(data['speed']) if data.get('speed') is not None else None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180 and 0 <= acc <= 10000):
            return None
        if speed is not None and (not math.isfinite(speed) or not 0 <= speed <= 100):
            speed = None
        # The browser sends the acquisition time; a stored/stale fix isn't a fresh GPS update.
        if data.get('fix_at') is not None:
            age = time.time() - float(data['fix_at']) / 1000
            if not math.isfinite(age) or age > 30 or age < -15:
                return None
        return lat, lon, acc, speed
    except (TypeError, ValueError, KeyError, OverflowError):
        return None

SHOT_RANGE_M = 50
SHOT_ANGLE_DEG = 30
SHOT_COOLDOWN_SEC = 12
HIT_PROTECTION_SEC = 10
SHOT_GPS_FRESH_SEC = 20
from gevent.lock import RLock
_life_lock = RLock()

def shot_cooldown(player):
    if not player.last_shot_at: return 0
    return max(0, math.ceil(SHOT_COOLDOWN_SEC - (datetime.utcnow() - player.last_shot_at).total_seconds()))

def hit_protected(player):
    return bool((player.last_hit_at and (datetime.utcnow() - player.last_hit_at).total_seconds() < HIT_PROTECTION_SEC)
                or loot_shield_left(player.game, player.user_id))

def subtract_life(player):
    player.max_lives = player_max_lives(player)
    player.lives_left = max(0, lives_remaining(player) - 1)
    player.last_hit_at = datetime.utcnow()
    return player.lives_left

def aim_bearing(lat1, lon1, lat2, lon2):
    a, b = math.radians(lat1), math.radians(lat2)
    d = math.radians(lon2 - lon1)
    return math.degrees(math.atan2(math.sin(d) * math.cos(b),
                       math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(d))) % 360

def angle_delta(a, b):
    return abs((a - b + 180) % 360 - 180)

def fresh_for_shot(p):
    age = gps_age(p)
    return (age is not None and age <= SHOT_GPS_FRESH_SEC and p.last_lat is not None and
            p.last_lon is not None and p.last_accuracy is not None and 0 <= p.last_accuracy <= 35)

@app.route('/api/game/<code>/lives', methods=['POST'])
@login_required
def configure_lives(code):
    game = Game.query.filter_by(code=code).first_or_404()
    if game.creator_id != current_user.id:
        return jsonify(error='Alleen de spelmaker'), 403
    if game.status != 'lobby' or game.countdown_until:
        return jsonify(error='Spel al gestart'), 400
    data = request.get_json(silent=True) or {}
    try:
        uid, count = int(data['user_id']), int(data['max_lives'])
        if not 1 <= count <= 10: raise ValueError()
    except (ValueError, KeyError, TypeError):
        return jsonify(error='Kies 1 t/m 10 levens'), 400
    p = GamePlayer.query.filter_by(game_id=game.id, user_id=uid).first_or_404()
    p.max_lives = count
    db.session.commit()
    return jsonify(success=True, max_lives=count)

@app.route('/api/game/<code>/snowball', methods=['POST'])
@login_required
def api_snowball(code):
    # A purely virtual outdoor game action. No camera, no weapon, no target coordinates sent to the client.
    with _life_lock:
        game = Game.query.filter_by(code=code).first_or_404()
        me = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
        if not me or me.role != 'runner':
            return jsonify(error='Alleen runners kunnen sneeuwballen gooien'), 403
        if game.status != 'active' or game.is_finished or not game.is_headstart_over or me.is_caught:
            return jsonify(error='Nu niet beschikbaar'), 400
        if not get_game_extras(game).get('snowball_enabled'):
            return jsonify(error='Sneeuwballen staan uit'), 400
        if get_game_pause_state(game).get('active') or me.is_paused or me.is_offline:
            return jsonify(error='Niet tijdens pauze of offline'), 400
        if shot_cooldown(me):
            return jsonify(error='Even wachten', cooldown=shot_cooldown(me)), 429
        if not fresh_for_shot(me):
            return jsonify(error='Wacht op nauwkeurige, actuele GPS'), 400
        try:
            heading = float((request.get_json(silent=True) or {})['heading'])
            if not math.isfinite(heading) or not 0 <= heading < 360: raise ValueError()
        except (ValueError, TypeError, KeyError):
            return jsonify(error='Kompas niet beschikbaar'), 400
        if playfield_status(game, me.last_lat, me.last_lon) in ('outside', 'forbidden'):
            return jsonify(error='Blijf in het veilige speelveld'), 400
        me.last_shot_at = datetime.utcnow()
        candidates = []
        for p in game.players.filter_by(role='hunter', is_caught=False):
            if p.is_offline or p.is_paused or not fresh_for_shot(p) or hit_protected(p):
                continue
            if playfield_status(game, p.last_lat, p.last_lon) in ('outside', 'forbidden'):
                continue
            dist = haversine(me.last_lat, me.last_lon, p.last_lat, p.last_lon)
            bearing = aim_bearing(me.last_lat, me.last_lon, p.last_lat, p.last_lon)
            if dist <= SHOT_RANGE_M and (dist <= 2 or angle_delta(heading, bearing) <= SHOT_ANGLE_DEG):
                candidates.append((dist, p.id, p))
        if not candidates:
            db.session.commit()
            return jsonify(success=True, hit=False, cooldown=SHOT_COOLDOWN_SEC, message='Mis! Probeer opnieuw na de cooldown.')
        _, _, target = min(candidates, key=lambda x: (x[0], x[1]))
        left = subtract_life(target)
        if left == 0:
            target.is_caught = True
            target.caught_at = datetime.utcnow()
            target.caught_by = me.user_id
        db.session.commit()
        hub.broadcast(code, 'life_hit', {'user_id': target.user_id, 'lives': left,
                      'max_lives': player_max_lives(target), 'by': me.user_id})
        if left == 0 and not game.players.filter_by(role='hunter', is_caught=False).count():
            finish_game(game, 'all_hunters_out')
        return jsonify(success=True, hit=True, cooldown=SHOT_COOLDOWN_SEC,
                       message='Raak! Een hunter verliest een leven.', lives=left)


def do_catch(game, me, runner, hunter_user, how='tag'):
    """Mark a runner as caught by hunter `me` (points, badges, broadcast, end of the game)."""
    if runner.is_caught or hit_protected(runner):
        return game.players.filter_by(role='runner', is_caught=False).count()
    left = subtract_life(runner)
    if left:
        # Non-final hit: remove one life, clear freezes and grant a brief escape window.
        effects = get_game_effects(game)
        for k in ('frozen', 'catch_ask'):
            (effects.get(k) or {}).pop(str(runner.user_id), None)
        save_game_effects(game, effects)
        db.session.commit()
        hub.broadcast(game.code, 'life_hit', {'user_id': runner.user_id, 'lives': left,
                      'max_lives': player_max_lives(runner), 'by': hunter_user.id})
        return game.players.filter_by(role='runner', is_caught=False).count()
    runner.is_caught = True; runner.caught_by = hunter_user.id
    runner.caught_at = datetime.utcnow()
    runner.real_name_revealed = True
    me.points += 10 * game.multiplier_for('hunter')
    hunter_user.total_points += 10 * game.multiplier_for('hunter')
    hunter_user.runners_caught += 1
    if game.started_at:
        elapsed_min = (datetime.utcnow() - game.started_at).total_seconds() / 60
        if elapsed_min < 15:
            award_badge(hunter_user.id, 'speed_hunter', game.id)
    effects = get_game_effects(game)
    for k in ('frozen', 'shelter_in', 'decoys', 'trackers', 'catch_ask'):
        (effects.get(k) or {}).pop(str(runner.user_id), None)
    save_game_effects(game, effects)
    db.session.commit()
    check_badges_after_game(hunter_user.id, game.id)
    hub.broadcast(game.code, 'runner_caught', {
        'runner_id': runner.user_id,
        'runner_codename': runner.codename,
        'runner_username': runner.user.username,
        'caught_by': hunter_user.username,
        'caught_by_id': hunter_user.id,
        'caught_by_codename': me.codename,
        'how': how,
    })
    remaining = GamePlayer.query.filter_by(game_id=game.id, role='runner', is_caught=False).count()
    if remaining == 0:
        finish_game(game, 'all_caught')
    return remaining

def _catch_candidates(game, me):
    """Runners with a fresh GPS position, nearest first, with their real distance to hunter `me`."""
    fresh = datetime.utcnow() - timedelta(seconds=CATCH_GPS_FRESH_SEC)
    out = []
    for p in game.players:
        if p.role != 'runner' or p.is_caught or hit_protected(p) or p.last_lat is None or not p.last_gps_at or p.last_gps_at < fresh:
            continue
        out.append((haversine(me.last_lat, me.last_lon, p.last_lat, p.last_lon), p))
    return sorted(out, key=lambda x: x[0])

def freeze_view(effects, user_id):
    fr = (effects.get('frozen') or {}).get(str(user_id))
    if not fr or float(fr['until']) <= _now_ts():
        return None
    return {'left': max(0, int(math.ceil(float(fr['until']) - _now_ts()))), 'lat': fr['lat'], 'lon': fr['lon']}

@app.route('/api/game/<code>/catch_action', methods=['POST'])
@login_required
def api_catch_action(code):
    """Lasso / freezegun: aim at the nearest runner. Freezegun: then grab the frozen runner."""
    game = Game.query.filter_by(code=code).first_or_404()
    me = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me or me.role != 'hunter': return jsonify(error='Alleen hunters'), 403
    if game.status != 'active': return jsonify(error='Spel niet actief'), 400
    if get_game_pause_state(game).get('active'): return jsonify(error='Pauze actief'), 400
    if me.is_caught: return jsonify(error='Je bent af'), 400
    if not game.is_headstart_over or game.progress_pct < catch_min_progress(game):
        return jsonify(error=f'Vangen kan pas vanaf {catch_min_progress(game)}% van de speeltijd.'), 400
    if me.last_lat is None or gps_age(me) is None or gps_age(me)>CATCH_GPS_FRESH_SEC:
        return jsonify(error='Wacht op actuele GPS'),400
    if off_field(game, me):
        return jsonify(error='Blijf in het veilige speelveld'),400
    mode = catch_mode(game)
    action = (request.get_json(silent=True) or {}).get('action')
    effects = get_game_effects(game)
    now = _now_ts()
    key = str(current_user.id)
    cd_left = max(0, int(math.ceil(float((effects.get('catch_cd') or {}).get(key, 0) or 0) - now)))
    cands = _catch_candidates(game, me)

    frozen = [(d, p) for d, p in cands if freeze_view(effects, p.user_id)]
    grab_m = FREEZE_GRAB_M + (grab_slack_m(me, frozen[0][1]) if frozen else 0)
    if action == 'grab' or (action == 'freeze' and mode == 'freeze' and frozen and frozen[0][0] <= grab_m):
        # one button: a frozen runner within reach is grabbed, otherwise the freezegun fires
        if not frozen:
            return jsonify(error='Er is geen bevroren runner. Bevries eerst iemand.'), 400
        d, runner = frozen[0]
        if d > grab_m:
            return jsonify(error=f'Nog {round(d)} m. Kom binnen {FREEZE_GRAB_M} m van de bevroren runner.'), 400
        remaining = do_catch(game, me, runner, current_user, how='freeze')
        return jsonify(success=True, caught=runner.is_caught, remaining=remaining,
                       message=(f'{runner.codename or "Runner"} gepakt! Nog {remaining} runners over.' if runner.is_caught else 'Raak! Eén leven minder.'))

    if action != mode or mode == 'tag':
        return jsonify(error='Die manier van vangen staat niet aan in dit spel'), 400
    if cd_left > 0:
        if mode == 'freeze' and frozen and frozen[0][0] <= FREEZE_RANGE_M:   # what matters now is the frozen runner
            return jsonify(error=f'Nog {round(frozen[0][0])} m. Kom binnen {FREEZE_GRAB_M} m van de bevroren runner.',
                           cooldown=cd_left), 400
        return jsonify(error=f'Nog even laden: {cd_left}s', cooldown=cd_left), 400

    if mode == 'lasso':
        inrange = [(d, p) for d, p in cands if d <= LASSO_RANGE_M]
        if not inrange:
            return jsonify(error=f'Geen runner binnen {LASSO_RANGE_M} m.'), 400
        d, runner = inrange[0]
        sure = LASSO_SURE_M + grab_slack_m(me, runner)
        chance = 1.0 if d <= sure else 1.0 - (d - sure) / (LASSO_RANGE_M - sure) * (1 - LASSO_MIN_CHANCE)
        effects.setdefault('catch_cd', {})[key] = now + LASSO_COOLDOWN_SEC
        save_game_effects(game, effects)
        if random.random() < chance:
            remaining = do_catch(game, me, runner, current_user, how='lasso')
            return jsonify(success=True, caught=runner.is_caught, remaining=remaining, cooldown=LASSO_COOLDOWN_SEC,
                           message=(f'Raak! {runner.codename or "Runner"} zit aan je lasso. Nog {remaining} runners over.' if runner.is_caught else 'Raak! Eén leven minder.'))
        return jsonify(success=True, caught=False, cooldown=LASSO_COOLDOWN_SEC,
                       message=f'Mis! De runner stond op {round(d)} m. Je lasso is over {LASSO_COOLDOWN_SEC}s weer klaar.')

    # freezegun
    immune = effects.get('freeze_immune') or {}
    inrange = [(d, p) for d, p in cands if d <= FREEZE_RANGE_M and not freeze_view(effects, p.user_id)
               and float(immune.get(str(p.user_id), 0) or 0) <= now]
    if not inrange:
        if frozen and frozen[0][0] <= FREEZE_RANGE_M:
            return jsonify(error=f'Nog {round(frozen[0][0])} m. Kom binnen {FREEZE_GRAB_M} m van de bevroren runner.'), 400
        return jsonify(error=f'Geen runner binnen {FREEZE_RANGE_M} m die je kunt bevriezen.'), 400
    d, runner = inrange[0]
    effects.setdefault('frozen', {})[str(runner.user_id)] = {'until': now + FREEZE_SEC, 'lat': runner.last_lat,
                                                             'lon': runner.last_lon, 'by': current_user.id}
    effects.setdefault('catch_cd', {})[key] = now + FREEZE_COOLDOWN_SEC
    save_game_effects(game, effects)
    hub.broadcast(code, 'runner_frozen', {'runner_id': runner.user_id, 'runner_codename': runner.codename,
                                          'by_id': me.user_id, 'by_codename': me.codename, 'seconds': FREEZE_SEC})
    return jsonify(success=True, frozen=True, cooldown=FREEZE_COOLDOWN_SEC, seconds=FREEZE_SEC,
                   message=f'Bevroren! Je hebt {FREEZE_SEC}s om binnen {FREEZE_GRAB_M} m te komen en op Pakken te drukken.')

def check_freeze(game, me, lat, lon, acc):
    """Runner location update while frozen: walking away (more than 20 m) means caught."""
    if me.role != 'runner' or me.is_caught:
        return None
    effects = get_game_effects(game)
    fr = (effects.get('frozen') or {}).get(str(me.user_id))
    if not fr:
        return None
    now = _now_ts()
    if float(fr['until']) <= now or loot_shield_left(game, me.user_id, effects):
        effects['frozen'].pop(str(me.user_id), None)
        effects.setdefault('freeze_immune', {})[str(me.user_id)] = now + FREEZE_IMMUNE_SEC
        save_game_effects(game, effects)
        return {'thawed': True}
    moved = haversine(lat, lon, float(fr['lat']), float(fr['lon']))
    if moved > FREEZE_BREAK_M and float(acc or 0) <= 35:
        hunter = GamePlayer.query.filter_by(game_id=game.id, user_id=fr['by']).first()
        hunter_user = db.session.get(User, fr['by'])
        if hunter and hunter_user:
            do_catch(game, hunter, me, hunter_user, how='freeze_move')
            return {'caught': bool(me.is_caught), 'moved': round(moved)}
    return {'left': max(0, int(math.ceil(float(fr['until']) - now))), 'moved': round(moved)}

@app.route('/api/game/<code>/class_power', methods=['POST'])
@login_required
def api_class_power(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    if game.status != 'active': return jsonify(error='Spel niet actief'), 400
    if get_game_pause_state(game).get('active'):
        return jsonify(error='Pauze actief'), 400
    if game.countdown_until and datetime.utcnow() < game.countdown_until:
        return jsonify(error='Power kan pas na de countdown gebruikt worden'), 400
    if not game.is_headstart_over:
        return jsonify(error='Power kan pas na de voorsprong gebruikt worden'), 400
    cls = get_player_class(game, current_user.id)
    if not cls: return jsonify(error='Geen class actief'), 400
    if me.last_lat is None or me.last_lon is None:
        return jsonify(error='GPS nog niet klaar'), 400
    remaining = class_cooldown_remaining(game, current_user.id)
    if remaining > 0:
        return jsonify(error=f'Cooldown actief: nog {remaining}s', cooldown_remaining=remaining), 400

    effects = get_game_effects(game)
    cid = cls.get('id')
    msg = 'Power gebruikt'
    cooldown_sec = class_cooldown_for(cls)
    payload = {'class': cls}
    public_msg = None

    if cid in ('signal_scout', 'spoorzoeker'):
        opp, dist = _nearest_opponent(game, me)
        if not opp:
            return jsonify(error='Geen tegenstander met GPS gevonden'), 400
        direction = _bearing_text(me.last_lat, me.last_lon, opp.last_lat, opp.last_lon)
        msg = f'Echo: dichtste tegenstander is {round(dist)}m richting {direction}'
        payload.update({'type': 'echo', 'distance': round(dist), 'direction': direction})

    elif cid == 'codekraker':
        opp, dist = _nearest_opponent(game, me)
        recent = (ChatMessage.query.filter_by(game_id=game.id)
                  .order_by(ChatMessage.created_at.desc()).limit(3).all())
        last_chat = recent[0].message[:80] if recent else 'geen chat gevonden'
        if opp:
            msg = f'Hack: {opp.codename or opp.user.username} laatst gezien op {round(dist)}m. Laatste chat: {last_chat}'
        else:
            msg = f'Hack: Laatste chat: {last_chat}'
        payload.update({'type': 'hack', 'intel': msg})

    elif cid in ('bomexpert', 'laserwachter', 'saboteur'):
        kind = {'bomexpert': 'landmine', 'laserwachter': 'laser', 'saboteur': 'tripwire'}[cid]
        if cid == 'bomexpert':
            for h in list(effects.get('hazards', [])):
                if h.get('kind') == 'landmine' and h.get('owner_role') != me.role:
                    try:
                        dist = haversine(me.last_lat, me.last_lon, float(h['lat']), float(h['lng']))
                    except Exception:
                        continue
                    if dist <= 45:
                        effects['hazards'].remove(h)
                        me.points += 4
                        db.session.commit()
                        save_game_effects(game, effects)
                        msg = 'Landmijn ontmanteld: +4 punten'
                        set_class_cooldown(game, current_user.id, cooldown_sec)
                        hub.broadcast(code, 'class_power', {
                            'user_id': current_user.id,
                            'codename': me.codename or current_user.username,
                            'class_name': cls.get('name'),
                            'message': msg,
                        })
                        return jsonify(success=True, message=msg, cooldown=cooldown_sec, type='disarm')
        hlat, hlng = me.last_lat, me.last_lon
        if cid == 'saboteur':
            boxes = get_game_lootboxes(game)
            nearby = []
            for b in boxes:
                try:
                    dbox = haversine(me.last_lat, me.last_lon, float(b['lat']), float(b['lng']))
                    if dbox <= 10:
                        nearby.append((dbox, b))
                except Exception:
                    pass
            if not nearby:
                return jsonify(error='Je moet binnen 10 meter van een dropbox staan om Tripwire te plaatsen'), 400
            _, b = min(nearby, key=lambda x: x[0])
            hlat, hlng = float(b['lat']), float(b['lng'])
        hazard = {
            'id': ''.join(random.choices(string.ascii_lowercase + string.digits, k=8)),
            'kind': kind,
            'owner_id': current_user.id,
            'owner_role': me.role,
            'codename': me.codename or current_user.username,
            'lat': hlat,
            'lng': hlng,
            'created_at': datetime.utcnow().isoformat(),
            'triggered_by': [],
        }
        effects.setdefault('hazards', []).append(hazard)
        save_game_effects(game, effects)
        labels = {'landmine': 'Landmijn geplaatst', 'laser': 'Laser detectie actief', 'tripwire': 'Tripwire geplaatst'}
        msg = labels[kind]
        payload.update({'type': kind, 'hazard': hazard})

    elif cid == 'glitcher':
        until = _now_ts() + 60
        effects.setdefault('glitches', {})[str(current_user.id)] = until
        save_game_effects(game, effects)
        msg = 'Glitch actief: jouw locatie wordt 60 seconden verstoord voor tegenstanders'
        payload.update({'type': 'glitch', 'expires_in': 60})

    elif cid == 'trackerschutter':
        if me.role != 'hunter':
            return jsonify(error='De tracker-dart is voor hunters'), 400
        targets = [(d, p) for d, p in _catch_candidates(game, me) if d <= TRACKER_RANGE_M]
        if not targets:
            return jsonify(error=f'Geen runner binnen {TRACKER_RANGE_M} m om te raken. Je dart is niet gebruikt.'), 400
        d, runner = targets[0]
        effects.setdefault('trackers', {})[str(runner.user_id)] = {'until': _now_ts() + TRACKER_SEC, 'by': current_user.id}
        (effects.get('decoys') or {}).pop(str(runner.user_id), None)              # a tracked runner has no fake twin
        save_game_effects(game, effects)
        msg = f'Raak! {runner.codename or "De runner"} heeft een tracker: alle hunters zien hem {TRACKER_SEC} seconden live.'
        public_msg = f'Tracker-dart op {runner.codename or "een runner"}: hunters zien hem {TRACKER_SEC} seconden live!'
        hub.broadcast(code, 'runner_tracked', {'runner_id': runner.user_id, 'runner_codename': runner.codename,
                                               'by_id': me.user_id, 'by_codename': me.codename, 'seconds': TRACKER_SEC})
        payload.update({'type': 'tracker', 'runner_id': runner.user_id, 'expires_in': TRACKER_SEC})

    elif cid == 'lokvogel':
        if me.role != 'runner':
            return jsonify(error='Lokaas werkt alleen voor runners'), 400
        lat, lng = _spot_from(game, me.last_lat, me.last_lon, 150, 300)
        effects.setdefault('decoys', {})[str(current_user.id)] = {'lat': lat, 'lng': lng, 'until': _now_ts() + DECOY_SEC,
                                                                  'swap': random.random() < 0.5}
        save_game_effects(game, effects)
        msg = 'Lokaas uitgezet! Hunters zien 2 minuten een nep-versie van jou op de kaart.'
        public_msg = 'Er loopt ergens een lokaas rond. Welke runner is echt?'
        payload.update({'type': 'decoy', 'decoy': {'lat': lat, 'lon': lng}, 'expires_in': DECOY_SEC})

    else:
        return jsonify(error='Deze class heeft nog geen power'), 400

    set_class_cooldown(game, current_user.id, cooldown_sec)
    hub.broadcast(code, 'class_power', {
        'user_id': current_user.id,
        'codename': me.codename or current_user.username,
        'class_name': cls.get('name'),
        'message': public_msg,                                       # msg may hold a secret (where somebody is, a mine)
    })
    return jsonify(success=True, message=msg, cooldown=cooldown_sec, **payload)

def normalize_forbidden(items):
    """Areas players may not enter inside the play field: circles (a mast, a pond) and lines (a railway).
    A line is a corridor `width` metres wide, so a gap in the line (a tunnel) stays walkable."""
    out = []
    for it in (items if isinstance(items, list) else [])[:30]:
        try:
            if it.get('type') == 'circle':
                lat, lng, r = float(it['lat']), float(it['lng']), float(it.get('radius', 40))
                if -90 <= lat <= 90 and -180 <= lng <= 180:
                    out.append({'type': 'circle', 'lat': round(lat, 7), 'lng': round(lng, 7),
                                'radius': round(max(10.0, min(500.0, r)), 1), 'label': str(it.get('label') or '')[:40]})
            elif it.get('type') == 'line':
                pts = [{'lat': round(float(p['lat']), 7), 'lng': round(float(p['lng']), 7)} for p in it.get('points', [])[:60]
                       if -90 <= float(p['lat']) <= 90 and -180 <= float(p['lng']) <= 180]
                if len(pts) >= 2:
                    out.append({'type': 'line', 'points': pts, 'width': round(max(6.0, min(60.0, float(it.get('width', 12)))), 1),
                                'label': str(it.get('label') or '')[:40]})
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return out

def normalize_playfield(raw_json):
    """Validate and normalize playfield data without requiring a database migration."""
    if not raw_json:
        return None
    try:
        data = json.loads(raw_json)
        points = data.get('points') or []
        if len(points) < 3:
            return None
        clean_points = []
        for p in points[:80]:
            lat = float(p.get('lat'))
            lng = float(p.get('lng'))
            if -90 <= lat <= 90 and -180 <= lng <= 180:
                clean_points.append({'lat': round(lat, 7), 'lng': round(lng, 7)})
        if len(clean_points) < 3:
            return None
        color = data.get('color') if data.get('color') in ('radiation','storm','nuclear','heat') else 'storm'
        return {
            'enabled': True,
            'color': color,
            'points': clean_points,
            'forbidden': normalize_forbidden(data.get('forbidden')),
        }
    except Exception as e:
        app.logger.warning(f"Invalid playfield ignored: {e}")
        return None

def save_playfield(game, raw_json):
    """Store playfield settings for a specific game."""
    data = normalize_playfield(raw_json)
    if not data:
        return None
    try:
        SiteSetting.set(_playfield_key(game.id), json.dumps(data))
        return data
    except Exception as e:
        app.logger.warning(f"Invalid playfield ignored for game {game.id}: {e}")
        return None

def save_profile_playfield(user_id, raw_json):
    """Store the latest playfield on the creator profile for reuse."""
    data = normalize_playfield(raw_json)
    if not data:
        return None
    SiteSetting.set(_profile_playfield_key(user_id), json.dumps(data))
    return data

def get_profile_playfields_for_user(user_id):
    try:
        items = json.loads(SiteSetting.get(_profile_playfields_key(user_id), '[]') or '[]')
        return items if isinstance(items, list) else []
    except Exception:
        return []

def save_named_profile_playfield(user_id, raw_json, name):
    data = normalize_playfield(raw_json)
    clean_name = (name or '').strip()[:80]
    if not data or not clean_name:
        return None
    items = get_profile_playfields_for_user(user_id)
    signature = json.dumps(data, sort_keys=True)
    kept = [
        i for i in items
        if i.get('signature') != signature and (i.get('name') or '').strip().lower() != clean_name.lower()
    ]
    item = {
        'id': ''.join(random.choices(string.ascii_lowercase + string.digits, k=8)),
        'name': clean_name,
        'created_at': datetime.utcnow().isoformat(),
        'signature': signature,
        'data': data,
    }
    kept.insert(0, item)
    kept = kept[:25]
    SiteSetting.set(_profile_playfields_key(user_id), json.dumps(kept))
    SiteSetting.set(_profile_playfield_key(user_id), json.dumps(data))
    return item

def get_global_playfields():
    try:
        items = json.loads(SiteSetting.get(_global_playfields_key(), '[]') or '[]')
        return items if isinstance(items, list) else []
    except Exception:
        return []

def save_global_playfield(raw_json, name=None):
    data = normalize_playfield(raw_json)
    if not data:
        return None
    items = get_global_playfields()
    signature = json.dumps(data, sort_keys=True)
    if not any(i.get('signature') == signature for i in items):
        items.insert(0, {
            'id': ''.join(random.choices(string.ascii_lowercase + string.digits, k=8)),
            'name': name or f"Speelveld {len(items) + 1}",
            'created_at': datetime.utcnow().isoformat(),
            'signature': signature,
            'data': data,
        })
        items = items[:25]
        SiteSetting.set(_global_playfields_key(), json.dumps(items))
    return data

def get_latest_global_playfield():
    items = get_global_playfields()
    return items[0]['data'] if items else None

def game_to_template(game):
    extras = get_game_extras(game)
    pf = get_playfield(game)
    return {
        'id': ''.join(random.choices(string.ascii_lowercase + string.digits, k=8)),
        'name': game.name,
        'created_at': datetime.utcnow().isoformat(),
        'difficulty': game.difficulty,
        'duration_minutes': game.duration_minutes,
        'headstart_minutes': game.headstart_minutes,
        'hunter_interval_sec': game.hunter_interval_sec,
        'runner_interval_sec': game.runner_interval_sec,
        'show_distance': game.show_distance,
        'live_tracking': game.live_tracking,
        'target_enabled': game.target_enabled,
        'target_duration_sec': game.target_duration_sec,
        'target_cooldown_sec': game.target_cooldown_sec,
        'offline_button': game.offline_button,
        'offline_uses': game.offline_uses,
        'max_offline_sec': game.max_offline_sec,
        'pause_allowed': game.pause_allowed,
        'max_pause_sec': game.max_pause_sec,
        'team_mode': game.team_mode,
        'points_multiplier': game.points_multiplier,
        'feat_photo_missions': game.feat_photo_missions,
        'extras': extras,
        'playfield': pf,
    }

def save_game_template_for_user(user_id, game):
    items = []
    try:
        items = json.loads(SiteSetting.get(_game_templates_key(user_id), '[]') or '[]')
        if not isinstance(items, list):
            items = []
    except Exception:
        items = []
    tpl = game_to_template(game)
    items.insert(0, tpl)
    items = items[:10]
    SiteSetting.set(_game_templates_key(user_id), json.dumps(items))
    return tpl

def get_game_templates_for_user(user_id):
    try:
        items = json.loads(SiteSetting.get(_game_templates_key(user_id), '[]') or '[]')
        return items if isinstance(items, list) else []
    except Exception:
        return []

def get_playfield(game):
    raw = SiteSetting.get(_playfield_key(game.id), '')
    if not raw:
        return None
    try:
        data = json.loads(raw)
        if data.get('enabled') and len(data.get('points') or []) >= 3:
            return data
    except Exception:
        return None
    return None

def get_profile_playfield(user_id):
    raw = SiteSetting.get(_profile_playfield_key(user_id), '')
    if raw:
        try:
            data = json.loads(raw)
            if data.get('enabled') and len(data.get('points') or []) >= 3:
                return data
        except Exception:
            pass

    # Fallback for maps created before profile storage existed.
    recent_games = (Game.query.filter_by(creator_id=user_id)
                    .order_by(Game.created_at.desc()).limit(10).all())
    for game in recent_games:
        data = get_playfield(game)
        if data:
            SiteSetting.set(_profile_playfield_key(user_id), json.dumps(data))
            return data
    return None

THEME_UI_DEFAULTS = {'accent': '#c4161c', 'bg_color': '#000000', 'font_head': 'Space Grotesk', 'font_body': 'DM Sans',
                     'radius': 12, 'bg_overlay': 82}
HALLOWEEN_UI = {'accent': '#ff6a13', 'bg_color': '#06040a'}
CHRISTMAS_UI = {'accent': '#d9b560', 'bg_color': '#06140e', 'bg_overlay': 44,
                'font_head': 'Playfair Display', 'font_body': 'DM Sans'}
CHRISTMAS_BG = 'vx-christmas-town.webp'
CHRISTMAS_LOGO = 'vx-christmas-logo.webp'
# Each built-in season has its own story art and original soundtrack. The user's
# uploads always take precedence; other defaults are never selected automatically.
SEASONAL_PACKS = frozenset(('klassiek', 'halloween', 'pasen', 'koningsdag', 'oudennieuw', 'zomer', 'sinterklaas', 'neon', 'gaming', 'film'))
SEASONAL_AUDIO = SEASONAL_PACKS
SEASONAL_ART_SLUGS = SEASONAL_PACKS | frozenset(('kerst',))

SEASONAL_ART_TILES = ('hunter','runner','town','loot','easy','medium','hard','custom',
                      'classic','adventure','battlefield','stealth','survival','missions','gadgets','powerups')
_SEASON_TILE_RE = re.compile(r'^vx-season-([a-z]+)-([a-z]+)\.webp$')

@lru_cache(maxsize=32)
def season_zip_members(path):
    try:
        with ZipFile(path) as pack:
            return frozenset(pack.namelist())
    except (OSError, BadZipFile):
        return frozenset()

def season_art_archive(name):
    match = _SEASON_TILE_RE.fullmatch(name)
    if not match or match[1] not in SEASONAL_ART_SLUGS or match[2] not in SEASONAL_ART_TILES:
        return None
    path = os.path.join(app.root_path, 'static', 'seasons', match[1] + '.zip')
    return path if name in season_zip_members(path) else None

def seasonal_asset(slug, name):
    if slug not in SEASONAL_ART_SLUGS:
        return ''
    return _existing_bg(f'vx-season-{slug}-{name}.webp')

def season_audio_path(slug, event):
    if slug not in SEASONAL_AUDIO or event not in SOUND_EVENT_KEYS:
        return None
    folder = os.path.join(app.root_path, 'static', 'sfx', 'seasonal', 'v1', slug)
    if event == 'site_music':
        path = os.path.join(folder, 'site_music.mp3')
        return path if os.path.isfile(path) else None
    path = os.path.join(folder, 'effects.zip')
    return path if event + '.mp3' in season_zip_members(path) else None

def serve_season_member(path, member, mimetype, max_age):
    """Serve the exact image/audio member; never extract files to the filesystem."""
    try:
        with ZipFile(path) as pack:
            item = pack.getinfo(member)
            data = pack.read(item)
        return send_file(io.BytesIO(data), mimetype=mimetype, download_name=member,
                         conditional=True, etag=f'{item.CRC:08x}-{item.file_size}', max_age=max_age)
    except (OSError, BadZipFile, KeyError):
        return ('', 404)

def theme_skin(theme):
    # The built-in seasonal theme must work for databases predating the skin migration.
    if theme and theme.slug == 'kerst':
        return 'christmas'
    return (theme.skin if theme else None) or 'classic'

# Google Fonts and the weights each really has (asking for a missing weight makes Google reject the whole request).
HEAD_FONT_GROUPS = [
    ('Modern', {'Space Grotesk': '500;700', 'Sora': '600;700', 'Outfit': '600;700', 'Plus Jakarta Sans': '600;800',
                'Montserrat': '600;800', 'Rajdhani': '600;700', 'Exo 2': '600;800', 'Oxanium': '600;700',
                'Orbitron': '700;900', 'Syne': '700;800'}),
    ('Klassiek & stoer', {'Bebas Neue': '400', 'Cinzel': '600;800', 'Playfair Display': '600;800', 'Press Start 2P': '400'}),
    ('Horror', {'Creepster': '400', 'Nosifer': '400', 'Eater': '400', 'Butcherman': '400', 'Metal Mania': '400',
                'Special Elite': '400', 'UnifrakturCook': '700', 'Rubik Wet Paint': '400', 'Griffy': '400'}),
]
HEAD_FONTS = {name: w for _, group in HEAD_FONT_GROUPS for name, w in group.items()}
BODY_FONTS = {'DM Sans': '400;500;600', 'Inter': '400;500;600', 'Nunito': '400;600', 'Source Sans 3': '400;600',
              'Roboto': '400;500;700', 'Open Sans': '400;600', 'Lato': '400;700', 'Jost': '400;500;600',
              'Outfit': '400;500;600', 'Quicksand': '400;600', 'Special Elite': '400', 'Cinzel': '400;600'}
FONT_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'fonts')
FONT_MAGIC = {b'wOF2': 'woff2', b'wOFF': 'woff', b'\x00\x01\x00\x00': 'ttf', b'true': 'ttf', b'OTTO': 'otf'}
_HEX_RE = __import__('re').compile(r'^#[0-9a-fA-F]{6}$')
_FONT_FILE_RE = __import__('re').compile(r'^[A-Za-z0-9_.-]{1,120}\.(woff2|woff|ttf|otf)$')

def theme_ui(theme):
    """Look & feel of a theme with fallbacks, so a half-filled theme never breaks the page."""
    d = THEME_UI_DEFAULTS
    if theme is None:
        return {**d, 'bg_image': '', 'font_head_file': '', 'font_body_file': '',
                'logo': SiteSetting.get('site_logo', '') or 'logo_round.png'}
    christmas = theme_skin(theme) == 'christmas'
    d = {**d, **CHRISTMAS_UI} if christmas else d
    bg_image = _existing_bg(theme.bg_image or '')
    # Seasonal backgrounds are built-ins, not replacements of a valid upload.
    season_bg = seasonal_asset(theme.slug, 'town') if theme.slug in SEASONAL_PACKS else seasonal_asset('halloween','town') if theme.slug=='zombiesurvival' else ''
    seasonal_default = bool(season_bg and not bg_image)
    if seasonal_default:
        bg_image = season_bg
    # Recover a missing/old background without replacing an existing custom upload.
    builtin_bg = christmas and (not bg_image or bg_image == 'vx-christmas-bg.webp')
    if builtin_bg:
        bg_image = _existing_bg(CHRISTMAS_BG)
    legacy_palette = christmas and (theme.accent, theme.bg_color) in (
        ('#22c55e', '#030a06'), ('#ff6a13', '#06040a')
    )
    logo = _existing_bg(theme.logo or '')
    if christmas and (not logo or logo in ('logo_round.png', 'logo_default.png', '_logo_round.png')):
        logo = _existing_bg(CHRISTMAS_LOGO)
    if theme.slug in SEASONAL_PACKS - {'klassiek'} and (not logo or logo in ('logo_round.png','_logo_round.png','logo_default.png')):
        logo = seasonal_asset(theme.slug,'hunter')
    logo = logo or SiteSetting.get('site_logo', '') or 'logo_round.png'
    return {
        'accent': d['accent'] if legacy_palette else (theme.accent or d['accent']),
        'bg_color': d['bg_color'] if legacy_palette else (theme.bg_color or d['bg_color']),
        'font_head': d['font_head'] if legacy_palette else (theme.font_head or d['font_head']), 'font_body': theme.font_body or d['font_body'],
        'font_head_file': theme.font_head_file or '', 'font_body_file': theme.font_body_file or '',
        'radius': theme.radius if theme.radius is not None else d['radius'],
        'bg_overlay': d['bg_overlay'] if builtin_bg else 55 if seasonal_default and (theme.bg_overlay is None or theme.bg_overlay == 82) else (theme.bg_overlay or d['bg_overlay']),
        'bg_image': bg_image,
        'logo': logo,
    }

def _existing_bg(name):
    """Background chosen in the admin portal, but only if the file really exists
    (older databases were seeded with a default that was never shipped)."""
    if not name or os.path.basename(name) != name:
        return ''
    if season_art_archive(name):
        return name
    if not os.path.isfile(os.path.join(app.config['BG_FOLDER'], name)) and not (
        name.startswith(('vx-christmas-', 'vx-season-')) and os.path.isfile(os.path.join(app.root_path, 'static', 'img', name))
    ):
        return ''
    return name

def font_assets(ui):
    """(google stylesheet url or '', @font-face css, heading family, body family) for a theme."""
    faces, families = [], []
    out = {}
    for role, name_key, file_key, table in (('head', 'font_head', 'font_head_file', HEAD_FONTS), ('body', 'font_body', 'font_body_file', BODY_FONTS)):
        fn = ui.get(file_key) or ''
        if fn and _FONT_FILE_RE.match(fn):
            ext = fn.rsplit('.', 1)[1]
            fmt = {'ttf': 'truetype', 'otf': 'opentype'}.get(ext, ext)
            fam = 'VX ' + role.title()
            faces.append(f"@font-face{{font-family:'{fam}';src:url('/static/fonts/{fn}') format('{fmt}');font-display:swap}}")
            out[role] = fam
        else:
            name = ui.get(name_key)
            name = name if name in table else THEME_UI_DEFAULTS[name_key]
            families.append(f"family={name.replace(' ', '+')}:wght@{table[name]}")
            out[role] = name
    url = ('https://fonts.googleapis.com/css2?' + '&'.join(dict.fromkeys(families)) + '&display=swap') if families else ''
    return url, ''.join(faces), out['head'], out['body']

def site_context():
    from flask import g
    try:
        theme = getattr(g, 'theme_override', None) or get_default_sound_theme()
        ui = theme_ui(theme)
    except Exception:
        db.session.rollback()
        theme = None
        ui = theme_ui(None)
    font_url, font_faces, font_head, font_body = font_assets(ui)
    return {
        'site_skin':          theme_skin(theme),
        'site_theme_slug':    theme.slug if theme else '',
        'site_theme_name':    theme.name if theme else 'Klassiek',
        'site_theme_id':      theme.id if theme else 0,
        'site_font_url':      font_url,
        'site_font_faces':    font_faces,
        'site_name':          SiteSetting.get('site_name',          'VenTrax'),
        'site_bg':            ui['bg_image'],
        'site_logo':          ui['logo'],
        'site_accent':        ui['accent'],
        'site_bg_color':      ui['bg_color'],
        'site_tagline':       SiteSetting.get('site_tagline',       'Het ultieme real-time jachtspel'),
        'site_font':          font_head,
        'site_font_body':     font_body,
        'site_bg_overlay':    ui['bg_overlay'] / 100,
        'site_border_radius': ui['radius'],
        'diff_easy_img':      SiteSetting.get('diff_easy_img',      ''),
        'diff_medium_img':    SiteSetting.get('diff_medium_img',    ''),
        'diff_hard_img':      SiteSetting.get('diff_hard_img',      ''),
        'diff_custom_img':    SiteSetting.get('diff_custom_img',    ''),
    }

def open_game_for_user(user_id):
    cleanup_open_games_for_user(user_id)
    gp = (GamePlayer.query.filter_by(user_id=user_id, is_caught=False)
          .join(Game).filter(Game.status.in_(['lobby', 'active']))
          .order_by(GamePlayer.joined_at.desc()).first())
    return gp

def game_url_for_player(gp):
    if not gp:
        return url_for('dashboard')
    return url_for('lobby' if gp.game.status == 'lobby' else 'game_dashboard', code=gp.game.code)

def cleanup_open_games_for_user(user_id=None):
    now = datetime.utcnow()
    changed = False
    finished_ttl_sec = 15 * 60
    for g in Game.query.filter_by(status='finished').all():
        if g.ended_at and (now - g.ended_at).total_seconds() > finished_ttl_sec:
            db.session.delete(g)
            changed = True
    games = Game.query.filter(Game.status.in_(['lobby', 'active'])).all()
    for g in games:
        if g.status == 'lobby' and g.created_at and (now - g.created_at).total_seconds() > 2 * 86400:
            g.status = 'finished'
            g.ended_at = now
            changed = True
            continue
        if g.status == 'active':
            if g.is_finished:
                finish_game(g, 'time_up', broadcast=False)
                changed = True
                continue
            hunters = GamePlayer.query.filter_by(game_id=g.id, role='hunter', is_caught=False).count()
            runners = GamePlayer.query.filter_by(game_id=g.id, role='runner', is_caught=False).count()
            if hunters < 1 or runners < 1:
                finish_game(g, 'not_enough_players', broadcast=False)
                changed = True
                continue
            stale_ref = g.started_at or g.created_at
            if stale_ref and (now - stale_ref).total_seconds() > 3 * 86400:
                finish_game(g, 'stale_game', broadcast=False)
                changed = True
    if changed:
        db.session.commit()

@app.context_processor
def inject_site():
    ctx = site_context()
    ctx['current_year'] = datetime.utcnow().year
    # Add pending news count for admins
    if current_user.is_authenticated and current_user.is_admin:
        ctx['pending_news'] = NewsArticle.query.filter_by(status='pending').count()
    else:
        ctx['pending_news'] = 0
    # Active game for current user (for "back to game" banner)
    active_game = None
    if current_user.is_authenticated:
        gp = open_game_for_user(current_user.id)
        active_game = gp.game if gp else None
    ctx['active_game'] = active_game
    ctx['t'] = site_text
    ctx['img'] = site_image
    try:
        ctx['nav_pages'] = CmsPage.query.filter_by(published=True, show_in_nav=True).order_by(CmsPage.sort_order, CmsPage.title).all()
    except Exception:
        db.session.rollback()
        ctx['nav_pages'] = []
    return ctx

def serialize_post(p, uid):
    liked = PostLike.query.filter_by(post_id=p.id, user_id=uid).first() is not None
    # Only show location if game is finished or share_location=True
    show_loc = p.share_location or (p.game and p.game.status == 'finished')
    show_author = current_user.is_admin
    return {
        'id': p.id,
        'username': p.author.username if show_author else ('Eigen foto' if p.user_id == uid else 'Speler'),
        'avatar': p.author.avatar_letter if show_author else 'F',
        'author_username': p.author.username if current_user.is_admin else None,
        'author_email': p.author.email if current_user.is_admin else None,
        'caption': p.caption, 'image': p.image_filename, 'audio': p.audio_filename,
        'lat': p.lat if show_loc else None,
        'lon': p.lon if show_loc else None,
        'likes': p.likes, 'liked': liked,
        'created_at': p.created_at.strftime('%H:%M'),
        'can_delete': p.user_id == uid or current_user.is_admin,
        'can_edit':   p.user_id == uid or current_user.is_admin,
        'approved': p.approved,
        'points': p.points_awarded,
        'mission_id': p.mission_id,
        'mission_desc': (PHOTO_MISSION_BY_ID.get(p.mission_id) or {}).get('desc'),
        'own': p.user_id == uid,
        'can_approve': bool(p.mission_id and p.image_filename and p.approved is None and
                            (current_user.is_admin or (p.game and p.game.creator_id == uid))),
    }

DIFFICULTY_PRESETS = {
    # Hunter POV: easy helps hunters, hard helps runners and rewards more points.
    'easy':   dict(multiplier=1.0,  hunter_interval=300, runner_interval=180,
                   show_distance=False, live_tracking=False, offline_button=False,
                   offline_uses=1, max_offline=60, pause_allowed=False, max_pause=300),
    'medium': dict(multiplier=1.25, hunter_interval=600,  runner_interval=600,
                   show_distance=False, live_tracking=False, offline_button=True,
                   offline_uses=1, max_offline=300, pause_allowed=False, max_pause=300),
    'hard':   dict(multiplier=1.5,  hunter_interval=900,  runner_interval=900,
                   show_distance=False, live_tracking=False, offline_button=True,
                   offline_uses=2, max_offline=300, pause_allowed=False,
                   target_enabled=False, max_pause=300),
    'custom': dict(multiplier=1.25, hunter_interval=600, runner_interval=600,
                   show_distance=False, live_tracking=False, offline_button=True,
                   offline_uses=1, max_offline=300, pause_allowed=False,
                   target_enabled=True, max_pause=300),
}

def compute_multipliers(diff, target_enabled=True, offline_button=True, live_tracking=False, show_distance=False,
                        pause_allowed=False, runner_interval_off=False, hunter_interval_sec=600):
    """Fair points for both sides -> (hunter_multiplier, runner_multiplier).
    Whatever makes the game EASIER for hunters lowers the hunters' multiplier and raises the runners' (the
    runners have it harder); whatever makes it easier for runners does the opposite."""
    presets = {'easy': (1.0, 1.5), 'medium': (1.25, 1.25), 'hard': (1.5, 1.0)}
    if diff in presets:
        return presets[diff]
    h = r = 1.25
    def easier_for_hunters(step):
        nonlocal h, r
        h -= step; r += step
    def harder_for_hunters(step):
        nonlocal h, r
        h += step; r -= step
    if target_enabled:        easier_for_hunters(0.05)
    if runner_interval_off:   easier_for_hunters(0.05)       # runners cannot see how far the hunters are
    if offline_button:        harder_for_hunters(0.05)
    if live_tracking:         harder_for_hunters(0.05)
    if show_distance:         harder_for_hunters(0.05)
    if pause_allowed:         harder_for_hunters(0.05)
    if hunter_interval_sec <= 300:    easier_for_hunters(0.05)  # hunters see the runners often
    if hunter_interval_sec >= 900:    harder_for_hunters(0.05)
    if hunter_interval_sec >= 1200:   harder_for_hunters(0.05)
    clamp = lambda v: round(max(0.7, min(2.0, v)), 2)
    return clamp(h), clamp(r)

# Photo mission categories
PHOTO_MISSIONS = [
    {'id': 1, 'role': 'both',    'desc': 'Foto van een vrachtwagen',     'pts': 5},
    {'id': 2, 'role': 'both',    'desc': 'Foto van een gele auto',        'pts': 5},
    {'id': 3, 'role': 'both',    'desc': 'Foto van een Mini Cooper',      'pts': 5},
    {'id': 4, 'role': 'both',    'desc': 'Foto van een kat',              'pts': 5},
    {'id': 5, 'role': 'both',    'desc': 'Foto van een hond',             'pts': 5},
    {'id': 6, 'role': 'both',    'desc': 'Foto van een speeltuin',        'pts': 7},
    {'id': 7, 'role': 'both',    'desc': 'Foto van een fietspad',         'pts': 3},
    {'id': 8, 'role': 'both',    'desc': 'Selfie bij een groen busje',    'pts': 8},
    {'id': 9, 'role': 'hunter',  'desc': 'Foto van een Runner',           'pts': 10},
    {'id':10, 'role': 'runner',  'desc': 'Foto van een Hunter',           'pts': 10},
    {'id':11, 'role': 'both',    'desc': 'Foto van een rode auto',        'pts': 5},
    {'id':12, 'role': 'both',    'desc': 'Foto bij een kerk of toren',    'pts': 6},
    {'id':13, 'role': 'both',    'desc': 'Foto van een motor',            'pts': 5},
    {'id':14, 'role': 'both',    'desc': 'Foto van een brievenbus',       'pts': 4},
    {'id':15, 'role': 'both',    'desc': 'Foto bij water (sloot/vijver)',  'pts': 6},
]

# Stable, disjoint IDs: old photo posts keep their original meaning.
# The tasks can be completed using decorations, drawings and public objects;
# nobody needs to enter private property or photograph an unknown person.
PHOTO_THEME_TASKS = {
    'kerst': (100, [
        ('Maak een foto van een kerstboom', 5), ('Zoek een versierde kerstster', 4),
        ('Maak een foto van een rendier (versiering of afbeelding)', 7),
        ('Zoek een sneeuwpop (echt of als versiering)', 7),
        ('Vind kerstlichtjes', 4), ('Zoek een ingepakt kerstcadeau', 5)]),
    'sinterklaas': (200, [
        ('Zoek een Piet als versiering, figuurtje of afbeelding', 7),
        ('Maak een foto van een mijter (of afbeelding)', 6),
        ('Vind pepernoten of kruidnoten', 4), ('Zoek een ingepakt pakje', 5),
        ('Vind een afbeelding van de stoomboot', 7), ('Zoek een schoen met een wortel', 6)]),
    'koningsdag': (300, [
        ('Maak een foto van een Nederlandse vlag', 5), ('Vind iets oranje', 4),
        ('Zoek een kroon (versiering of afbeelding)', 6), ('Vind rood-wit-blauwe versiering', 5),
        ('Zoek oranje slingers', 5), ('Vind een feestelijk lintje', 4)]),
    'pasen': (400, [
        ('Zoek een paashaas als versiering', 6), ('Vind een gekleurd paasei', 5),
        ('Zoek een gele bloem', 4), ('Maak een foto van een kuiken als afbeelding', 6),
        ('Vind een paasmandje', 6), ('Zoek een lentebloesem', 4)]),
    'halloween': (500, [
        ('Zoek een versierde pompoen', 5), ('Vind een spookversiering', 6),
        ('Zoek een nep-spinnenweb', 5), ('Vind een vleermuis als afbeelding', 7),
        ('Zoek een griezelige lantaarn', 6), ('Vind iets paars en oranje bij elkaar', 4)]),
    'oudennieuw': (600, [
        ('Vind een feestelijke klok of klokversiering', 5),
        ('Zoek een gouden ster', 4), ('Vind glinsterende slingers', 4),
        ('Maak een foto van een papieren feesthoed', 6), ('Zoek een afbeelding van vuurwerk', 6),
        ('Vind een nieuwjaarswens op een kaart', 6)]),
    'zomer': (700, [
        ('Vind een zonnebril', 4), ('Zoek een parasol', 5), ('Maak een foto van een bloem', 4),
        ('Zoek een afbeelding van een ijsje', 5), ('Vind iets met een strandpatroon', 6),
        ('Zoek een zomerse ansichtkaart', 6)]),
    'neon': (800, [
        ('Zoek een felgekleurde lichtreclame', 5), ('Vind iets neonroze', 4),
        ('Zoek een bliksemsymbool', 6), ('Vind een futuristisch patroon', 6),
        ('Zoek iets dat groen oplicht', 6), ('Vind een stervorm', 4)]),
    'gaming': (900, [
        ('Zoek een gamesymbool of controller als afbeelding', 6),
        ('Vind een ster of power-up als vorm', 5), ('Zoek een pixelachtig patroon', 5),
        ('Vind een munt of munt-afbeelding', 4), ('Zoek een dobbelsteen', 4),
        ('Vind iets met een racevlagpatroon', 7)]),
    'film': (1000, [
        ('Zoek een filmposter of afbeelding', 5), ('Vind een stervorm', 4),
        ('Zoek een afbeelding van een camera', 5), ('Vind een filmklapper als afbeelding', 7),
        ('Zoek een popcornverpakking of afbeelding', 6), ('Vind iets met rood tapijt als afbeelding', 6)]),
}
PHOTO_THEME_MISSIONS = {
    slug: [{'id': base+i, 'role': 'both', 'desc': desc, 'pts': pts}
           for i, (desc, pts) in enumerate(tasks)]
    for slug, (base, tasks) in PHOTO_THEME_TASKS.items()
}
PHOTO_MISSION_BY_ID = {m['id']: m for m in PHOTO_MISSIONS}
for _tasks in PHOTO_THEME_MISSIONS.values():
    PHOTO_MISSION_BY_ID.update({m['id']: m for m in _tasks})


def photo_missions_for_game(game, role=None):
    if not game.feat_photo_missions:
        return []
    theme = get_game_sound_theme(game)
    slug = 'kerst' if theme_skin(theme) == 'christmas' else (theme.slug if theme else 'klassiek')
    tasks = PHOTO_THEME_MISSIONS.get(slug, PHOTO_MISSIONS)
    return [m for m in tasks if role is None or m['role'] in ('both', role)]


def _photo_award_key(game_id, user_id, mission_id):
    return f'photo_award:{game_id}:{user_id}:{mission_id}'


def photo_task_status(game, user_id, mission_id):
    if SiteSetting.get(_photo_award_key(game.id, user_id, mission_id)) is not None:
        return 'done'
    posts = Post.query.filter_by(game_id=game.id, user_id=user_id, mission_id=mission_id)
    if posts.filter(Post.approved.is_(True)).first():
        return 'done'
    if posts.filter(Post.approved.is_(None)).first():
        return 'pending'
    return 'open'


# â”€â”€ Mail helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# -- Registration abuse protection --------------------------------------------
# All of this only ever affects NEW registration attempts. It never touches,
# blocks, re-verifies or cleans up existing accounts. See docs/CLOUDFLARE_SECURITY.md
# for the Cloudflare-side controls this complements (WAF rules, edge rate limiting).

def verify_turnstile(token, remote_ip):
    """Server-side Cloudflare Turnstile check. Always returns True/False; never trust
    a client-side-only check. With no TURNSTILE_SECRET_KEY configured (local dev, or
    before Cloudflare is set up), the check is skipped - loudly logged - rather than
    locking registration out entirely."""
    secret = app.config.get('TURNSTILE_SECRET_KEY')
    if not secret:
        app.logger.warning('TURNSTILE_SECRET_KEY not set - registration Turnstile check is DISABLED (dev mode).')
        return True
    if not token:
        return False
    try:
        resp = http_requests.post(
            'https://challenges.cloudflare.com/turnstile/v0/siteverify',
            data={'secret': secret, 'response': token, 'remoteip': remote_ip},
            timeout=6,
        )
        data = resp.json()
        return bool(data.get('success'))
    except Exception as e:
        app.logger.warning(f'Turnstile verify request failed: {e}')
        return False  # fail closed: a configured check that can't be reached does not pass

# Small, conservative list of well-known disposable/throwaway mail providers.
# Deliberately does NOT include any real Dutch or mainstream provider.
DISPOSABLE_EMAIL_DOMAINS = {
    'mailinator.com', 'guerrillamail.com', 'guerrillamail.info', 'sharklasers.com',
    '10minutemail.com', '10minutemail.net', 'tempmail.com', 'temp-mail.org',
    'yopmail.com', 'yopmail.fr', 'trashmail.com', 'throwawaymail.com',
    'getnada.com', 'dispostable.com', 'fakeinbox.com', 'maildrop.cc',
    'mintemail.com', 'mohmal.com', 'moakt.com', 'emailondeck.com',
}

def normalize_email(email):
    """Conservative normalization: trim + lowercase only. No provider-specific
    tricks (e.g. Gmail dot-stripping) - those cause false 'duplicate' hits."""
    return (email or '').strip().lower() or None

def is_disposable_email(email):
    email = normalize_email(email)
    if not email or '@' not in email:
        return False
    domain = email.rsplit('@', 1)[1]
    return domain in DISPOSABLE_EMAIL_DOMAINS

# In-memory, per-process sliding-window counters for registration attempts.
# Resets on restart - that's fine, Cloudflare Rate Limiting Rules (see the docs)
# provide the durable, edge-level backstop; this is just the app-side layer.
_register_attempts  = {}  # ip -> [timestamps of all POST attempts]
_register_successes = {}  # ip -> [timestamps of accounts actually created]
REGISTER_MAX_SUCCESS_PER_WINDOW = 3
REGISTER_MAX_ATTEMPTS_PER_WINDOW = 12  # guards against a flood of failed attempts too
REGISTER_WINDOW_SEC = 10 * 60

def _prune(bucket, now):
    return [t for t in bucket if now - t < REGISTER_WINDOW_SEC]

def check_register_rate_limit(ip):
    """Returns None if the attempt may proceed, or a Dutch error string if it's
    rate-limited. Does not record the attempt - call record_register_attempt()
    once the request has actually been handled."""
    now = time.time()
    attempts = _prune(_register_attempts.get(ip, []), now)
    successes = _prune(_register_successes.get(ip, []), now)
    if len(successes) >= REGISTER_MAX_SUCCESS_PER_WINDOW:
        return 'Te veel nieuwe accounts vanaf dit adres. Probeer het over een paar minuten opnieuw.'
    if len(attempts) >= REGISTER_MAX_ATTEMPTS_PER_WINDOW:
        return 'Te veel registratiepogingen vanaf dit adres. Probeer het over een paar minuten opnieuw.'
    return None

def record_register_attempt(ip, success):
    now = time.time()
    _register_attempts[ip] = _prune(_register_attempts.get(ip, []), now) + [now]
    if success:
        _register_successes[ip] = _prune(_register_successes.get(ip, []), now) + [now]

def log_register_blocked(reason, extra=None):
    """Compact abuse log entry: timestamp/IP are recorded by log_activity itself.
    Never logs passwords, Turnstile secrets, or the raw request body."""
    ua = (request.headers.get('User-Agent') or '')[:200]
    detail = f'reason={reason} ua={ua}'
    if extra:
        detail += f' {extra}'
    log_activity('register_blocked', detail, flag=True)
    db.session.commit()

def send_verify_email(user):
    if not app.config['MAIL_USERNAME']:
        return  # mail not configured
    token = user.get_verify_token()
    link  = f"{app.config['BASE_URL']}/verify/{token}"
    try:
        msg = Message('Bevestig je VenTrax account', recipients=[user.email])
        msg.html = f"""
        <div style="font-family:sans-serif;max-width:500px;margin:0 auto;padding:30px;background:#111;color:#f0f0f8;border-radius:12px">
          <h1 style="color:#e11d48">VenTrax</h1>
          <p>Hoi {user.username}! Bevestig je e-mailadres door op de link te klikken:</p>
          <a href="{link}" style="display:inline-block;background:#e11d48;color:#fff;padding:12px 24px;border-radius:8px;text-decoration:none;margin:16px 0">E-mail bevestigen</a>
          <p style="color:#888;font-size:12px">Link verloopt na 24 uur.</p>
        </div>"""
        mail.send(msg)
    except Exception as e:
        app.logger.warning(f"Mail send failed: {e}")

def send_reset_email(user):
    if not app.config['MAIL_USERNAME']:
        return False
    token = user.get_reset_token()
    link  = f"{app.config['BASE_URL']}/reset/{token}"
    try:
        msg = Message('VenTrax wachtwoord resetten', recipients=[user.email])
        msg.html = f"""
        <div style="font-family:sans-serif;max-width:500px;margin:0 auto;padding:30px;background:#111;color:#f0f0f8;border-radius:12px">
          <h1 style="color:#e11d48">VenTrax</h1>
          <p>Hoi {user.username}! Klik op de link om je wachtwoord te resetten:</p>
          <a href="{link}" style="display:inline-block;background:#e11d48;color:#fff;padding:12px 24px;border-radius:8px;text-decoration:none;margin:16px 0">Wachtwoord resetten</a>
          <p style="color:#888;font-size:12px">Link verloopt na 1 uur. Als je dit niet hebt aangevraagd, negeer deze mail.</p>
        </div>"""
        mail.send(msg)
        return True
    except Exception as e:
        app.logger.warning(f"Mail send failed: {e}")
        return False

def send_game_summary_email(game):
    """Send a readable game summary to all players with an e-mail address."""
    if not app.config['MAIL_USERNAME']:
        return False
    players = game.players.all()
    recipients = sorted({p.user.email for p in players if p.user and p.user.email})
    if not recipients:
        return False
    posts = Post.query.filter_by(game_id=game.id).order_by(Post.created_at.asc()).all()
    chats = ChatMessage.query.filter_by(game_id=game.id).order_by(ChatMessage.created_at.asc()).all()
    standings = sorted(players, key=lambda p: p.points or 0, reverse=True)
    end_result = get_game_end_result(game)
    winner_role = end_result.get('winner_role')
    winner = next((p for p in standings if p.role == winner_role), None) if winner_role else (standings[0] if standings else None)
    logo = theme_ui(get_default_sound_theme())['logo']
    if logo:
        logo_html = f'<img src="{app.config["BASE_URL"]}/backgrounds/{logo}" alt="VenTrax" style="max-height:72px;max-width:220px;object-fit:contain">'
    else:
        logo_html = '<div style="font-size:28px;font-weight:900;color:#e11d48">VenTrax</div>'
    if game.started_at and game.ended_at:
        duration_txt = f'{int((game.ended_at - game.started_at).total_seconds() // 60)} minuten'
    else:
        duration_txt = f'{game.duration_minutes} minuten'
    targets_by_hunter = {}
    targeted_by_runner = {}
    for t in Target.query.filter_by(game_id=game.id).all():
        targets_by_hunter[t.hunter_id] = targets_by_hunter.get(t.hunter_id, 0) + 1
        targeted_by_runner[t.runner_id] = targeted_by_runner.get(t.runner_id, 0) + 1
    def esc(v):
        return html.escape(str(v or ''), quote=True)
    def role_label(role):
        return 'Hunter' if role == 'hunter' else 'Runner'
    def result_label(p):
        if end_result.get('no_points'):
            return 'Geen punten'
        if winner_role:
            return 'Gewonnen' if p.role == winner_role else 'Verloren'
        return 'Afgelopen'
    def chat_channel(team):
        if team == 'all':
            return 'Global'
        if team == 'proxy':
            return 'Proxy'
        return 'Team'
    def chat_display_name(m):
        gp = GamePlayer.query.filter_by(game_id=game.id, user_id=m.user_id).first()
        if m.team in ('all', 'proxy'):
            return (gp.codename if gp and gp.codename else m.author.username)
        return m.author.username
    def caught_label(p):
        if not p.is_caught:
            return 'Nee'
        by = p.caught_user.username if p.caught_user else '?'
        when = p.caught_at.strftime('%H:%M') if p.caught_at else '?'
        return f'Ja (door {esc(by)} om {when})'
    story_bits = [f'De missie "{game.name}" is afgerond.', f'{len(players)} spelers deden mee.']
    if winner:
        story_bits.append(f'{winner.codename or winner.user.username} eindigde bovenaan met {(winner.points or 0):.2f} punten.')
    if posts:
        story_bits.append(f'Er werden {len(posts)} foto- en tekstmomenten vastgelegd.')
    if chats:
        story_bits.append(f'De teams stuurden samen {len(chats)} chatberichten.')
    story = ' '.join(story_bits)
    rows = ''.join(
        f'<tr><td style="padding:8px;border-bottom:1px solid #e2e8f0">{p.user.username}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{p.role}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{p.codename or ""}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0"><strong>{p.points or 0:.2f}</strong></td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{p.distance or 0:.0f}m</td></tr>'
        for p in standings
    )
    status_rows = ''.join(
        f'<tr>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{esc(p.user.username)}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{role_label(p.role)}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{esc(p.codename)}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{result_label(p)}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{p.distance or 0:.0f}m</td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{max(0, int(game.offline_uses or 0) - int(p.offline_uses_left or 0))}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{targets_by_hunter.get(p.user_id, 0)}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{targeted_by_runner.get(p.user_id, 0)}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #e2e8f0">{caught_label(p)}</td>'
        f'</tr>'
        for p in standings
    )
    most_distance = max(players, key=lambda p: p.distance or 0) if players else None
    team_distance = {}
    for p in players:
        team_distance[p.role] = team_distance.get(p.role, 0) + (p.distance or 0)
    photo_rows = ''
    inline_photos = []
    for idx, p in enumerate(posts, start=1):
        img_html = ''
        if p.image_filename:
            cid = f'photo{idx}'
            path = os.path.join(app.config['UPLOAD_FOLDER'], p.image_filename)
            if os.path.exists(path):
                inline_photos.append((cid, p.image_filename, path))
                public_url = f'{app.config["BASE_URL"]}/uploads/{p.image_filename}'
                img_html = f'<div style="margin-top:8px"><img src="{public_url}" alt="{esc(p.caption or p.image_filename)}" style="max-width:260px;max-height:180px;border-radius:10px;object-fit:cover;border:1px solid #e2e8f0"><div style="font-size:12px;color:#64748b;margin-top:4px"><a href="{public_url}" style="color:#2563eb">Foto openen</a></div></div>'
            else:
                img_html = f'<div style="margin-top:6px;color:#64748b">Foto niet gevonden op server: {esc(p.image_filename)}</div>'
        photo_rows += (
            f'<div style="padding:12px;border:1px solid #e2e8f0;border-radius:12px;margin:10px 0">'
            f'<strong>{p.created_at.strftime("%H:%M")}</strong> - {esc(p.author.username)}<br>'
            f'<span>{esc(p.caption or "(geen tekst)")}</span>{img_html}</div>'
        )
    if not photo_rows:
        photo_rows = '<p>Geen fotos geplaatst.</p>'
    chat_rows = ''.join(
        f'<li><strong>{m.created_at.strftime("%H:%M")}</strong> ({chat_channel(m.team)}) {esc(chat_display_name(m))}: {esc(m.message)}</li>'
        for m in chats
    ) or '<li>Geen chatberichten.</li>'

    # Audio fragments - can't reliably play inline in e-mail, so link to the
    # (still-public, no-login) /audio/<file> URL instead of embedding them.
    audio_posts = [p for p in posts if p.audio_filename]
    audio_rows = ''.join(
        f'<li><strong>{p.created_at.strftime("%H:%M")}</strong> - {esc(p.author.username)}: '
        f'<a href="{app.config["BASE_URL"]}/audio/{p.audio_filename}" style="color:#2563eb">geluidsfragment beluisteren</a>'
        f'{" - " + esc(p.caption) if p.caption else ""}</li>'
        for p in audio_posts
    ) or '<li>Geen geluidsfragmenten opgenomen.</li>'

    # Routes on a street map: everybody together, then one map per player (from their GPS breadcrumbs)
    route_rows = ''
    inline_routes = []
    tile_budget = {'left': ROUTE_TILE_BUDGET_SEC}
    pf = get_playfield(game)
    tracks = []
    for p in standings:
        pings = (LocationPing.query.filter_by(game_id=game.id, user_id=p.user_id)
                 .order_by(LocationPing.recorded_at.asc()).all())
        if len(pings) >= 2:
            tracks.append((p, [(pp.lat, pp.lon) for pp in pings]))
    if len(tracks) > 1:
        png_bytes = render_route_sketch(None, size=(640, 480), playfield=pf, budget=tile_budget,
                                        routes=[{'points': pts, 'color': ROUTE_COLORS.get(p.role)} for p, pts in tracks])
        if png_bytes:
            inline_routes.append(('routeall', png_bytes))
            route_rows += ('<div style="margin:8px 0 14px"><img src="cid:routeall" alt="alle routes" style="width:100%;max-width:640px;border-radius:12px;border:1px solid #e2e8f0">'
                           '<div style="font-size:12px;color:#64748b;margin-top:4px">Alle routes: <span style="color:#2563eb">blauw = hunters</span>, '
                           '<span style="color:#10b981">groen = runners</span>. Groene stip = start, rode stip = einde.</div></div>')
    for idx, (p, pts) in enumerate(tracks, start=1):
        png_bytes = render_route_sketch(pts, size=(480, 480), playfield=pf, budget=tile_budget,
                                        routes=[{'points': pts, 'color': ROUTE_COLORS.get(p.role)}])
        if not png_bytes:
            continue
        cid = f'route{idx}'
        inline_routes.append((cid, png_bytes))
        route_rows += (
            f'<div style="display:inline-block;text-align:center;margin:8px;width:240px;vertical-align:top">'
            f'<img src="cid:{cid}" alt="route" style="width:240px;height:240px;border-radius:10px;border:1px solid #e2e8f0">'
            f'<div style="font-size:12px;color:#64748b;margin-top:4px">{esc(p.codename or p.user.username)} ({p.distance or 0:.0f}m)</div>'
            f'</div>'
        )
    if not route_rows:
        route_rows = '<p>Geen route-data beschikbaar.</p>'

    try:
        msg = Message(f'VenTrax missieverslag - {game.name}', recipients=recipients)
        msg.html = f'''
        <div style="font-family:Arial,sans-serif;background:#eef2f7;padding:24px;color:#111827">
          <div style="max-width:780px;margin:0 auto;background:#ffffff;border-radius:18px;overflow:hidden;border:1px solid #dbe3ef">
            <div style="padding:24px;background:#111827;color:#ffffff">
              {logo_html}
              <h1 style="margin:18px 0 6px;color:#ffffff;font-size:28px">Missieverslag</h1>
              <div style="color:#cbd5e1;font-size:14px">{game.name} - code {game.code}</div>
            </div>
            <div style="padding:24px">
              <p style="font-size:16px;line-height:1.6;margin-top:0">{story}</p>
              <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:12px;padding:14px;margin:18px 0">
                <strong>Einde:</strong> {(game.ended_at or datetime.utcnow()).strftime('%d-%m-%Y %H:%M')}<br>
                <strong>Speeltijd:</strong> {duration_txt}<br>
                <strong>Winnaar:</strong> {role_label(winner_role) if winner_role else 'Geen winnaar'}<br>
                <strong>Reden:</strong> {esc(end_result.get('message') or end_result.get('reason') or 'Spel afgelopen')}<br>
                <strong>Meeste afstand:</strong> {esc(most_distance.codename or most_distance.user.username) + f" ({most_distance.distance or 0:.0f}m)" if most_distance else '-'}<br>
                <strong>Totale afstand hunters:</strong> {team_distance.get('hunter', 0):.0f}m &nbsp;&middot;&nbsp; <strong>Totale afstand runners:</strong> {team_distance.get('runner', 0):.0f}m
              </div>
              <h2 style="color:#111827">Spelstatus</h2>
              <table style="width:100%;border-collapse:collapse;font-size:13px;color:#111827">
                <tr style="background:#f1f5f9"><th align="left" style="padding:8px">Speler</th><th align="left" style="padding:8px">Rol</th><th align="left" style="padding:8px">Schuilnaam</th><th align="left" style="padding:8px">Resultaat</th><th align="left" style="padding:8px">Afstand</th><th align="left" style="padding:8px">Offline</th><th align="left" style="padding:8px">Targets gebruikt</th><th align="left" style="padding:8px">Getarget</th><th align="left" style="padding:8px">Gepakt</th></tr>
                {status_rows}
              </table>
              <h2 style="color:#111827">Standen</h2>
              <table style="width:100%;border-collapse:collapse;font-size:14px;color:#111827">
                <tr style="background:#f1f5f9"><th align="left" style="padding:8px">Speler</th><th align="left" style="padding:8px">Rol</th><th align="left" style="padding:8px">Schuilnaam</th><th align="left" style="padding:8px">Punten</th><th align="left" style="padding:8px">Afstand</th></tr>
                {rows}
              </table>
              <h2 style="color:#111827">Routes</h2>
              <div style="text-align:center">{route_rows}</div>
              <h2 style="color:#111827">Fotos en momenten</h2>
              <div style="line-height:1.7;color:#111827">{photo_rows}</div>
              <h2 style="color:#111827">Geluidsfragmenten</h2>
              <ul style="line-height:1.7;color:#111827">{audio_rows}</ul>
              <h2 style="color:#111827">Chat</h2>
              <ul style="line-height:1.7;color:#111827">{chat_rows}</ul>
            </div>
          </div>
        </div>'''
        attach_total = 0
        for cid, filename, path in inline_photos:
            try:
                size = os.path.getsize(path)
                if attach_total + size > 12 * 1024 * 1024:
                    continue
                ctype = mimetypes.guess_type(filename)[0] or 'image/jpeg'
                with open(path, 'rb') as fh:
                    msg.attach(filename, ctype, fh.read(), disposition='inline',
                               headers={'Content-ID': f'<{cid}>'})
                attach_total += size
            except Exception as e:
                app.logger.warning(f"Photo attach failed for {filename}: {e}")
        for cid, png_bytes in inline_routes:
            try:
                if attach_total + len(png_bytes) > 12 * 1024 * 1024:
                    continue
                msg.attach(f'{cid}.png', 'image/png', png_bytes, disposition='inline',
                           headers={'Content-ID': f'<{cid}>'})
                attach_total += len(png_bytes)
            except Exception as e:
                app.logger.warning(f"Route sketch attach failed: {e}")
        mail.send(msg)
        return True
    except Exception as e:
        app.logger.warning(f"Game summary mail failed: {e}")
        return False

# â”€â”€ Auth routes â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/')
def index():
    humans = User.query.filter(User.is_bot.isnot(True), User.is_guest.isnot(True))
    top_hunters = humans.order_by(User.hunter_wins.desc()).limit(5).all()
    top_runners = humans.order_by(User.runner_wins.desc()).limit(5).all()
    top_points  = humans.order_by(User.total_points.desc()).limit(5).all()
    needs_setup = User.query.count() == 0
    recent_news = (NewsArticle.query.filter_by(status='approved')
                   .order_by(NewsArticle.created_at.desc()).limit(3).all())
    games_catalog = GameCatalog.query.order_by(GameCatalog.sort_order).all()
    total_games  = Game.query.filter_by(status='finished').count()
    total_users  = humans.count()
    return render_template('index.html', top_hunters=top_hunters,
                           top_runners=top_runners, top_points=top_points,
                           needs_setup=needs_setup, recent_news=recent_news,
                           games_catalog=games_catalog,
                           total_games=total_games, total_users=total_users)

@app.route('/setup', methods=['GET', 'POST'])
def setup():
    if User.query.count() > 0: return redirect(url_for('index'))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email    = request.form.get('email',    '').strip() or None
        password = request.form.get('password', '')
        confirm  = request.form.get('confirm_password', '')
        if len(username) < 3:    flash('Gebruikersnaam min. 3 tekens.', 'danger')
        elif len(password) < 6:  flash('Wachtwoord min. 6 tekens.', 'danger')
        elif password != confirm: flash('Wachtwoorden komen niet overeen.', 'danger')
        else:
            user = User(username=username, email=email, is_admin=True, is_owner=True,
                        email_verified=True)
            user.set_password(password)
            db.session.add(user); db.session.commit()
            login_user(user, remember=True)
            flash(f'Welkom {username}! Jij bent eigenaar en admin van VenTrax.', 'success')
            return redirect(url_for('dashboard'))
    return render_template('setup.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if User.query.count() == 0: return redirect(url_for('setup'))
    if current_user.is_authenticated: return redirect(url_for('dashboard'))
    if request.method == 'POST':
        u = User.query.filter_by(username=request.form.get('username', '').strip()).first()
        if u and not u.is_bot and not u.is_guest and u.check_password(request.form.get('password', '')):
            ip = get_client_ip()
            # Log the login
            log_activity('login', f'IP:{ip}', user_id=u.id)
            db.session.commit()
            login_user(u, remember=True)
            next_url = request.args.get('next') or url_for('dashboard')
            gp = open_game_for_user(u.id)
            if gp:
                return redirect(game_url_for_player(gp))
            return redirect(next_url)
        flash('Gebruikersnaam of wachtwoord onjuist.', 'danger')
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if User.query.count() == 0: return redirect(url_for('setup'))
    if current_user.is_authenticated: return redirect(url_for('dashboard'))
    if request.method == 'POST':
        ip = get_client_ip()

        # Honeypot: a real visitor never fills this in (hidden off-screen, not
        # display:none). A bot that blindly fills every field trips it.
        if request.form.get('website'):
            log_register_blocked('honeypot')
            flash('Registreren is niet gelukt. Probeer het opnieuw.', 'danger')
            record_register_attempt(ip, success=False)
            return render_template('register.html', turnstile_site_key=app.config['TURNSTILE_SITE_KEY'])

        rl_error = check_register_rate_limit(ip)
        if rl_error:
            log_register_blocked('rate_limited')
            record_register_attempt(ip, success=False)
            flash(rl_error, 'danger')
            return render_template('register.html', turnstile_site_key=app.config['TURNSTILE_SITE_KEY']), 429

        turnstile_token = request.form.get('cf-turnstile-response', '')
        if not verify_turnstile(turnstile_token, ip):
            log_register_blocked('turnstile_failed')
            record_register_attempt(ip, success=False)
            flash('Bot-controle mislukt. Vernieuw de pagina en probeer het opnieuw.', 'danger')
            return render_template('register.html', turnstile_site_key=app.config['TURNSTILE_SITE_KEY'])

        username = request.form.get('username', '').strip()
        email    = normalize_email(request.form.get('email', ''))
        password = request.form.get('password', '')
        confirm  = request.form.get('confirm_password', '')

        if len(username) < 3:
            flash('Gebruikersnaam min. 3 tekens.', 'danger')
        elif User.query.filter_by(username=username).first():
            flash('Gebruikersnaam al in gebruik.', 'danger')
        elif not email:
            flash('E-mailadres is verplicht.', 'danger')
        elif User.query.filter_by(email=email).first():
            log_register_blocked('duplicate', f'email_domain={email.rsplit("@",1)[-1]}')
            flash('E-mail al in gebruik.', 'danger')
        elif is_disposable_email(email):
            log_register_blocked('disposable_email', f'email_domain={email.rsplit("@",1)[-1]}')
            flash('Tijdelijke/wegwerp-e-mailadressen zijn niet toegestaan. Gebruik een normaal e-mailadres.', 'danger')
        elif len(password) < 6:
            flash('Wachtwoord min. 6 tekens.', 'danger')
        elif password != confirm:
            flash('Wachtwoorden komen niet overeen.', 'danger')
        else:
            user = User(username=username, email=email, email_verified=False,
                        requires_email_verification=True)
            user.set_password(password)
            db.session.add(user); db.session.commit()
            record_register_attempt(ip, success=True)
            log_activity('register', f'email_domain={email.rsplit("@",1)[-1]}', user_id=user.id)
            db.session.commit()
            if app.config['MAIL_USERNAME']:
                send_verify_email(user)
                flash('Account aangemaakt! Bevestig je e-mailadres via de link die we je stuurden om spellen te kunnen maken of joinen.', 'info')
            else:
                # Mail not configured on this deployment - don't dead-end the user.
                flash(f'Welkom {username}! (E-mailverificatie is niet actief op deze server.)', 'success')
            login_user(user, remember=True)
            return redirect(url_for('dashboard'))
        record_register_attempt(ip, success=False)
    return render_template('register.html', turnstile_site_key=app.config['TURNSTILE_SITE_KEY'])

@app.route('/logout')
@login_required
def logout():
    logout_user(); return redirect(url_for('index'))

@app.route('/verify/<token>')
def verify_email(token):
    try:
        email = serializer.loads(token, salt='email-verify', max_age=86400)
        user  = User.query.filter_by(email=email).first()
    except Exception:
        flash('Ongeldige of verlopen verificatielink. Vraag desgewenst een nieuwe aan.', 'danger')
        return redirect(url_for('index'))
    if user:
        user.email_verified = True
        user.requires_email_verification = False
        db.session.commit()
        login_user(user, remember=True)
        flash(f'E-mail bevestigd! Welkom {user.username}!', 'success')
    return redirect(url_for('dashboard'))

@app.route('/resend-verification', methods=['POST'])
@login_required
def resend_verification():
    if not current_user.requires_email_verification:
        flash('Je account heeft geen verificatie nodig.', 'info')
        return redirect(url_for('dashboard'))
    if not current_user.email or not app.config['MAIL_USERNAME']:
        flash('Kan geen verificatiemail versturen (geen e-mailadres of mail niet geconfigureerd).', 'danger')
        return redirect(url_for('dashboard'))
    send_verify_email(current_user)
    flash('Verificatiemail opnieuw verstuurd. Check ook je spamfolder.', 'info')
    return redirect(url_for('dashboard'))

@app.route('/forgot', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        user  = User.query.filter_by(email=email).first()
        if user:
            ok = send_reset_email(user)
            if ok:
                flash('Resetlink verstuurd! Controleer je e-mail.', 'success')
            else:
                flash('E-mail kon niet verstuurd worden. Controleer SMTP instellingen.', 'danger')
        else:
            flash('E-mailadres niet gevonden.', 'danger')
    return render_template('forgot_password.html')

@app.route('/reset/<token>', methods=['GET', 'POST'])
def reset_password(token):
    try:
        email = serializer.loads(token, salt='pw-reset', max_age=3600)
        user  = User.query.filter_by(email=email).first()
    except Exception:
        flash('Ongeldige of verlopen resetlink.', 'danger')
        return redirect(url_for('forgot_password'))
    if not user:
        flash('Gebruiker niet gevonden.', 'danger')
        return redirect(url_for('forgot_password'))
    if request.method == 'POST':
        pw = request.form.get('password', '')
        if len(pw) < 6:
            flash('Wachtwoord min. 6 tekens.', 'danger')
        else:
            user.set_password(pw); db.session.commit()
            flash('Wachtwoord gewijzigd! Je kunt nu inloggen.', 'success')
            return redirect(url_for('login'))
    return render_template('reset_password.html')

# â”€â”€ Dashboard / Account â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/dashboard')
@login_required
def dashboard():
    cleanup_open_games_for_user(current_user.id)
    my_games = (GamePlayer.query.filter_by(user_id=current_user.id, is_caught=False)
                .join(Game).filter(Game.status.in_(['lobby', 'active'])).all())
    earned_badges = Badge.query.filter_by(user_id=current_user.id).order_by(Badge.earned_at.desc()).limit(8).all()
    return render_template('dashboard.html', my_games=my_games, earned_badges=earned_badges,
                           badge_defs=BADGE_DEFS)

@app.route('/account')
@login_required
def account():
    recent      = (GamePlayer.query.filter_by(user_id=current_user.id)
                   .order_by(GamePlayer.joined_at.desc()).limit(15).all())
    my_articles = (NewsArticle.query.filter_by(user_id=current_user.id)
                   .order_by(NewsArticle.created_at.desc()).all())
    return render_template('account.html', recent=recent, my_articles=my_articles)

# â”€â”€ Game creation â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def require_verified_for_play():
    """Blocks creating/joining a game for a new (unverified) account. Never
    applies to existing accounts - see User.requires_email_verification."""
    if current_user.requires_email_verification:
        flash('Bevestig eerst je e-mailadres om een spel te maken of te joinen. '
              'Check je inbox (ook spam), of vraag op je account-pagina een nieuwe link aan.', 'warning')
        return redirect(url_for('dashboard'))
    return None

@app.route('/new_game', methods=['GET', 'POST'])
@login_required
def new_game():
    blocked = require_verified_for_play()
    if blocked: return blocked
    existing = open_game_for_user(current_user.id)
    if existing:
        flash(f'Je zit al in een spel. Je wordt doorgestuurd naar {existing.game.name}.', 'warning')
        return redirect(game_url_for_player(existing))
    if request.method == 'POST':
        f    = request.form
        diff = f.get('difficulty', 'custom')
        p    = DIFFICULTY_PRESETS.get(diff, DIFFICULTY_PRESETS['custom'])

        hi_val = f.get('hunter_interval', '600')
        hi_sec = int(f.get('hunter_interval_custom', 600)) if hi_val == 'custom' else int(hi_val)
        hi_sec = max(60, min(7200, hi_sec))
        if diff != 'custom': hi_sec = p.get('hunter_interval', hi_sec)

        ri_val = f.get('runner_interval', '600')
        if diff == 'hard' or ri_val == 'off':
            ri_sec = None
        elif ri_val == 'custom':
            ri_sec = max(60, min(7200, int(f.get('runner_interval_custom', 600))))
        else:
            ri_sec = int(ri_val)
        if diff in ('easy', 'medium'): ri_sec = p.get('runner_interval', ri_sec)

        hunter_multi, runner_multi = compute_multipliers(
            diff, target_enabled=f.get('target_enabled') == 'on', offline_button=f.get('offline_button') == 'on',
            live_tracking=f.get('live_tracking') == 'on', show_distance=f.get('show_distance') == 'on',
            pause_allowed=f.get('pause_allowed') == 'on', runner_interval_off=(ri_val == 'off'),
            hunter_interval_sec=hi_sec)
        multi = runner_multi

        def _bool(key): return p.get(key, f.get(key) == 'on') if diff != 'custom' else f.get(key) == 'on'
        def _int(key, default, lo, hi):
            try:
                return max(lo, min(hi, int(f.get(key, default) or default)))
            except (TypeError, ValueError):
                return max(lo, min(hi, int(default)))
        def _int_select(key, custom_key, default, lo, hi):
            raw = f.get(key, default)
            if raw == 'custom':
                raw = f.get(custom_key, default)
            try:
                val = int(raw or default)
            except (TypeError, ValueError):
                val = int(default)
            return max(lo, min(hi, val))

        # Validate offline timing: max_offline_sec <= 20% of total duration
        duration_minutes = _int_select('duration', 'duration_custom', 120, 5, 300)
        headstart_minutes = _int_select('headstart', 'headstart_custom', 5, 0, 30)
        # Headstart shouldn't eat up more than a third of a (short) game
        headstart_minutes = min(headstart_minutes, max(0, duration_minutes // 3))
        dur_sec = duration_minutes * 60
        max_off = _int('max_offline', p.get('max_offline', 300), 30, 600)
        off_uses = _int('offline_uses', 1, 1, 5)
        if max_off * off_uses > dur_sec * 0.20:
            max_off = max(30, int(dur_sec * 0.20 / max(off_uses, 1)))

        game = Game(
            name              = (f.get('name') or f'{current_user.username} Spel {datetime.utcnow().strftime("%Y-%m-%d %H:%M")}').strip(),
            code              = gen_code(),
            creator_id        = current_user.id,
            difficulty        = diff,
            points_multiplier = multi,
            hunter_multiplier = hunter_multi,
            runner_multiplier = runner_multi,
            duration_minutes  = duration_minutes,
            headstart_minutes = headstart_minutes,
            hunter_interval_sec   = hi_sec,
            target_enabled        = _bool('target_enabled'),
            target_duration_sec   = _int('target_duration', 300, 60, 1800),
            target_cooldown_sec   = _int('target_cooldown', 600, 60, 3600),
            target_uses_per_runner= _int('target_uses_per_runner', 0, 0, 10),
            runner_interval_sec   = ri_sec,
            show_distance         = _bool('show_distance'),
            offline_uses          = off_uses,
            max_offline_sec       = max_off,
            offline_button        = _bool('offline_button'),
            team_mode             = f.get('team_mode') == 'on',
            live_tracking         = _bool('live_tracking'),
            pause_allowed         = _bool('pause_allowed'),
            max_pause_sec         = _int('max_pause', 120, 30, 600),
            feat_hacker           = f.get('feat_hacker') == 'on',
            feat_glitch           = f.get('feat_glitch') == 'on',
            feat_photo_missions   = f.get('feat_photo_missions') == 'on',
            feat_emergency        = True,
            bike_allowed          = f.get('bike_allowed') == 'on',
        )
        db.session.add(game); db.session.flush()
        purge_game_state(game.id)
        creator_gp = GamePlayer(
            game_id=game.id, user_id=current_user.id,
            role=f.get('role', 'hunter'),
            codename=None,
            offline_uses_left=game.offline_uses,
        )
        db.session.add(creator_gp)
        saved_playfield = save_playfield(game, f.get('playfield_json', ''))
        if saved_playfield:
            save_profile_playfield(current_user.id, f.get('playfield_json', ''))
            # every game's zone is kept in "Mijn speelvelden" (named after the game unless you named it)
            save_named_profile_playfield(current_user.id, f.get('playfield_json', ''),
                                         (f.get('playfield_name') or '').strip() or game.name)
        save_game_extras(game, f)
        db.session.flush()
        creator_gp.codename = assign_codename(creator_gp.role, game.id)       # needs the chosen theme
        save_game_template_for_user(current_user.id, game)
        db.session.commit()
        warm_up_ground(game)
        # Generate QR code
        generate_qr(game.code, app.config['BASE_URL'])
        return redirect(url_for('lobby', code=game.code))
    default_game_name = f'{site_context()["site_name"]} {datetime.now().strftime("%d-%m-%Y %H:%M")}'
    themes = SoundTheme.query.order_by(SoundTheme.name).all()
    preview_keys = sorted(IMAGE_KEYS)
    previews = {}
    image_settings = {row.key: row.value for row in SiteSetting.query.filter(SiteSetting.key.like('img_%') | SiteSetting.key.like('diff_%')).all()}
    for th in themes:
        ui = theme_ui(th)
        font_url, font_faces, head, body = font_assets(ui)
        previews[th.id] = {'skin': theme_skin(th), 'slug': th.slug, 'name': th.name,
                           'font_url': font_url, 'font_faces': font_faces, 'font_head': head, 'font_body': body,
                           'logo': ui['logo'], 'radius': ui['radius'],
                           'card': site_image(f'img_soundtheme_{th.id}', th.id, theme=th, settings=image_settings),
                           'photo_tasks': PHOTO_THEME_MISSIONS.get('kerst' if theme_skin(th)=='christmas' else th.slug, PHOTO_MISSIONS),
                           'sound': sound_theme_payload(th),
                           'accent': ui['accent'], 'bg_color': ui['bg_color'],
                           'bg_image': ui['bg_image'], 'bg_overlay': ui['bg_overlay'],
                           'images': {k: site_image(k, th.id, theme=th, settings=image_settings) for k in preview_keys}}
    return render_template('new_game.html', default_game_name=default_game_name, theme_previews=previews,
                           saved_playfield=get_profile_playfield(current_user.id) or get_latest_global_playfield(),
                           saved_playfields=get_global_playfields(),
                           profile_playfields=get_profile_playfields_for_user(current_user.id),
                           game_templates=get_game_templates_for_user(current_user.id),
                           sound_themes=themes,
                           default_sound_theme=get_default_sound_theme(),
                           class_loadouts=CLASS_LOADOUTS,
                           import_zone=load_shared_playfield(request.args.get('zone')))

# â”€â”€ Lobby â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/api/profile/playfield', methods=['POST'])
@login_required
def api_profile_playfield():
    data = request.get_json(silent=True) or {}
    raw = json.dumps({
        'color': data.get('color'),
        'points': data.get('points'),
        'forbidden': data.get('forbidden'),
    })
    saved = save_profile_playfield(current_user.id, raw)
    if not saved:
        return jsonify(error='Speelveld heeft minimaal 3 geldige punten nodig'), 400
    named = None
    if data.get('save_named'):
        named = save_named_profile_playfield(current_user.id, raw, data.get('name'))
        if not named:
            return jsonify(error='Geef je speelveld eerst een naam'), 400
    return jsonify(
        success=True,
        playfield=saved,
        saved_item=named,
        profile_playfields=get_profile_playfields_for_user(current_user.id),
    )

# -- Sharing play fields with friends (by code or link) -------------------------------------------
def _share_key(code):
    return f'pf_share:{code}'

@app.route('/api/profile/playfield/<pid>/share', methods=['POST'])
@login_required
def api_share_playfield(pid):
    items = get_profile_playfields_for_user(current_user.id)
    item = next((i for i in items if i.get('id') == pid), None)
    if not item:
        return jsonify(error='Speelveld niet gevonden'), 404
    code = item.get('share_code')
    if not code or not SiteSetting.get(_share_key(code)):
        code = gen_code()
        item['share_code'] = code
        SiteSetting.set(_profile_playfields_key(current_user.id), json.dumps(items))
    SiteSetting.set(_share_key(code), json.dumps({'name': item.get('name'), 'data': item.get('data'),
                                                  'owner': current_user.username, 'created': datetime.utcnow().isoformat()}))
    return jsonify(success=True, code=code, url=f"{app.config['BASE_URL']}/new_game?zone={code}",
                   profile_playfields=get_profile_playfields_for_user(current_user.id))

def load_shared_playfield(code):
    try:
        data = json.loads(SiteSetting.get(_share_key((code or '').strip().upper()), '') or 'null')
    except Exception:
        return None
    return data if isinstance(data, dict) and data.get('data') else None

@app.route('/api/playfield/share/<code>')
@login_required
def api_get_shared_playfield(code):
    shared = load_shared_playfield(code)
    if not shared:
        return jsonify(error='Deze speelveld-code bestaat niet (meer)'), 404
    return jsonify(success=True, name=shared.get('name'), owner=shared.get('owner'), data=shared['data'])

_guest_attempts = {}
GUEST_MAX_PER_GAME = 80

def guest_allowed(game):
    return bool(game and game.status == 'lobby' and not game.countdown_until
                and get_game_extras(game).get('guest_join'))

def guest_form(game, error=None, status=200):
    if 'guest_csrf' not in session:
        session['guest_csrf'] = secrets.token_urlsafe(24)
    return render_template('guest_join.html', game=game, error=error,
                           csrf=session['guest_csrf'], allowed=guest_allowed(game), **game_sound_ctx(game)), status

@app.route('/join/<code>/guest', methods=['GET', 'POST'])
def join_guest(code):
    code = code.upper()
    game = Game.query.filter_by(code=code).first_or_404()
    if current_user.is_authenticated:
        return redirect(url_for('join', code=code))
    if request.method == 'GET':
        return guest_form(game)
    if not guest_allowed(game):
        return guest_form(game, 'Dit spel accepteert geen nieuwe gasten meer.', 403)
    token = request.form.get('csrf', '')
    if not token or not secrets.compare_digest(token, session.get('guest_csrf', '')):
        return guest_form(game, 'Sessie verlopen. Probeer opnieuw.', 400)
    # Bound memory and attempts; allow a group using the same WiFi to join.
    now = time.time()
    for k in list(_guest_attempts):
        if now - _guest_attempts[k][0] >= 600:
            del _guest_attempts[k]
    ip = get_client_ip()
    window, attempts = _guest_attempts.get(ip, (now, 0))
    if attempts >= 100 or (len(_guest_attempts) >= 5000 and ip not in _guest_attempts):
        return guest_form(game, 'Te veel pogingen. Probeer later opnieuw.', 429)
    _guest_attempts[ip] = (window, attempts + 1)
    name = ' '.join(request.form.get('name', '').split())
    # No markup / control characters in guest names (also used in live game markup).
    if not name:
        name = 'Gast ' + secrets.token_hex(2).upper()
    if not 1 <= len(name) <= 35 or not all(c.isalnum() or c in " -_" for c in name):
        return guest_form(game, 'Gebruik maximaal 35 letters, cijfers, spaties of een streepje.', 400)
    role = request.form.get('role') or 'runner'
    if role not in ('hunter', 'runner'):
        return guest_form(game, 'Kies Hunter of Runner.', 400)
    if game.players.count() >= GUEST_MAX_PER_GAME:
        return guest_form(game, 'Deze lobby is vol.', 409)
    username = name
    # Guest names never overwrite or authenticate existing accounts.
    while User.query.filter_by(username=username).first():
        username = f'{name} - {secrets.token_hex(2)}'
    user = User(username=username, password_hash='!guest-no-password!', is_guest=True,
                guest_game_id=game.id, is_admin=False, is_owner=False, email_verified=False)
    db.session.add(user)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        return guest_form(game, 'Deze naam is net gekozen. Probeer opnieuw.', 409)
    codename = assign_codename(role, game.id)
    db.session.add(GamePlayer(game_id=game.id, user_id=user.id, role=role,
                              codename=codename, offline_uses_left=game.offline_uses))
    db.session.commit()
    session.pop('guest_csrf', None)
    login_user(user, remember=False)
    hub.broadcast(code, 'player_joined', {'user_id': user.id, 'username': username,
                                         'codename': codename, 'role': role})
    return redirect(url_for('lobby', code=code))

@app.before_request
def limit_guest_session():
    # A guest is an internal game identity, not a fully registered VenTrax account.
    ep = request.endpoint or ''
    if ep == 'static' or not current_user.is_authenticated or not current_user.is_guest:
        return
    if ep in ('static', 'bg_file', 'uploaded_file', 'audio_file', 'sound_theme_file',
              'qr_image', 'web_manifest', 'service_worker', 'api_sound_theme_default', 'gps_help', 'logout'):
        return
    g = db.session.get(Game, current_user.guest_game_id)
    gp = GamePlayer.query.filter_by(game_id=g.id, user_id=current_user.id).first() if g else None
    if not gp:
        logout_user()
        return redirect(url_for('join', code=request.args.get('code')) if ep == 'join' else url_for('join'))
    if ep in ('dashboard', 'join', 'index', 'login'):
        if g.status == 'finished':
            logout_user()
            return redirect(url_for('join', code=request.args.get('code')) if ep == 'join' else url_for('join'))
        return redirect(game_url_for_player(gp))
    code = (request.view_args or {}).get('code')
    if code == g.code and (request.path.startswith(('/api/game/', '/game/', '/lobby/', '/ws/'))
                           or ep == 'api_sound_theme_game'):
        return
    return jsonify(error='Gasttoegang is alleen geldig voor je eigen spel.'), 403

@app.route('/join', methods=['GET', 'POST'])
def join():
    if not current_user.is_authenticated:
        code = (request.form.get('code') or request.args.get('code') or '').strip().upper()
        if code:
            game = Game.query.filter_by(code=code).first()
            if game:
                return redirect(url_for('join_guest', code=code))
            flash('Spel niet gevonden.', 'warning')
        return render_template('join.html', prefill=code)
    blocked = require_verified_for_play()
    if blocked: return blocked
    existing = open_game_for_user(current_user.id)
    if existing:
        flash(f'Je zit al in een spel. Je wordt doorgestuurd naar {existing.game.name}.', 'warning')
        return redirect(game_url_for_player(existing))
    # Support ?code= from QR â€” auto-redirect if valid code given
    prefill = request.args.get('code', '').strip().upper()
    if prefill and request.method == 'GET':
        game = Game.query.filter_by(code=prefill).first()
        if game and game.status != 'finished':
            ex = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
            if ex:
                return redirect(url_for('lobby' if game.status == 'lobby' else 'game_dashboard', code=prefill))
            return redirect(url_for('join_team', code=prefill))
    if request.method == 'POST':
        code = request.form.get('code', '').strip().upper()
        game = Game.query.filter_by(code=code).first()
        if not game:                    flash('Spel niet gevonden.', 'danger')
        elif game.status == 'finished': flash('Dit spel is al afgelopen.', 'warning')
        else:
            ex = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
            if ex:
                return redirect(url_for('lobby' if game.status == 'lobby' else 'game_dashboard', code=code))
            return redirect(url_for('join_team', code=code))
    return render_template('join.html', prefill=prefill)

@app.route('/join/<code>/team', methods=['GET', 'POST'])
@login_required
def join_team(code):
    blocked = require_verified_for_play()
    if blocked: return blocked
    code = code.upper()
    existing = open_game_for_user(current_user.id)
    if existing and existing.game.code != code:
        flash(f'Je zit al in een spel. Je wordt doorgestuurd naar {existing.game.name}.', 'warning')
        return redirect(game_url_for_player(existing))
    game = Game.query.filter_by(code=code).first_or_404()
    if game.status == 'finished':
        flash('Spel al afgelopen.', 'warning'); return redirect(url_for('dashboard'))
    ex = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if ex: return redirect(url_for('lobby' if game.status == 'lobby' else 'game_dashboard', code=code))
    if request.method == 'POST':
        existing = open_game_for_user(current_user.id)
        if existing and existing.game.code != code:
            flash(f'Je zit al in een spel. Je wordt doorgestuurd naar {existing.game.name}.', 'warning')
            return redirect(game_url_for_player(existing))
        role = request.form.get('role', 'runner')
        if role not in ('hunter', 'runner'): return jsonify(error='Ongeldige rol'), 400
        codename = assign_codename(role, game.id)
        db.session.add(GamePlayer(
            game_id=game.id, user_id=current_user.id, role=role,
            codename=codename, offline_uses_left=game.offline_uses,
        ))
        db.session.commit()
        hub.broadcast(code, 'player_joined', {
            'user_id': current_user.id,
            'username': current_user.username,
            'codename': codename,
            'role': role,
        })
        return redirect(url_for('lobby', code=code))
    hunters = GamePlayer.query.filter_by(game_id=game.id, role='hunter').count()
    runners = GamePlayer.query.filter_by(game_id=game.id, role='runner').count()
    return render_template('join_team.html', game=game, hunters=hunters, runners=runners, **game_sound_ctx(game))


@app.route('/api/game/<code>/lobby_state')
@login_required
def api_lobby_state(code):
    """Returns current lobby player list â€” used as WS fallback."""
    game = Game.query.filter_by(code=code).first_or_404()
    if not GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first():
        return jsonify(error='Niet in spel'), 403
    countdown_remaining = 0
    countdown_until = None
    if game.countdown_until and datetime.utcnow() < game.countdown_until:
        countdown_remaining = max(0, int(math.ceil((game.countdown_until - datetime.utcnow()).total_seconds())))
        countdown_until = utc_iso(game.countdown_until)
    players = []
    for p in game.players.all():
        players.append({
            'user_id':   p.user_id,
            'username':  p.user.username,
            'codename':  p.codename,
            'role':      p.role,
            'gps':       p.gps_enabled,
            'gps_age': gps_age(p),
            'max_lives': player_max_lives(p),
            'camera':    p.camera_enabled,
            'is_ready':  p.is_ready,
            'is_creator': p.user_id == game.creator_id,
            'is_bot': bool(p.user.is_bot),
            'bot_difficulty': (p.bot_difficulty or game.difficulty or 'medium') if p.user.is_bot else None,
            'bot_pace': p.bot_pace if p.user.is_bot else None,
            'persona': persona_of(p),
        })
    return jsonify(
        players=players,
        status=game.status,
        countdown_remaining=countdown_remaining,
        countdown_until=countdown_until,
        headstart_minutes=game.headstart_minutes,
        ws_clients=hub.count(code),
    )

@app.route('/lobby/<code>')
@login_required
def lobby(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return redirect(url_for('join_team', code=code))
    if game.status != 'lobby':
        return redirect(url_for('game_dashboard', code=code))
    players = GamePlayer.query.filter_by(game_id=game.id).all()
    qr_file = f"qr_{code}.png"
    qr_path = os.path.join(os.path.dirname(__file__), 'static', 'qr', qr_file)
    if not os.path.exists(qr_path):
        generate_qr(code, app.config['BASE_URL'])
    join_url = f"{app.config['BASE_URL']}/join?code={code}"
    return render_template('lobby.html', class_loadouts=CLASS_LOADOUTS, game=game, me=me, players=players,
                           qr_file=qr_file, join_url=join_url,
                           run_live=run_live_on(game), final_sprint=final_phase_at(game) is not None,
                           game_extras=get_game_extras(game), push_key=vxpush.settings()[0] if vxpush.enabled() else "", **game_sound_ctx(game))

def game_settings_dict(game):
    return {
        'duration_minutes': game.duration_minutes,
        'headstart_minutes': game.headstart_minutes,
        'hunter_interval_sec': game.hunter_interval_sec,
        'runner_interval_sec': game.runner_interval_sec,
        'target_enabled': game.target_enabled,
        'target_duration_sec': game.target_duration_sec,
        'target_cooldown_sec': game.target_cooldown_sec,
        'target_uses_per_runner': game.target_uses_per_runner,
        'show_distance': game.show_distance,
        'live_tracking': game.live_tracking,
        'offline_button': game.offline_button,
        'offline_uses': game.offline_uses,
        'max_offline_sec': game.max_offline_sec,
        'team_mode': game.team_mode,
        'pause_allowed': game.pause_allowed,
        'max_pause_sec': game.max_pause_sec,
        'bike_allowed': game.bike_allowed,
        'feat_hacker': game.feat_hacker,
        'feat_glitch': game.feat_glitch,
        'feat_photo_missions': game.feat_photo_missions,
        'hunter_multiplier': game.multiplier_for('hunter'),
        'runner_multiplier': game.multiplier_for('runner'),
        'difficulty': game.difficulty,
    }

@app.route('/lobby/<code>/settings', methods=['POST'])
@login_required
def lobby_settings(code):
    game = Game.query.filter_by(code=code).first_or_404()
    if game.creator_id != current_user.id:
        return jsonify(error='Alleen maker'), 403
    if game.status != 'lobby':
        return jsonify(error='Spel al gestart'), 400
    f = request.get_json() or {}
    def clamp_int(key, current, lo, hi):
        try:
            return max(lo, min(hi, int(f.get(key, current))))
        except (TypeError, ValueError):
            return current
    def bool_val(key, current):
        return bool(f[key]) if key in f else current
    if 'duration_minutes'    in f: game.duration_minutes    = clamp_int('duration_minutes', game.duration_minutes, 5, 300)
    if 'headstart_minutes'   in f: game.headstart_minutes   = clamp_int('headstart_minutes', game.headstart_minutes, 0, 30)
    if 'duration_minutes' in f or 'headstart_minutes' in f:
        # Headstart shouldn't eat up more than a third of a (short) game
        game.headstart_minutes = min(game.headstart_minutes, max(0, game.duration_minutes // 3))
    if 'hunter_interval_sec' in f: game.hunter_interval_sec = clamp_int('hunter_interval_sec', game.hunter_interval_sec, 60, 7200)
    if 'runner_interval_sec' in f:
        game.runner_interval_sec = None if f.get('runner_interval_sec') in (None, '', 'off') else clamp_int('runner_interval_sec', game.runner_interval_sec or 600, 60, 7200)
    if 'target_enabled'      in f: game.target_enabled      = bool_val('target_enabled', game.target_enabled)
    if 'target_duration_sec' in f: game.target_duration_sec = clamp_int('target_duration_sec', game.target_duration_sec, 60, 1800)
    if 'target_cooldown_sec' in f: game.target_cooldown_sec = clamp_int('target_cooldown_sec', game.target_cooldown_sec, 60, 3600)
    if 'target_uses_per_runner' in f: game.target_uses_per_runner = clamp_int('target_uses_per_runner', game.target_uses_per_runner, 0, 10)
    if 'show_distance'      in f: game.show_distance       = bool_val('show_distance', game.show_distance)
    if 'live_tracking'      in f: game.live_tracking       = bool_val('live_tracking', game.live_tracking)
    if 'offline_button'      in f: game.offline_button      = bool_val('offline_button', game.offline_button)
    if 'offline_uses'        in f: game.offline_uses        = clamp_int('offline_uses', game.offline_uses, 1, 5)
    if 'max_offline_sec'     in f: game.max_offline_sec     = clamp_int('max_offline_sec', game.max_offline_sec, 30, 600)
    if 'team_mode'           in f: game.team_mode           = bool_val('team_mode', game.team_mode)
    if 'pause_allowed'       in f: game.pause_allowed       = bool_val('pause_allowed', game.pause_allowed)
    if 'max_pause_sec'       in f: game.max_pause_sec       = clamp_int('max_pause_sec', game.max_pause_sec, 30, 1800)
    if 'bike_allowed'        in f: game.bike_allowed        = bool_val('bike_allowed', game.bike_allowed)
    if 'feat_hacker'         in f: game.feat_hacker         = bool_val('feat_hacker', game.feat_hacker)
    if 'feat_glitch'         in f: game.feat_glitch         = bool_val('feat_glitch', game.feat_glitch)
    if 'feat_photo_missions' in f: game.feat_photo_missions = bool_val('feat_photo_missions', game.feat_photo_missions)
    if any(k in f for k in ('hunter_interval_sec', 'runner_interval_sec', 'target_enabled', 'show_distance',
                            'live_tracking', 'offline_button', 'pause_allowed')):
        game.difficulty = 'custom'            # a changed rule makes it a custom game: points follow the rules
        game.hunter_multiplier, game.runner_multiplier = compute_multipliers(
            'custom', target_enabled=game.target_enabled, offline_button=game.offline_button,
            live_tracking=game.live_tracking, show_distance=game.show_distance, pause_allowed=game.pause_allowed,
            runner_interval_off=game.runner_interval_sec is None, hunter_interval_sec=game.hunter_interval_sec)
        game.points_multiplier = game.runner_multiplier
    db.session.commit()
    hub.broadcast(code, 'settings_updated', {
        'duration': game.duration_minutes,
        'headstart': game.headstart_minutes,
        'hunter_interval': game.hunter_interval_sec,
        'runner_interval': game.runner_interval_sec,
        'hunter_multiplier': game.multiplier_for('hunter'),
        'runner_multiplier': game.multiplier_for('runner'),
    })
    return jsonify(success=True, settings=game_settings_dict(game))

@app.route('/game/<code>')
@login_required
def game_dashboard(code):
    game = Game.query.filter_by(code=code).first_or_404()
    ensure_game_finished_if_needed(game)
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return redirect(url_for('join'))
    if game.status == 'lobby':
        return redirect(url_for('lobby', code=code))
    missions = photo_missions_for_game(game, me.role)
    sound_ctx=game_sound_ctx(game)
    return render_template('game_dashboard.html', game=game, me=me, missions=missions, game_icons=game_icons(),
                           run_live=run_live_on(game), lootboxes_on=bool(get_game_extras(game).get('dropboxes')),
                           playfield=get_playfield(game),
                           my_class=get_player_class(game, current_user.id),
                           CATCH_MIN_PROGRESS_PCT=catch_min_progress(game),
                           snowball_enabled=bool(get_game_extras(game).get('snowball_enabled')),
                           shrinking_zone=bool(get_game_extras(game).get('shrinking_zone')),
                           max_lives=player_max_lives(me), lives=lives_remaining(me),
                           **sound_ctx)

# â”€â”€ API: Lobby â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/api/game/<code>/gps_status', methods=['POST'])
@login_required
def api_gps_status(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    d = request.get_json(silent=True) or {}
    if game.status == 'finished':
        return jsonify(error='Spel afgelopen'), 410
    if game.status == 'active':
        return jsonify(success=True)  # never reset ongoing GPS or readiness by a delayed lobby request
    if 'gps' in d:
        me.gps_enabled = d.get('gps') is True
    if 'camera' in d:
        me.camera_enabled = d.get('camera') is True
    if me.gps_enabled:
        if d.get('lat') is not None and d.get('lon') is not None:
            fix = validated_fix(d)
            if fix is None: return jsonify(error='Ongeldige locatie'), 400
            me.last_lat, me.last_lon, me.last_accuracy, _ = fix
            me.last_seen = datetime.utcnow(); me.last_gps_at = fix_datetime(d)
    else:
        me.is_ready = False
        if game.status == 'lobby' and not d.get('temporary'):
            db.session.delete(me)
            db.session.commit()
            hub.broadcast(code, 'player_left', {'user_id': current_user.id, 'username': current_user.username, 'gps_denied': True})
            return jsonify(success=False, removed=True, redirect=url_for('dashboard'),
                           error='Locatie is verplicht. Je bent uit de lobby gehaald.'), 403
    db.session.commit()
    hub.broadcast(code, 'permissions_update', {
        'user_id': current_user.id,
        'gps': me.gps_enabled,
        'camera': me.camera_enabled,
    })
    return jsonify(success=True)

@app.route('/api/game/<code>/ready', methods=['POST'])
@login_required
def api_ready(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    ready = request.get_json().get('ready', False)
    if ready and (not me.gps_enabled or gps_age(me) is None or gps_age(me) > 45):
        return jsonify(error='Wacht eerst op een actuele GPS-locatie'), 400
    me.is_ready = ready; db.session.commit()
    hub.broadcast(code, 'player_ready', {'user_id': current_user.id, 'is_ready': ready,
                                          'codename': me.codename})
    return jsonify(success=True)


@app.route('/api/game/<code>/switch_role', methods=['POST'])
@login_required
def api_switch_role(code):
    game = Game.query.filter_by(code=code).first_or_404()
    if game.status != 'lobby': return jsonify(error='Spel al gestart'), 400
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    new_role = request.get_json().get('role')
    if new_role not in ('hunter', 'runner'): return jsonify(error='Ongeldige rol'), 400
    me.role     = new_role
    me.persona_id = None  # personages belong to one role
    me.is_ready = False  # reset ready on role change
    me.codename = assign_codename(new_role, game.id)
    db.session.commit()
    hub.broadcast(code, 'player_role_change', {
        'user_id': current_user.id,
        'username': current_user.username,
        'role': new_role,
        'codename': me.codename,
    })
    return jsonify(success=True, codename=me.codename)

@app.route('/api/game/<code>/start', methods=['POST'])
@login_required
def api_start_game(code):
    game = Game.query.filter_by(code=code).first_or_404()
    if game.creator_id != current_user.id: return jsonify(error='Alleen maker'), 403
    if game.status != 'lobby' or game.countdown_until: return jsonify(error='Al gestart'), 400
    if get_game_extras(game).get('game_style') == 'zombie' and not get_playfield(game):
        return jsonify(error='Zombie Survival heeft een veilig speelveld nodig.'), 400
    f = request.get_json(silent=True) or {}
    force_start = bool(f.get('force_start'))
    players  = game.players.all()
    hunters  = [p for p in players if p.role == 'hunter']
    runners  = [p for p in players if p.role == 'runner']
    if not hunters: return jsonify(error='Minimaal 1 hunter nodig'), 400
    if not runners: return jsonify(error='Minimaal 1 runner nodig'), 400
    not_ready = [p for p in players if not p.is_ready]
    if not_ready:
        return jsonify(error='Niet klaar: ' + ', '.join(p.user.username for p in not_ready)), 400
    no_gps = [p for p in players if not p.gps_enabled or p.last_lat is None or p.last_lon is None
              or (not p.user.is_bot and (gps_age(p) is None or gps_age(p) > 45))]
    if no_gps:
        return jsonify(error='GPS ontbreekt bij: ' + ', '.join(p.user.username for p in no_gps)), 400
    missing_camera = [p.user.username for p in players if not p.camera_enabled]
    if game.feat_photo_missions and missing_camera and not force_start:
        return jsonify(
            warning='Niet alle spelers hebben hun camera gedeeld. Wil je het spel toch starten?',
            missing_camera=missing_camera,
            can_force_start=True,
        ), 409

    assign_game_classes(game)

    # Broadcast countdown to ALL players immediately (including maker)
    # Frontend handles the 5-second countdown locally
    import gevent
    game.countdown_until = datetime.utcnow() + timedelta(seconds=5)
    db.session.commit()

    # Broadcast RIGHT NOW so everyone (including maker) starts at the same time
    hub.broadcast(code, 'countdown_start', {
        'seconds': 5,
        'countdown_until': utc_iso(game.countdown_until),
        'headstart_minutes': game.headstart_minutes,
    })

    # Start game after 5s in background
    def _do_start():
        gevent.sleep(5)
        with app.app_context():
            g2 = Game.query.filter_by(code=code).first()
            if g2 and g2.status == 'lobby':
                g2.status = 'active'
                g2.started_at = datetime.utcnow()
                for p in g2.players.all():
                    p.user.total_games += 1
                    p.max_lives = player_max_lives(p)
                    p.lives_left = p.max_lives
                    p.last_seen = g2.started_at        # everybody counts as present at the start
                SiteSetting.set(_zone_state_key(g2.id), '{}')    # everybody starts with a full life bar
                db.session.commit()
                hub.broadcast(code, 'game_started', {
                    'code': code,
                    'headstart_minutes': g2.headstart_minutes,
                })
                start_bot_loop(code)
                if zone_config(g2):
                    start_zone_loop(code)
    gevent.spawn(_do_start)
    # Return countdown=0 so maker's frontend also waits for WS event
    return jsonify(success=True, countdown=5,
                   countdown_until=utc_iso(game.countdown_until),
                   headstart_minutes=game.headstart_minutes)

# â”€â”€ API: In-game state â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/api/game/<code>/state')
@login_required
def api_state(code):
    game = Game.query.filter_by(code=code).first_or_404()
    ensure_game_finished_if_needed(game)
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    me.last_seen = datetime.utcnow()
    db.session.commit()
    pause_state = get_game_pause_state(game)
    if pause_state.get('active'):
        maybe_resume_game_from_pause(game)
        pause_state = get_game_pause_state(game)
    now = datetime.utcnow()

    # Check if in countdown phase
    in_countdown = (game.countdown_until and
                    game.status == 'lobby' and
                    now < game.countdown_until)
    elapsed   = game.effective_elapsed
    hs_left   = max(0, game.headstart_minutes * 60 - elapsed)
    time_left = max(0, game.duration_minutes  * 60 - elapsed)

    # Check active target on me (as runner)
    active_target = None
    if me.role == 'runner':
        t = (Target.query.filter_by(game_id=game.id, runner_id=current_user.id, is_active=True)
             .order_by(Target.activated_at.desc()).first())
        if t and t.expires_at and now < t.expires_at:
            # Find distance from hunter to me
            hunter_gp = GamePlayer.query.filter_by(game_id=game.id,
                                                    user_id=t.hunter_id).first()
            dist_to_hunter = None
            if hunter_gp and hunter_gp.last_lat and me.last_lat:
                dist_to_hunter = round(haversine(me.last_lat, me.last_lon,
                                                  hunter_gp.last_lat, hunter_gp.last_lon))
            active_target = {
                'hunter': t.hunter.username,
                'hunter_codename': hunter_gp.codename if hunter_gp else '?',
                'expires_in': max(0, int(math.ceil((t.expires_at - now).total_seconds()))),
                'duration': game.target_duration_sec,
                'expires_at': utc_iso(t.expires_at),
                'distance': dist_to_hunter,
            }
        elif t and t.is_active:
            t.is_active = False; db.session.commit()

    # Hunter cooldown
    hunter_cd = 0
    if me.role == 'hunter' and me.target_used_at and game.target_enabled:
        rem = game.target_cooldown_sec - (now - me.target_used_at).total_seconds()
        hunter_cd = max(0, int(math.ceil(rem)))

    hunter_active_target = None
    if me.role == 'hunter':
        ht = (Target.query.filter_by(game_id=game.id, hunter_id=current_user.id, is_active=True)
              .order_by(Target.activated_at.desc()).first())
        if ht and ht.expires_at and now < ht.expires_at:
            runner_gp = GamePlayer.query.filter_by(game_id=game.id, user_id=ht.runner_id).first()
            hunter_active_target = {
                'runner_id': ht.runner_id,
                'runner_codename': runner_gp.codename if runner_gp else '?',
                'hunter_id': ht.hunter_id,
                'expires_in': max(0, int(math.ceil((ht.expires_at - now).total_seconds()))),
                'duration': game.target_duration_sec,
                'expires_at': utc_iso(ht.expires_at),
            }
        elif ht and ht.is_active:
            ht.is_active = False
            db.session.commit()

    # Enforce offline limit â€” auto come back online and broadcast location
    for op in game.players:
        if op.is_offline and op.offline_since and game.max_offline_sec > 0:
            if (now - op.offline_since).total_seconds() >= game.max_offline_sec:
                op.is_offline = False; op.offline_since = None
                db.session.commit()
                hub.broadcast(code, 'runner_online', {
                    'user_id': op.user_id,
                    'codename': op.codename,
                    'forced': True,
                })

    effects = get_game_effects(game)
    players = []
    pause_active = bool(pause_state.get('active'))
    visible_key = f'hunter_visible:{game.id}'
    try:
        released = json.loads(SiteSetting.get(visible_key, '{}') or '{}') if me.role == 'hunter' else {}
    except (ValueError, TypeError):
        released = {}
    if not isinstance(released, dict):
        released = {}
    previous_released = dict(released)
    for p in game.players:
        pd = {
            'id': p.user_id,
            'username': p.user.username,
            'codename': p.codename or p.user.username,
            'real_revealed': p.real_name_revealed,
            'role': p.role,
            'is_ready': p.is_ready,
            'gps': p.gps_enabled,
            'gps_age': gps_age(p),
            'lives': lives_remaining(p), 'max_lives': player_max_lives(p),
            'points': round(p.points, 2),
            'distance': round(p.distance),
            'is_offline': p.is_offline,
            'is_paused': pause_active or p.is_paused,
            'is_caught': p.is_caught,
            'is_bot': bool(p.user.is_bot),
            'persona': persona_of(p),
            'offline_uses_left': p.offline_uses_left,
            'offline_remaining': max(0, int(math.ceil(game.max_offline_sec - (now - p.offline_since).total_seconds()))) if p.is_offline and p.offline_since and game.max_offline_sec else 0,
            'offline_until': utc_iso(p.offline_since + timedelta(seconds=game.max_offline_sec)) if p.is_offline and p.offline_since and game.max_offline_sec else None,
            'last_seen': p.last_seen.isoformat() if p.last_seen else None,
        }
        # Hunters see runner positions (after headstart, not offline/paused)
        if (me.role == 'hunter' and p.role == 'runner' and game.is_headstart_over
                and not p.is_offline and not (pause_active or p.is_paused) and not p.is_caught
                and p.last_lat is not None):
            snap = released_spot(game, p)
            if snap:
                pd['lat'] = snap['lat']; pd['lon'] = snap['lon']
                pd['location_live'] = bool(snap.get('live'))
                pd['location_slot'] = snap.get('slot')
                pd['location_observed_at'] = snap.get('observed_at')
                if snap.get('delayed_until'):
                    pd['location_delayed'] = True                    # sits in a schuilkelder: the update comes later
            glitch_until = float(effects.get('glitches', {}).get(str(p.user_id), 0) or 0)
            if glitch_until > _now_ts() and 'lat' in pd:
                pd['lat'], pd['lon'] = _destination_point(pd['lat'], pd['lon'], 90, (p.user_id * 47) % 360)
                pd['glitched'] = True
            tracked = tracker_left(effects, p.user_id)
            running = is_running(game, p)
            if tracked or running:                                      # tracker-dart or running: the real spot, live
                pd['lat'], pd['lon'] = p.last_lat, p.last_lon
                pd['location_live'] = True
                pd['running'] = running
                pd['location_observed_at'] = utc_iso(p.last_gps_at or p.last_seen)
                pd.pop('glitched', None); pd.pop('location_delayed', None)
            if tracked:
                pd['tracked_left'] = tracked
            decoy = (effects.get('decoys') or {}).get(str(p.user_id))
            if decoy and not tracked and not running and float(decoy.get('until') or 0) > _now_ts() and 'lat' in pd:
                fake = {'lat': decoy['lat'], 'lon': decoy['lng']}
                if decoy.get('swap'):                                  # which of the two is real? you can't tell
                    pd['alt'] = {'lat': pd['lat'], 'lon': pd['lon']}
                    pd['lat'], pd['lon'] = fake['lat'], fake['lon']
                else:
                    pd['alt'] = fake
        if p.role == 'runner' and not p.is_caught and freeze_view(effects, p.user_id):
            pd['frozen_left'] = freeze_view(effects, p.user_id)['left']

        # Runners see distance to hunters
        if me.role == 'runner' and p.role == 'hunter' and p.last_lat and me.last_lat:
            pd['distance_to'] = round(haversine(me.last_lat, me.last_lon,
                                                 p.last_lat, p.last_lon))
        if (me.role == 'runner' and p.role == 'hunter' and not p.is_caught and not (pause_active or p.is_paused)
                and p.last_lat is not None and is_running(game, p)):    # a running hunter is live for the runners
            pd.update(lat=p.last_lat, lon=p.last_lon, running=True, location_live=True,
                      location_observed_at=utc_iso(p.last_gps_at))

        # Always store only the position(s) already authorised for hunters, including
        # active game effects. Never materialise a new position during offline/pause.
        if me.role == 'hunter' and p.role == 'runner' and game.is_headstart_over:
            key = str(p.user_id)
            if 'lat' in pd and 'lon' in pd:
                if p.hacker_active and p.hacker_until and now < p.hacker_until:
                    pd['lat'], pd['lon'] = _destination_point(pd['lat'], pd['lon'], 250, (p.user_id*83)%360)
                    pd.pop('alt', None)
                observed = pd.get('location_observed_at') or utc_iso(p.last_gps_at or p.last_seen or now)
                record = {'lat': pd['lat'], 'lon': pd['lon'], 'observed_at': observed}
                if pd.get('alt'):
                    record['alt'] = pd['alt']
                released[key] = record
            if key in released and not p.is_caught:
                pd['last_visible'] = released[key]
            # Do NOT put this private sighting in 'lat' or the shared last_visible.
            # Seeing a bot in person must not reveal it to all other hunters.
            sight = nearby_bot_sighting(game, me, p, pause_active)
            if sight:
                pd['bot_sighting'] = sight
        players.append(pd)
    if me.role == 'hunter' and released != previous_released:
        SiteSetting.set(visible_key, json.dumps(released))

    nearest_hunter = None
    if me.role == 'runner' and me.last_lat:
        dists = [haversine(me.last_lat, me.last_lon, p.last_lat, p.last_lon)
                 for p in game.players if p.role == 'hunter' and p.last_lat and not p.is_caught]
        if dists: nearest_hunter = round(min(dists))

    # Offline allowed? (last 10% of game = no offline)
    offline_allowed_now = me.offline_uses_left > 0 and game.progress_pct < 90
    # Can use offline? Not if targeted
    if active_target: offline_allowed_now = False
    if not game.is_headstart_over:
        offline_allowed_now = False
    if pause_active:
        offline_allowed_now = False
    end_result = get_game_end_result(game)
    my_mission = get_my_mission(game, me)                  # first: a failed mission can change my points

    return jsonify(
        status=game.status, players=players, elapsed=elapsed,
        server_now=utc_iso(now),
        hs_left=hs_left, headstart_over=game.is_headstart_over,
        time_left=time_left, progress_pct=round(game.progress_pct, 1),
        my_role=me.role, my_codename=me.codename,
        my_points=round(me.points, 2), my_distance=round(me.distance),
        my_gps=me.gps_enabled, is_finished=game.is_finished,
        my_lives=lives_remaining(me), max_lives=player_max_lives(me),
        snowball_enabled=bool(get_game_extras(game).get('snowball_enabled')),
        snowball_cooldown=shot_cooldown(me),
        winner_role=end_result.get('winner_role'), end_reason=end_result.get('reason'),
        end_message=end_result.get('message'), no_points=bool(end_result.get('no_points')),
        playfield_status=playfield_status(game, me.last_lat, me.last_lon) if me.last_lat is not None and me.last_lon is not None else 'unknown',
        zone_pressure=get_zone_pressure(game, current_user.id),
        loc_view=runner_location_view(game, me),
        is_offline=me.is_offline, is_paused=pause_active or me.is_paused, pause_active=pause_active,
        pause_reason=pause_state.get('reason'), is_caught=me.is_caught,
        offline_uses_left=me.offline_uses_left,
        offline_remaining=max(0, int(math.ceil(game.max_offline_sec - (now - me.offline_since).total_seconds()))) if me.is_offline and me.offline_since and game.max_offline_sec else 0,
        offline_until=utc_iso(me.offline_since + timedelta(seconds=game.max_offline_sec)) if me.is_offline and me.offline_since and game.max_offline_sec else None,
        nearest_hunter=nearest_hunter, active_target=active_target,
        hunter_active_target=hunter_active_target,
        in_countdown=in_countdown,
        hunter_target_cooldown=hunter_cd,
        pause_remaining=0,
        offline_allowed_now=offline_allowed_now,
        # game config
        hunter_interval=hunter_interval_now(game),
        runner_interval=runner_interval_now(game),
        final_phase=in_final_phase(game),
        my_running=is_running(game, me) and not me.is_offline and not pause_active,
        target_enabled=game.target_enabled,
        offline_button=game.offline_button,
        live_tracking=game.live_tracking,
        pause_allowed=game.pause_allowed,
        show_distance=game.show_distance,
        feat_emergency=game.feat_emergency,
        emergencies=emergencies(game),
        team_mode=game.team_mode,
        lootboxes=lootboxes_for(game, me),
        my_class=get_player_class(game, current_user.id),
        class_cooldown=class_cooldown_remaining(game, current_user.id),
        hazards=[h for h in effects.get('hazards', []) if h.get('owner_id') == current_user.id],
        zone=zone_info(game),
        missions=missions_for_role(game, me.role),
        my_mission=my_mission,
        mission_note=pop_mission_note(game, current_user.id) if mission_config(game) else None,
        items=items_view(effects, current_user.id, game),
        shelters=get_game_shelters(game),
        shelters_locked=shelters_locked(game),
        catch_mode=catch_mode(game),
        catch_cooldown=max(0, int(math.ceil(float((effects.get('catch_cd') or {}).get(str(current_user.id), 0) or 0) - _now_ts()))),
        my_frozen=freeze_view(effects, current_user.id),
        catch_ask=catch_ask_view(game, effects, me),
        my_tracked=tracker_left(effects, current_user.id) if me.role == 'runner' else 0,
        my_decoy=(lambda dcy: {'lat': dcy['lat'], 'lon': dcy['lng'], 'left': int(float(dcy['until']) - _now_ts())}
                  if dcy and float(dcy.get('until') or 0) > _now_ts() else None)((effects.get('decoys') or {}).get(str(current_user.id))),
        zone_points=(get_playfield(game) or {}).get('points') if zone_config(game) else None,
    )

def _clear_gps(game):
    """Remove GPS coordinates when game ends."""
    for p in game.players:
        p.last_lat = None; p.last_lon = None; p.last_accuracy = None
    db.session.commit()

_last_ping_at = {}  # (game_id, user_id) -> time.time(), throttles LocationPing inserts
LOCATION_PING_INTERVAL_SEC = 20

def _maybe_log_location_ping(game, user_id, lat, lon):
    key = (game.id, user_id)
    now = time.time()
    if now - _last_ping_at.get(key, 0) < LOCATION_PING_INTERVAL_SEC:
        return
    _last_ping_at[key] = now
    db.session.add(LocationPing(game_id=game.id, user_id=user_id, lat=lat, lon=lon))

def finish_game(game, reason='manual', broadcast=True):
    """Finish a game once, clear locations, send summary mail and notify clients."""
    if not game or game.status == 'finished':
        return False
    hunters, runners = active_role_counts(game)
    active_total = hunters + runners
    winner_role = None
    no_points = False
    message = None
    if active_total == 0:
        no_points = True
        message = 'Alle spelers zijn uit het spel. Het spel is afgesloten.'
    if reason == 'time_up':
        winner_role = 'runner'
        message = 'De tijd is voorbij. Runners hebben gewonnen.'
    elif reason in ('player_left', 'not_enough_players', 'player_timeout') and active_total == 1:
        if game.progress_pct >= 75:
            winner_role = 'hunter' if hunters == 1 else 'runner'
            message = 'Iedereen heeft het spel verlaten. Jij bent als laatste over en hebt gewonnen.'
        else:
            no_points = True
            message = 'Iedereen heeft het spel verlaten. Helaas is er nog te kort gespeeld, waardoor je geen punten hebt gekregen.'
    elif active_total > 0 and runners < 1:
        winner_role = 'hunter'
        message = 'Er zijn geen actieve runners meer. Hunters hebben gewonnen.'
    elif active_total > 0 and hunters < 1:
        winner_role = 'runner'
        message = 'Er zijn geen actieve hunters meer. Runners hebben gewonnen.'
    if get_game_extras(game).get('game_style') == 'zombie' and winner_role:
        message = 'De overlevenden hebben de uitbraak doorstaan!' if winner_role == 'runner' else 'De zombiehorde heeft alle overlevenden uitgeschakeld.'
    game.status = 'finished'
    SiteSetting.query.filter_by(key=f'push_subscriptions:{game.id}').delete(synchronize_session=False)
    for key in list(_PUSH_PRESENCE):
        if key[0]==game.id: _PUSH_PRESENCE.pop(key,None)
    game.ended_at = datetime.utcnow()
    if winner_role in ('hunter', 'runner') and not no_points:
        for p in game.players:
            if p.role == winner_role:
                if winner_role == 'hunter':
                    p.user.hunter_wins += 1
                else:
                    p.user.runner_wins += 1
    SiteSetting.set(_game_end_result_key(game.id), json.dumps({
        'reason': reason,
        'winner_role': winner_role,
        'no_points': no_points,
        'message': message,
        'ended_at': game.ended_at.isoformat(),
    }))
    save_game_pause_state(game, {})
    for p in game.players:
        p.is_paused = False
        p.paused_since = None
        p.pause_reason = None
    db.session.commit()
    _clear_gps(game)
    forget_runs(game)
    _GROUNDS.pop(game.code, None)
    for p in game.players:
        _last_ping_at.pop((game.id, p.user_id), None)
    if broadcast:
        hub.broadcast(game.code, 'game_ended', {'code': game.code, 'reason': reason, 'winner_role': winner_role, 'no_points': no_points, 'message': message})
    send_game_summary_email(game)
    return True

def active_role_counts(game):
    hunters = GamePlayer.query.filter_by(game_id=game.id, role='hunter', is_caught=False).count()
    runners = GamePlayer.query.filter_by(game_id=game.id, role='runner', is_caught=False).count()
    return hunters, runners

def ensure_game_finished_if_needed(game):
    """Close active games when time is up or one side no longer has players."""
    if not game or game.status != 'active':
        return False
    sweep_stale_players(game)
    if game.is_finished:
        return finish_game(game, 'time_up')
    hunters, runners = active_role_counts(game)
    if hunters < 1 or runners < 1:
        return finish_game(game, 'not_enough_players')
    return False

_last_active_game_sweep = None

@app.before_request
def sweep_finished_active_games():
    global _last_active_game_sweep
    if request.endpoint in ('static', 'uploaded_file', 'bg_file', 'qr_image'):
        return
    now = datetime.utcnow()
    if _last_active_game_sweep and (now - _last_active_game_sweep).total_seconds() < 60:
        return
    _last_active_game_sweep = now
    for g in Game.query.filter_by(status='active').all():
        sweep_stale_players(g)
        ensure_game_finished_if_needed(g)
    for g in Game.query.filter_by(status='finished').all():
        if g.ended_at and (now - g.ended_at).total_seconds() > 15 * 60:
            db.session.delete(g)
    db.session.commit()
    # Guest identities whose games no longer exist become non-identifying; keep FK history.
    for u in User.query.filter_by(is_guest=True).filter(User.guest_game_id.isnot(None)).all():
        if db.session.get(Game, u.guest_game_id) is None:
            u.username = f'Gast-{u.id}-{secrets.token_hex(4)}'
            u.guest_game_id = None
    db.session.commit()

# Push subscriptions are per game and account, never exposed in state or logs.
_PUSH_PRESENCE = {}
def push_subscriptions(game):
    try:
        data=json.loads(SiteSetting.get(f'push_subscriptions:{game.id}', '{}') or '{}')
        return data if isinstance(data,dict) else {}
    except (ValueError,TypeError):
        return {}

@app.route('/api/game/<code>/push', methods=['POST'])
@login_required
def api_push_subscription(code):
    game=Game.query.filter_by(code=code).first_or_404()
    if not GamePlayer.query.filter_by(game_id=game.id,user_id=current_user.id).first():
        return jsonify(error='Niet in spel'),403
    if game.status!='lobby' or not vxpush.enabled():
        return jsonify(error='Alleen beschikbaar in de lobby met Web Push ingesteld'),400
    data=request.get_json(silent=True) or {}
    if not vxpush.valid_subscription(data):
        return jsonify(error='Ongeldig push-abonnement'),400
    subscriptions=push_subscriptions(game)
    subscriptions[str(current_user.id)]={'endpoint':data['endpoint'],'keys':data['keys']}
    SiteSetting.set(f'push_subscriptions:{game.id}',json.dumps(subscriptions))
    return jsonify(success=True)

@app.route('/api/game/<code>/presence', methods=['POST'])
@login_required
def api_game_presence(code):
    game=Game.query.filter_by(code=code).first_or_404()
    if game.status!='active' or not GamePlayer.query.filter_by(game_id=game.id,user_id=current_user.id).first():
        return jsonify(error='Niet in spel'),403
    data=request.get_json(silent=True) or {}
    if type(data.get('visible')) is not bool:
        return jsonify(error='Ongeldige status'),400
    _PUSH_PRESENCE[(game.id,current_user.id)]=(data['visible'],time.time())
    return jsonify(success=True)

def notify_zone_push(game, tag, body, only_user=None):
    if not vxpush.enabled():
        return
    subscriptions=push_subscriptions(game)
    for player in game.players:
        if player.is_caught or (only_user is not None and player.user_id!=only_user):
            continue
        sub=subscriptions.get(str(player.user_id))
        if not sub:
            continue
        visible,when=_PUSH_PRESENCE.get((game.id,player.user_id),(True,0))
        age=gps_age(player)
        if visible and age is not None and age<30:
            continue
        if not visible and time.time()-when>game.duration_minutes*60+600:
            continue
        vxpush.enqueue(sub, 'VenTrax GPS', body, game.code, tag)

@app.route('/api/game/<code>/location', methods=['POST'])
@login_required
def api_location(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    if ensure_game_finished_if_needed(game):
        return jsonify(error='Spel afgelopen', status='finished'), 410
    if game.status != 'active': return jsonify(error='Spel niet actief'), 400
    d = request.get_json(silent=True) or {}
    fix = validated_fix(d)
    if fix is None: return jsonify(error='Ongeldige locatie'), 400
    lat, lon, acc, speed_ms = fix
    acquired = fix_datetime(d)
    if type(d.get('visible')) is bool:
        _PUSH_PRESENCE[(game.id,me.user_id)]=(d['visible'],time.time())
    if me.last_gps_at and acquired <= me.last_gps_at:
        return jsonify(success=True, duplicate=True, points=round(me.points, 2), distance=round(me.distance),
                       zone_pressure=get_zone_pressure(game, me.user_id), eliminated=bool(me.is_caught))
    gps_gap = (acquired-me.last_gps_at).total_seconds() if me.last_gps_at else 0
    recovering = gps_gap > 35
    old_position = (me.last_lat, me.last_lon) if me.last_lat is not None and me.last_lon is not None else None
    moved_m = haversine(*old_position, lat, lon) if old_position else 0
    if me.is_caught:
        return jsonify(success=True, eliminated=True, points=round(me.points, 2), distance=round(me.distance))
    if me.last_lat is not None and me.last_lon is not None and not me.is_paused and acc <= 50:
        dist = haversine(me.last_lat, me.last_lon, lat, lon)
        if 0 < dist < 500:  # sanity: max 500m per update
            pts = calc_points(dist, speed_ms, game.multiplier_for(me.role))
            # Double points if targeted
            if game.target_enabled:
                t = (Target.query.filter_by(game_id=game.id, is_active=True)
                     .filter((Target.hunter_id == current_user.id) |
                             (Target.runner_id == current_user.id)).first())
                if t and t.expires_at and datetime.utcnow() < t.expires_at:
                    pts *= 2
            me.distance += dist; me.points += pts
            current_user.total_distance += dist; current_user.total_points += pts

    me.last_lat = lat; me.last_lon = lon
    me.last_accuracy = acc; me.last_speed_ms = speed_ms
    me.last_seen = datetime.utcnow(); me.gps_enabled = True
    me.last_gps_at = acquired
    running = track_running(game, me, speed_ms, acc, moved_m, gps_gap)
    _maybe_log_location_ping(game, current_user.id, lat, lon)
    hazard_messages = check_hazard_triggers(game, me, code)
    outside_m = playfield_outside_distance_m(game, lat, lon)
    forbidden = in_forbidden_area(game, lat, lon)
    zone_pressure = update_zone_pressure(game, me, outside_m, forbidden, acc, recovering=recovering, old_position=old_position, gps_gap=gps_gap)
    eliminated = False
    if zone_pressure.get('outside'):
        # One warning when you step outside (the life bar shows the rest), not one on every GPS update.
        if zone_pressure.get('just_left'):
            notify_zone_push(game, 'zone-out', 'Je laatst gemelde locatie is buiten de veilige zone. Open het spel en keer veilig terug!', only_user=me.user_id)
            hazard_messages.append('Je bent in een verboden gebied. Ga direct weg!' if forbidden
                                   else 'Je bent buiten het speelveld. Ga direct terug!')
            log_activity('playfield_violation', f'{me.codename or current_user.username} buiten speelveld in {game.code}')
        if zone_pressure.get('seconds', 0) >= zone_pressure.get('limit_sec', 30) and not me.is_caught and acc<=50:
            me.is_caught = True
            eliminated = True
            hub.broadcast(code, 'player_zone_out', {
                'user_id': current_user.id,
                'codename': me.codename or current_user.username,
                'role': me.role,
                'forbidden': bool(forbidden),
            })
    freeze = None
    shelter = None
    try:
        freeze = check_freeze(game, me, lat, lon, acc)
        if freeze and freeze.get('caught'):
            hazard_messages.append(f"Je bewoog {freeze['moved']} m terwijl je bevroren was. Je bent gepakt!")
        shelter = update_shelter(game, me, lat, lon)
    except Exception:
        app.logger.exception('freeze / shelter check failed')
    eliminated = eliminated or bool(me.is_caught)
    # Anti-cheat: flag suspiciously high speed (>25 km/h = ~7 m/s)
    if speed_ms and speed_ms > 7.0:
        log_activity('high_speed', f'{speed_ms_to_kmh(speed_ms):.1f} km/h', flag=True)
    db.session.commit()
    maybe_resume_game_from_pause(game)

    if me.is_caught and ensure_game_finished_if_needed(game):
        return jsonify(error='Spel afgelopen', status='finished',
                       hazard_messages=hazard_messages, eliminated=True,
                       zone_pressure=get_zone_pressure(game, current_user.id)), 410

    nearest_hunter = None
    if me.role == 'runner' and not me.is_caught:
        dists = [haversine(lat, lon, p.last_lat, p.last_lon)
                 for p in game.players if p.role == 'hunter' and p.last_lat is not None and not p.is_caught]
        if dists: nearest_hunter = round(min(dists))
    mission = None
    mission_note = None
    try:
        mission = mission_progress(game, me, current_user, lat, lon, _now_ts())
        if mission and mission.get('done'):
            db.session.commit()
        mission_note = (mission or {}).get('ended') or (pop_mission_note(game, current_user.id) if mission_config(game) else None)
    except Exception:
        app.logger.exception('mission progress failed')
    return jsonify(success=True, points=round(me.points, 2), distance=round(me.distance, 1),
                   hazard_messages=hazard_messages, nearest_hunter=nearest_hunter, mission=mission,
                   mission_note=mission_note, freeze=freeze, shelter=shelter, running=running and not me.is_offline,
                   eliminated=eliminated, zone_pressure=get_zone_pressure(game, current_user.id))

@app.route('/api/game/<code>/offline', methods=['POST'])
@login_required
def api_offline(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me or me.role != 'runner': return jsonify(error='Alleen runners'), 403
    if get_game_pause_state(game).get('active'):
        return jsonify(error='Pauze actief'), 400
    if not game.offline_button:       return jsonify(error='Offline knop uit'), 400
    if not game.is_headstart_over:
        return jsonify(error='Offline kan pas na de voorsprong gebruikt worden'), 400

    # Can't go offline if targeted
    active_t = Target.query.filter_by(game_id=game.id, runner_id=current_user.id,
                                       is_active=True).first()
    if active_t and active_t.expires_at and datetime.utcnow() < active_t.expires_at:
        return jsonify(error='Je bent een target â€” je kunt niet offline gaan!'), 400

    # Can't use in last 10% of game
    if game.progress_pct >= 90:
        return jsonify(error='Offline niet beschikbaar in de laatste 10% van het spel'), 400

    if me.is_offline:
        remaining = max(0, int(game.max_offline_sec - (datetime.utcnow() - me.offline_since).total_seconds())) if me.offline_since else 0
        return jsonify(error=f'Je bent al offline. Nog {remaining}s.'), 400

    # Going offline. Runner cannot manually turn this off again.
    if me.offline_uses_left <= 0:
        return jsonify(error='Geen offline knoppen meer over'), 400
    me.is_offline = True; me.offline_since = datetime.utcnow()
    me.offline_uses_left -= 1
    hub.broadcast(code, 'runner_offline', {
        'user_id':   current_user.id,
        'codename':  me.codename or current_user.username,
        'duration':  game.max_offline_sec,
        'uses_left': me.offline_uses_left,
        'offline_since': utc_iso(me.offline_since),
        'offline_until': utc_iso(me.offline_since + timedelta(seconds=game.max_offline_sec)),
    })
    db.session.commit()
    return jsonify(success=True, is_offline=me.is_offline,
                   offline_uses_left=me.offline_uses_left,
                   offline_remaining=game.max_offline_sec,
                   offline_until=utc_iso(me.offline_since + timedelta(seconds=game.max_offline_sec)))

@app.route('/api/game/<code>/pause', methods=['POST'])
@login_required
def api_pause(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    if not game.pause_allowed: return jsonify(error='Pauze niet toegestaan'), 400
    d = request.get_json()
    pausing = d.get('pause', True)
    reason  = d.get('reason', '')
    pause_state = get_game_pause_state(game)
    if pausing:
        if pause_state.get('active'):
            return jsonify(success=True, is_paused=True, pause_active=True)
        snapshot = {}
        for p in game.players.all():
            if p.is_caught:
                continue
            snapshot[str(p.user_id)] = {
                'lat': p.last_lat,
                'lon': p.last_lon,
                'accuracy': p.last_accuracy,
            }
            p.is_paused = True
            p.paused_since = datetime.utcnow()
            p.pause_reason = reason
        pause_state = {
            'active': True,
            'started_at': datetime.utcnow().isoformat(),
            'paused_since': datetime.utcnow().isoformat(),
            'total_paused_sec': int(pause_state.get('total_paused_sec') or 0),
            'reason': reason,
            'initiator_user_id': current_user.id,
            'snapshot': snapshot,
        }
        save_game_pause_state(game, pause_state)
        db.session.commit()
        hub.broadcast(code, 'runner_paused', {
            'user_id': current_user.id,
            'codename': me.codename,
            'reason': reason,
            'game_paused': True,
        })
        return jsonify(success=True, is_paused=True, pause_active=True)

    if not pause_state.get('active'):
        return jsonify(success=True, is_paused=False, pause_active=False)
    if not _pause_snapshot_ready(game, pause_state):
        return jsonify(error='Nog niet iedereen staat binnen 10 meter van de pauze-positie'), 400
    started_at = pause_state.get('started_at')
    total_paused_sec = int(pause_state.get('total_paused_sec') or 0)
    if started_at:
        try:
            total_paused_sec += max(0, int((datetime.utcnow() - datetime.fromisoformat(started_at)).total_seconds()))
        except Exception:
            pass
    pause_state['active'] = False
    pause_state['paused_since'] = None
    pause_state['total_paused_sec'] = total_paused_sec
    pause_state['resumed_at'] = datetime.utcnow().isoformat()
    save_game_pause_state(game, pause_state)
    for p in game.players.all():
        p.is_paused = False
        p.paused_since = None
        p.pause_reason = None
    db.session.commit()
    hub.broadcast(code, 'runner_unpaused', {
        'user_id': current_user.id,
        'forced': False,
        'game_paused': False,
    })
    return jsonify(success=True, is_paused=False, pause_active=False)

@app.route('/api/game/<code>/target', methods=['POST'])
@login_required
def api_set_target(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me or me.role != 'hunter': return jsonify(error='Alleen hunters'), 403
    if get_game_pause_state(game).get('active'):
        return jsonify(error='Pauze actief'), 400
    if not game.target_enabled:       return jsonify(error='Target systeem uit'), 400
    if me.target_used_at:
        rem = game.target_cooldown_sec - (datetime.utcnow() - me.target_used_at).total_seconds()
        if rem > 0: return jsonify(error=f'Cooldown: nog {int(rem)}s'), 429

    runner_id = request.get_json().get('runner_id')
    runner = GamePlayer.query.filter_by(game_id=game.id, user_id=runner_id,
                                        role='runner').first()
    if not runner: return jsonify(error='Runner niet gevonden'), 404
    if runner.is_caught: return jsonify(error='Runner al gepakt'), 400

    # Check per-runner use limit
    if game.target_uses_per_runner > 0:
        used = json.loads(me.target_uses_on or '{}')
        count = used.get(str(runner_id), 0)
        if count >= game.target_uses_per_runner:
            return jsonify(error=f'Target limiet bereikt voor deze runner ({game.target_uses_per_runner}x)'), 400
        used[str(runner_id)] = count + 1
        me.target_uses_on = json.dumps(used)

    Target.query.filter_by(game_id=game.id, hunter_id=current_user.id,
                            is_active=True).update({'is_active': False})
    t = Target(game_id=game.id, hunter_id=current_user.id, runner_id=runner_id,
               expires_at=datetime.utcnow() + timedelta(seconds=game.target_duration_sec))
    db.session.add(t); me.target_used_at = datetime.utcnow(); db.session.commit()

    # Calculate initial distance to include in broadcast
    initial_distance = None
    if me.last_lat and runner.last_lat:
        initial_distance = round(haversine(
            runner.last_lat, runner.last_lon, me.last_lat, me.last_lon
        ))
    payload = {
        'hunter_id':       current_user.id,
        'hunter_codename': me.codename or current_user.username,
        'runner_id':       runner_id,
        'runner_codename': runner.codename or runner.user.username,
        'duration':        game.target_duration_sec,
        'expires_at':      utc_iso(t.expires_at),
        'expires_in':      game.target_duration_sec,
        'distance':        initial_distance,
    }
    hub.broadcast(code, 'target_set', payload)
    return jsonify(success=True, target=payload, target_cooldown=game.target_cooldown_sec)

@app.route('/api/game/<code>/catch', methods=['POST'])
@login_required
def api_catch_runner(code):
    """Hunter marks a runner as caught."""
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me or me.role != 'hunter': return jsonify(error='Alleen hunters'), 403
    if game.status != 'active': return jsonify(error='Spel niet actief'), 400
    if not game.is_headstart_over or game.progress_pct < catch_min_progress(game):
        return jsonify(error=f'Aantikken kan pas vanaf {catch_min_progress(game)}% van de speeltijd.'), 400
    d = request.get_json()
    runner_id = d.get('runner_id')
    runner = GamePlayer.query.filter_by(game_id=game.id, user_id=runner_id,
                                        role='runner').first()
    if not runner: return jsonify(error='Runner niet gevonden'), 404
    if runner.is_caught: return jsonify(error='Al gepakt'), 400
    if me.is_caught or me.is_paused or get_game_pause_state(game).get('active'): return jsonify(error='Nu niet beschikbaar'), 400
    if hit_protected(runner): return jsonify(error='Runner heeft even bescherming'), 400
    located = [p for p in (me, runner) if p.last_lat is not None and p.last_lon is not None]
    if any(off_field(game, p) for p in located):
        return jsonify(error='Blijf in het veilige speelveld'),400
    ages = [gps_age(p) for p in (me, runner)]
    known = len(located) == 2 and None not in ages
    dist = haversine(me.last_lat, me.last_lon, runner.last_lat, runner.last_lon) if known else None
    if not (known and max(ages) <= CATCH_GPS_FRESH_SEC and dist <= catch_reach_m(me, runner)):
        if runner.user.is_bot or (known and dist > CATCH_ASK_M + 3 * max(ages)):
            return jsonify(error='Nog te ver weg. Je moet naast de runner staan.'), 400
        return ask_runner_if_caught(game, me, runner)

    remaining = do_catch(game, me, runner, current_user, how='tag')
    return jsonify(success=True, caught=runner.is_caught, lives=lives_remaining(runner), remaining=remaining)

@app.route('/api/game/<code>/catch_answer', methods=['POST'])
@login_required
def api_catch_answer(code):
    """The runner answers the question 'were you tagged?' (see ask_runner_if_caught)."""
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me or me.role != 'runner': return jsonify(error='Alleen runners'), 403
    if game.status != 'active' or me.is_caught or get_game_pause_state(game).get('active'):
        return jsonify(error='Nu niet beschikbaar'), 400
    effects = get_game_effects(game)
    q = catch_question(effects, me.user_id)
    hunter = q and GamePlayer.query.filter_by(game_id=game.id, user_id=q['by'], role='hunter', is_caught=False).first()
    if not hunter: return jsonify(error='De vraag is verlopen'), 400
    if (request.get_json(silent=True) or {}).get('yes') is True:
        do_catch(game, hunter, me, hunter.user, how='confirm')
        return jsonify(success=True, caught=bool(me.is_caught), lives=lives_remaining(me))
    q.update(denied=True, until=_now_ts() + CATCH_NO_SEC)
    save_game_effects(game, effects)
    db.session.commit()
    hub.broadcast(code, 'catch_denied', {'hunter_id': hunter.user_id, 'runner_codename': me.codename})
    return jsonify(success=True, caught=False)

EMERGENCY_MIN = 10               # so long everybody sees who needs help, and where

def emergencies(game):
    """Players who pressed the emergency button in the last minutes, with the spot where they are now."""
    since = datetime.utcnow() - timedelta(minutes=EMERGENCY_MIN)
    return [{'user_id': p.user_id, 'codename': p.codename or p.user.username, 'at': utc_iso(p.emergency_at),
             'lat': p.last_lat, 'lon': p.last_lon} for p in game.players if p.emergency_at and p.emergency_at > since]

@app.route('/api/game/<code>/emergency', methods=['POST'])
@login_required
def api_emergency(code):
    """Noodknop â€” broadcasts exact location to all players."""
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    me.emergency_at = datetime.utcnow(); db.session.commit()
    for e in emergencies(game):
        if e['user_id'] == me.user_id:
            hub.broadcast(code, 'emergency', e)
            notify_zone_push(game, f'nood-{me.user_id}', f"NOOD: {e['codename']} heeft hulp nodig! Open het spel om de plek te zien.")
    return jsonify(success=True)

@app.route('/api/game/<code>/end', methods=['POST'])
@login_required
def api_end_game(code):
    game = Game.query.filter_by(code=code).first_or_404()
    if game.creator_id != current_user.id and not current_user.is_admin:
        return jsonify(error='Geen rechten'), 403
    finish_game(game, 'manual')
    return jsonify(success=True)

@app.route('/api/game/<code>/chat', methods=['POST'])
@login_required
def api_chat(code):
    game = Game.query.filter_by(code=code).first_or_404()
    if ensure_game_finished_if_needed(game):
        return jsonify(error='Spel afgelopen', status='finished'), 410
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    d = request.get_json()
    msg_text = (d.get('message') or '').strip()[:500]
    if not msg_text: return jsonify(error='Leeg bericht'), 400
    team_req = d.get('team', 'team')  # 'team', 'all', or 'proxy'
    if team_req == 'all':
        team = 'all'
    elif team_req == 'proxy':
        team = 'proxy'
    else:
        team = me.role  # default: own team only
    msg  = ChatMessage(game_id=game.id, user_id=current_user.id,
                       team=team, message=msg_text)
    db.session.add(msg); db.session.commit()
    chat_data = {
        'team': team,
        'username': current_user.username,
        'codename': me.codename or current_user.username,
        'display_name': current_user.username if team not in ('all', 'proxy') else (me.codename or current_user.username),
        'message': msg_text,
        'time': msg.created_at.strftime('%H:%M'),
        'user_id': current_user.id,
    }
    hub.broadcast(code, 'chat', chat_data, only=None if team in ('all', 'proxy') else
                  {p.user_id for p in game.players if p.role == team})
    return jsonify(success=True, msg=chat_data)


@app.route('/api/game/<code>/chat_history')
@login_required
def api_chat_history(code):
    game = Game.query.filter_by(code=code).first_or_404()
    ensure_game_finished_if_needed(game)
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    mode = request.args.get('mode', 'team')
    team_filter = 'all' if mode == 'all' else 'proxy' if mode == 'proxy' else me.role
    msgs = (ChatMessage.query.filter_by(game_id=game.id, team=team_filter)
            .order_by(ChatMessage.created_at.asc()).limit(100).all())
    items = []
    for m in msgs:
        gp = GamePlayer.query.filter_by(game_id=game.id, user_id=m.user_id).first()
        codename = gp.codename if gp and gp.codename else m.author.username
        display_name = m.author.username if m.team not in ('all', 'proxy') else codename
        items.append({
        'username': m.author.username,
        'codename': codename,
        'display_name': display_name,
        'message': m.message,
        'time': m.created_at.strftime('%H:%M'),
        'user_id': m.user_id,
        'team': m.team,
        })
    return jsonify(items)

# â”€â”€ Posts â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/game/<code>/post', methods=['POST'])
@login_required
def create_post(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    caption      = request.form.get('caption', '').strip()
    lat          = request.form.get('lat')
    lon          = request.form.get('lon')
    share_loc    = request.form.get('share_location') == '1'
    mission_id   = request.form.get('mission_id', type=int)
    if mission_id is not None:
        if game.status != 'active' or me.is_caught or not any(m['id'] == mission_id for m in photo_missions_for_game(game, me.role)):
            return jsonify(error='Deze foto-opdracht is niet beschikbaar.'), 400
        if not request.files.get('image') or not request.files['image'].filename:
            return jsonify(error='Voeg een foto toe voor de opdracht.'), 400
        if photo_task_status(game, current_user.id, mission_id) != 'open':
            return jsonify(error='Deze opdracht is al ingestuurd of voltooid.'), 409
    filename = None
    if 'image' in request.files:
        f2 = request.files['image']
        if f2 and f2.filename:
            if not allowed_file(f2.filename):
                return jsonify(error='Alleen jpg, png of webp fotoâ€™s zijn toegestaan.'), 400
            if upload_too_large(f2):
                return jsonify(error='Foto is te groot. Maximaal 6 MB.'), 400
            try:
                filename = save_image(f2, app.config['UPLOAD_FOLDER'])
            except Exception as e:
                app.logger.exception(f"Post image upload failed: {e}")
                return jsonify(error='Foto kon niet worden verwerkt. Probeer een jpg/png/webp.'), 400
    audio_filename = None
    if 'audio' in request.files:
        f3 = request.files['audio']
        if f3 and f3.filename:
            try:
                audio_filename = save_audio(f3, AUDIO_FOLDER)
            except ValueError:
                return jsonify(error='Geluidsfragment kon niet worden opgeslagen (max 10 MB, webm/ogg/mp3/m4a/wav).'), 400
            except Exception as e:
                app.logger.exception(f"Post audio upload failed: {e}")
                return jsonify(error='Geluidsfragment kon niet worden verwerkt.'), 400
    if not filename and not audio_filename and not caption:
        return jsonify(error='Voeg een foto, geluidsfragment of tekst toe.'), 400
    post = Post(
        game_id=game.id, user_id=current_user.id,
        caption=caption or None, image_filename=filename,
        audio_filename=audio_filename,
        lat=float(lat) if lat else None, lon=float(lon) if lon else None,
        share_location=share_loc, mission_id=mission_id,
        approved=None,
    )
    db.session.add(post); db.session.commit()
    hub.broadcast(code, 'new_post', {'id': post.id, 'user_id': current_user.id})
    return jsonify(success=True, post=serialize_post(post, current_user.id))

@app.route('/api/game/<code>/posts')
@login_required
def api_posts(code):
    game  = Game.query.filter_by(code=code).first_or_404()
    if not current_user.is_admin and not GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first():
        return jsonify(error='Niet in spel'), 403
    posts = (Post.query.filter_by(game_id=game.id)
             .order_by(Post.created_at.desc())
             .all())
    return jsonify([serialize_post(p, current_user.id) for p in posts])

@app.route('/api/game/<code>/photo_missions')
@login_required
def api_photo_missions(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me:
        return jsonify(error='Niet in spel'), 403
    return jsonify([dict(m, status=photo_task_status(game, me.user_id, m['id']))
                    for m in photo_missions_for_game(game, me.role)])


@app.route('/post/<int:pid>/like',   methods=['POST'])
@login_required
def like_post(pid):
    post = Post.query.get_or_404(pid)
    if not current_user.is_admin and not GamePlayer.query.filter_by(game_id=post.game_id, user_id=current_user.id).first():
        return jsonify(error='Niet in spel'), 403
    ex   = PostLike.query.filter_by(post_id=pid, user_id=current_user.id).first()
    if ex:
        db.session.delete(ex); post.likes = max(0, post.likes - 1); liked = False
    else:
        db.session.add(PostLike(post_id=pid, user_id=current_user.id))
        post.likes += 1; liked = True
    db.session.commit(); return jsonify(likes=post.likes, liked=liked)

@app.route('/post/<int:pid>/delete', methods=['POST'])
@login_required
def delete_post(pid):
    post = Post.query.get_or_404(pid)
    if post.user_id != current_user.id and not current_user.is_admin:
        return jsonify(error='Geen rechten'), 403
    if post.mission_id and (post.points_awarded or 0) > 0:
        key = _photo_award_key(post.game_id, post.user_id, post.mission_id)
        if SiteSetting.get(key) is None:
            db.session.add(SiteSetting(key=key, value=str(post.points_awarded)))
    if post.image_filename:
        try: os.remove(os.path.join(app.config['UPLOAD_FOLDER'], post.image_filename))
        except: pass
    db.session.delete(post); db.session.commit(); return jsonify(success=True)

@app.route('/post/<int:pid>/approve', methods=['POST'])
@login_required
def approve_post(pid):
    post = Post.query.get_or_404(pid)
    if not current_user.is_admin and not (post.mission_id and post.game and post.game.creator_id == current_user.id):
        return jsonify(error='Geen rechten'), 403
    d = request.get_json(silent=True) or {}
    approved = d.get('approved', True)
    if not isinstance(approved, bool):
        return jsonify(error='Ongeldige beoordeling'), 400
    if post.mission_id and (post.points_awarded or 0) > 0:
        if not approved:
            return jsonify(error='De punten voor deze opdracht zijn al toegekend.'), 409
        return jsonify(success=True, points=post.points_awarded)
    if approved and post.mission_id:
        m = PHOTO_MISSION_BY_ID.get(post.mission_id)
        gp = GamePlayer.query.filter_by(game_id=post.game_id, user_id=post.user_id).first()
        if not m or not gp or not post.image_filename or not post.game or m['role'] not in ('both', gp.role):
            return jsonify(error='Geen geldige foto-opdracht.'), 400
        key = _photo_award_key(post.game_id, post.user_id, post.mission_id)
        if SiteSetting.get(key) is not None or Post.query.filter(
                Post.game_id == post.game_id, Post.user_id == post.user_id,
                Post.mission_id == post.mission_id, Post.id != post.id, Post.points_awarded > 0).first():
            return jsonify(error='Deze opdracht heeft al punten opgeleverd.'), 409
        pts = m['pts'] * post.game.multiplier_for(gp.role)
        db.session.add(SiteSetting(key=key, value=str(pts)))
        gp.points += pts
        post.points_awarded = pts
        post.author.total_points += pts
    post.approved = approved
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error='Deze opdracht is al beoordeeld.'), 409
    if post.mission_id and post.game:
        hub.broadcast(post.game.code, 'photo_review', {'id': post.id})
    return jsonify(success=True, points=post.points_awarded or 0)


# â”€â”€ QR code â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/qr/<code>.png')
def qr_image(code):
    fname = f"qr_{code}.png"
    fpath = os.path.join(os.path.dirname(__file__), 'static', 'qr', fname)
    if not os.path.exists(fpath):
        game = Game.query.filter_by(code=code).first_or_404()
        generate_qr(game.code, app.config['BASE_URL'])
    return send_from_directory(os.path.join(os.path.dirname(__file__), 'static', 'qr'), fname)



@app.route('/api/game/<code>/guess_name', methods=['POST'])
@login_required
def api_guess_name(code):
    """Hunter/Runner guesses real name of opponent. +3 correct, -10 wrong."""
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    d = request.get_json()
    target_player_id = d.get('target_player_id')  # the player whose name we're guessing
    guessed_username  = (d.get('guessed_username') or '').strip()
    # Find target player (must be opposite role, min 2 of their role)
    target_gp = GamePlayer.query.filter_by(game_id=game.id, user_id=target_player_id).first()
    if not target_gp: return jsonify(error='Speler niet gevonden'), 404
    if target_gp.role == me.role: return jsonify(error='Alleen tegenstanders raden'), 400
    # Check min 2 of that role
    role_count = GamePlayer.query.filter_by(game_id=game.id, role=target_gp.role).count()
    if role_count < 2: return jsonify(error='Minimaal 2 spelers van die rol vereist'), 400
    # Check not already revealed
    if target_gp.real_name_revealed:
        return jsonify(error='Naam al onthuld'), 400
    correct = target_gp.user.username.lower() == guessed_username.lower()
    pts = 3 if correct else -10
    me.points += pts
    current_user.total_points += pts
    if correct:
        target_gp.real_name_revealed = True
        hub.broadcast(code, 'name_revealed', {
            'guesser_codename': me.codename,
            'target_codename': target_gp.codename,
            'real_name': target_gp.user.username,
            'pts': pts,
        })
    log_activity('guess_name', f'{"correct" if correct else "wrong"}: {guessed_username}')
    db.session.commit()
    return jsonify(success=True, correct=correct, pts=pts,
                   real_name=target_gp.user.username if correct else None)


@app.route('/badges')
@login_required
def badges():
    """Show all badges â€” earned and locked."""
    earned = {b.badge_type: b for b in Badge.query.filter_by(user_id=current_user.id).all()}
    return render_template('badges.html', badge_defs=BADGE_DEFS, earned=earned,
                           user=current_user)

@app.route('/api/badges/check', methods=['POST'])
@login_required
def api_check_badges():
    """Check and award badges for current user. Called after game events."""
    new_badges = check_badges_after_game(current_user.id, None)
    result = [{'type': b, **BADGE_DEFS.get(b, {})} for b in new_badges]
    return jsonify(new_badges=result)

@app.route('/api/game/<code>/end_summary')
@login_required
def api_end_summary(code):
    """Get end-of-game summary with new badges for current user."""
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    end_result = get_game_end_result(game)
    no_points = bool(end_result.get('no_points'))
    new_badges = [] if no_points else check_badges_after_game(current_user.id, game.id)
    targets_used = Target.query.filter_by(game_id=game.id, hunter_id=current_user.id).count()
    targeted_count = Target.query.filter_by(game_id=game.id, runner_id=current_user.id).count()
    offline_used = max(0, int(game.offline_uses or 0) - int(me.offline_uses_left or 0))
    return jsonify(
        points=0 if no_points else round(me.points, 2),
        distance=round(me.distance),
        role=me.role,
        is_caught=me.is_caught,
        winner_role=end_result.get('winner_role'),
        end_reason=end_result.get('reason'),
        end_message=end_result.get('message'),
        no_points=no_points,
        offline_used=offline_used,
        targets_used=targets_used,
        targeted_count=targeted_count,
        new_badges=[{'type': b, **BADGE_DEFS.get(b, {})} for b in new_badges],
    )


@app.route('/api/game/<code>/leave', methods=['POST'])
@login_required
def api_leave_game(code):
    """Player leaves the game. If game becomes invalid (no hunters or no runners), stop it."""
    game = Game.query.filter_by(code=code).first_or_404()
    me   = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me: return jsonify(error='Niet in spel'), 403
    if game.status == 'finished':
        if current_user.is_guest: logout_user()
        return jsonify(success=True, redirect=url_for('dashboard'), status='finished')
    if game.status == 'lobby':
        # In lobby: just remove the player
        db.session.delete(me); db.session.commit()
        hub.broadcast(code, 'player_left', {'user_id': current_user.id, 'username': current_user.username})
        if current_user.is_guest: logout_user()
        return jsonify(success=True, redirect=url_for('dashboard'))
    # During game: mark as left, check if game can continue
    me.is_caught = True  # treat as out
    db.session.commit()
    # Check remaining active players
    active_hunters = GamePlayer.query.filter_by(game_id=game.id, role='hunter', is_caught=False).count()
    active_runners = GamePlayer.query.filter_by(game_id=game.id, role='runner', is_caught=False).count()
    promoted = None
    if active_hunters == 0 and active_runners >= 2:
        promoted = (GamePlayer.query
                    .filter_by(game_id=game.id, role='runner', is_caught=False)
                    .order_by(GamePlayer.joined_at.asc())
                    .first())
        if promoted:
            old_codename = promoted.codename or promoted.user.username
            promoted.role = 'hunter'
            promoted.max_lives = role_lives(game, 'hunter')
            promoted.lives_left = min(promoted.max_lives, max(1, lives_remaining(promoted)))
            promoted.codename = assign_codename('hunter', game.id)
            promoted.is_offline = False
            promoted.offline_since = None
            promoted.is_paused = False
            promoted.paused_since = None
            promoted.pause_reason = None
            promoted.target_used_at = None
            promoted.target_uses_on = '{}'
            Target.query.filter_by(game_id=game.id, runner_id=promoted.user_id,
                                   is_active=True).update({'is_active': False})
            db.session.commit()
            active_hunters = GamePlayer.query.filter_by(game_id=game.id, role='hunter', is_caught=False).count()
            active_runners = GamePlayer.query.filter_by(game_id=game.id, role='runner', is_caught=False).count()
            hub.broadcast(code, 'runner_promoted', {
                'left_user_id': current_user.id,
                'left_username': current_user.username,
                'promoted_user_id': promoted.user_id,
                'promoted_username': promoted.user.username,
                'old_codename': old_codename,
                'new_codename': promoted.codename,
                'remaining_hunters': active_hunters,
                'remaining_runners': active_runners,
            })

    if active_hunters == 0 or active_runners == 0:
        # Game can no longer continue
        finish_game(game, 'player_left')
        end_result = get_game_end_result(game)
        if current_user.is_guest: logout_user()
        return jsonify(
            success=True,
            game_ended=True,
            status='finished',
            redirect=url_for('dashboard'),
            end_reason=end_result.get('reason'),
            end_message=end_result.get('message'),
            winner_role=end_result.get('winner_role'),
            no_points=bool(end_result.get('no_points')),
        )
    else:
        hub.broadcast(code, 'player_left', {
            'user_id': current_user.id,
            'username': current_user.username,
            'codename': me.codename,
            'promoted_user_id': promoted.user_id if promoted else None,
            'promoted_codename': promoted.codename if promoted else None,
            'remaining_hunters': active_hunters,
            'remaining_runners': active_runners,
        })
    if current_user.is_guest: logout_user()
    return jsonify(success=True, redirect=url_for('dashboard'))

# â”€â”€ Reports â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/report', methods=['GET', 'POST'])
@login_required
def report():
    if request.method == 'POST':
        rtype = request.form.get('type', 'bug')
        title = request.form.get('title', '').strip()
        desc  = request.form.get('description', '').strip()
        code  = request.form.get('game_code', '').strip().upper() or None
        if not title or not desc:
            flash('Titel en beschrijving zijn verplicht.', 'danger')
        else:
            r = Report(user_id=current_user.id, type=rtype, title=title,
                       description=desc, game_code=code)
            db.session.add(r)
            log_activity('report_submitted', f'{rtype}: {title}')
            db.session.commit()
            flash('Melding ingediend! Bedankt voor je feedback.', 'success')
            return redirect(url_for('dashboard'))
    return render_template('report.html')

@app.route('/admin/reports')
@login_required
@admin_required
def admin_reports():
    reports = Report.query.order_by(Report.created_at.desc()).all()
    return render_template('admin_reports.html', reports=reports)

@app.route('/admin/photos')
@login_required
@admin_required
def admin_photos():
    status = request.args.get('status', 'pending')
    q = Post.query.filter(db.or_(Post.image_filename.isnot(None),
                                  Post.audio_filename.isnot(None))).order_by(Post.created_at.desc())
    if status == 'pending':
        q = q.filter(Post.approved.is_(None))
    elif status == 'approved':
        q = q.filter(Post.approved.is_(True))
    elif status == 'rejected':
        q = q.filter(Post.approved.is_(False))
    photos = q.limit(300).all()
    return render_template('admin_photos.html', photos=photos, status=status, photo_mission_by_id=PHOTO_MISSION_BY_ID)

@app.route('/admin/reports/<int:rid>/update', methods=['POST'])
@login_required
@admin_required
def admin_report_update(rid):
    r = Report.query.get_or_404(rid)
    d = request.get_json()
    if 'status' in d:  r.status     = d['status']
    if 'note' in d:    r.admin_note = d['note']
    if d.get('status') in ('resolved', 'closed'):
        r.resolved_at = datetime.utcnow()
    db.session.commit()
    return jsonify(success=True)

# â”€â”€ Activity log â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/admin/log')
@login_required
@admin_required
def admin_log():
    page     = request.args.get('page', 1, type=int)
    flagged  = request.args.get('flagged', '')
    q        = ActivityLog.query.order_by(ActivityLog.created_at.desc())
    if flagged: q = q.filter_by(flag=True)
    logs     = q.limit(200).all()
    return render_template('admin_log.html', logs=logs, flagged=flagged)

@app.route('/admin/log/<int:lid>/flag', methods=['POST'])
@login_required
@admin_required
def admin_log_flag(lid):
    entry = ActivityLog.query.get_or_404(lid)
    entry.flag = not entry.flag
    db.session.commit()
    return jsonify(success=True, flag=entry.flag)

@app.route('/admin/user/<int:uid>/ban', methods=['POST'])
@login_required
@admin_required
def admin_ban_user(uid):
    user = User.query.get_or_404(uid)
    if user.is_owner: return jsonify(error='Owner kan niet gebanned worden'), 403
    d = request.get_json()
    pts_penalty = d.get('points_penalty', 0)
    if pts_penalty:
        user.total_points = max(0, user.total_points - pts_penalty)
    user.email_verified = False  # revoke access
    log_activity('user_banned', f'penalty:{pts_penalty}', user_id=uid, flag=True)
    db.session.commit()
    return jsonify(success=True)

# â”€â”€ Changelog â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/changelog')
def changelog():
    entries = Changelog.query.filter_by(published=True).order_by(Changelog.created_at.desc()).all()
    return render_template('changelog.html', entries=entries)

@app.route('/admin/changelog', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_changelog():
    if request.method == 'POST':
        f = request.form
        entry = Changelog(
            version   = f.get('version', '').strip(),
            title     = f.get('title', '').strip(),
            body      = f.get('body', '').strip(),
            type      = f.get('type', 'update'),
            published = f.get('published') == 'on',
        )
        db.session.add(entry); db.session.commit()
        flash('Changelog entry toegevoegd!', 'success')
        return redirect(url_for('admin_changelog'))
    entries = Changelog.query.order_by(Changelog.created_at.desc()).all()
    return render_template('admin_changelog.html', entries=entries)

@app.route('/admin/changelog/<int:cid>/delete', methods=['POST'])
@login_required
@admin_required
def admin_changelog_delete(cid):
    db.session.delete(Changelog.query.get_or_404(cid))
    db.session.commit()
    return jsonify(success=True)

# Admin TODO overview
TODO_KEY = 'admin_todos_v1'

def default_admin_todos():
    rows = [
        (0, 'Test', 'GPS toestemming al in lobby controleren op mobiel', 'Live testen op iPhone/Android met nieuwe speler die toestemming weigert of wegklikt.'),
        (0, 'Test', 'Offline knop: runner kan niet zelf uitzetten', 'Live testen met runner + hunter en controleren dat beide countdowns goed lopen.'),
        (0, 'Test', 'Target countdown blijft zichtbaar en rustig', 'Runner ziet een vast rood targetscherm met live timer; hunters zien linksboven de targettimer zonder flikkeren.'),
        (0, 'Test', 'Automatisch spel stoppen of hunter wisselen bij Spel verlaten', 'Test: 1 runner/1 hunter, 2 runners/1 hunter, en verlaten via menu.'),
        (0, 'Test', 'Hunter ziet runners alleen per ingestelde interval', 'Live testen: bij 3 minuten mag runner-marker niet live meeschuiven. Alleen Live tracking mag live zijn.'),
        (0, 'Test', 'Eigen GPS blijft live zonder handmatige refresh', 'Dashboard gebruikt watchPosition plus fallback GPS-poll als mobiel even stopt met updates geven.'),
        (0, 'Test', 'Offline voorbij stuurt laatste locatie direct door', 'Als offline tijd afloopt moet hunter meteen een actuele runnerlocatie krijgen.'),
        (0, 'Test', 'Eindscherm bij tijd voorbij', 'Runners moeten groen gewonnen-scherm zien; hunters rood verloren-scherm. Na 10 minuten automatisch terug naar dashboard.'),
        (0, 'Test', 'Runner kaart zichtbaar tijdens voorsprong', 'Runner moet tijdens voorsprong de kaart en speelveldgrens kunnen zien.'),
        (0, 'Test', 'Verboden zone/speelveld waarschuwing', 'Buiten speelveld moet direct een waarschuwing geven en in admin log komen.'),
        (1, 'Open', 'Speelveld workflow herstellen/uitbreiden', 'Eerst buitenrand tekenen. Alles erbuiten is geen speelveld. Daarna verboden plekken toevoegen.'),
        (1, 'Test', 'Persoonlijk speelveld opslaan en laden', 'Maak een speelveld met eigen naam, sla op in profiel en laad het opnieuw via Mijn speelveld kiezen.'),
        (1, 'Open', 'Kruisende speelveldlijnen blokkeren', 'Nieuwe lijnen mogen bestaande lijnen niet kruisen.'),
        (1, 'Open', 'Verboden zones inkleuren met rondje', 'Maker kiest brush-grootte en klikt binnen speelveld om verboden locaties te tekenen.'),
        (1, 'Open', 'Speelveld hoeken visueel afronden', 'Polygon is nu puntig. Gewenst: afgeronde/smoother hoeken.'),
        (1, 'Open', 'Lootboxes vermijden op wegen en water', 'Vereist kaart/OSM-laag of externe geo-data.'),
        (2, 'Open', 'Tripwire op specifieke dropbox plaatsen', 'UX maken om dropbox te kiezen en tripwire zichtbaar/actief te maken.'),
        (2, 'Open', 'Laser detectie als duidelijke kaartactie', 'Plaatsing, detectiefeedback en teammelding afmaken/testen.'),
        (2, 'Open', 'Landmijn UX verbeteren', 'Duidelijke kaartknop, radius-feedback en ontmantelen in UI.'),
        (2, 'Open', 'Hacker onderschept chat/info als aparte actie', 'Keuzes zoals chat onderscheppen, locatiehint of cooldown-overzicht.'),
        (2, 'Open', 'Glitch effect zichtbaar maken op kaart', 'Spelers moeten zien wat glitch doet en wanneer het stopt.'),
        (2, 'Open', 'Echo als snelle kaartknop met cooldownstatus', 'Cooldown en uitleg prominenter op kaart.'),
        (2, 'Test', 'Lootbox openen op 10 meter', 'Claimafstand is 10 meter. Test op mobiel of te ver weg netjes fout geeft.'),
        (2, 'Test', 'Lootbox puntenbalans', 'Beloningen zijn verlaagd zodat dropboxes geen kilometers aan punten opleveren.'),
        (2, 'Test', 'Lootbox badges', 'Badges: Eerste Dropbox, Verzamelaar en Zeldzame Vondst.'),
        (2, 'Test', 'Powerknop status op kaart', 'Speciale powerknop is groen als hij klaar is en grijs met countdown tijdens cooldown.'),
        (2, 'Test', 'Tripwire alleen bij dropbox', 'Saboteur moet binnen 10 meter van een dropbox staan om tripwire te plaatsen.'),
        (2, 'Test', 'Zware powers langere cooldown', 'Hack, landmijn, laser, tripwire en glitch hebben langere minimum cooldown.'),
        (3, 'Later', 'Operation Dead Drop', 'Spionnen zoeken geheime documenten en extractiepunt. Hunters plaatsen lasers vooraf.'),
        (3, 'Later', 'Safe Zones', 'Veilige zones waar runners kort kunnen schuilen.'),
        (3, 'Later', 'Mystery Drops', 'Lootboxes met onbekend effect.'),
        (3, 'Later', 'Missiekaarten', 'Korte buitenopdrachten tijdens het spel.'),
        (3, 'Later', 'Ouder/Admin Live View', 'Aparte meekijkkaart zonder spelvoordeel.'),
    ]
    return [{
        'id': f'todo-{i+1}', 'prio': prio, 'status': status, 'title': title,
        'body': body, 'done': False, 'created_at': datetime.utcnow().strftime('%Y-%m-%d %H:%M')
    } for i, (prio, status, title, body) in enumerate(rows)]

def get_admin_todos():
    raw = SiteSetting.get(TODO_KEY, '')
    if raw:
        try:
            items = json.loads(raw)
            if isinstance(items, list):
                existing_titles = {i.get('title') for i in items}
                changed = False
                for item in default_admin_todos():
                    if item.get('title') not in existing_titles:
                        items.append(item)
                        changed = True
                if changed:
                    SiteSetting.set(TODO_KEY, json.dumps(items))
                    db.session.commit()
                return items
        except Exception:
            pass
    items = default_admin_todos()
    SiteSetting.set(TODO_KEY, json.dumps(items))
    db.session.commit()
    return items

def save_admin_todos(items):
    SiteSetting.set(TODO_KEY, json.dumps(items))
    db.session.commit()

@app.route('/admin/todo')
@login_required
@admin_required
def admin_todo():
    open_reports  = Report.query.filter_by(status='open').count()
    flagged_logs  = ActivityLog.query.filter_by(flag=True).count()
    pending_news  = NewsArticle.query.filter_by(status='pending').count()
    todos = sorted(get_admin_todos(), key=lambda x: (bool(x.get('done')), int(x.get('prio', 3)), x.get('created_at', '')))
    grouped_todos = {prio: [t for t in todos if int(t.get('prio', 3)) == prio] for prio in range(6)}
    p0_open_items = [t for t in grouped_todos[0] if not t.get('done')]
    p0_clipboard = '\n'.join(
        f"- {t.get('title', '')}: {t.get('body', '')}".rstrip(': ')
        for t in p0_open_items
    )
    return render_template('admin_todo.html', open_reports=open_reports,
                           flagged_logs=flagged_logs, pending_news=pending_news,
                           todos=todos, grouped_todos=grouped_todos,
                           p0_open=len(p0_open_items), p0_clipboard=p0_clipboard)

@app.route('/admin/todo/add', methods=['POST'])
@login_required
@admin_required
def admin_todo_add():
    items = get_admin_todos()
    title = request.form.get('title', '').strip()
    if not title:
        flash('TODO titel is verplicht.', 'danger')
        return redirect(url_for('admin_todo'))
    try:
        prio = max(0, min(5, int(request.form.get('prio', 3))))
    except ValueError:
        prio = 3
    items.append({
        'id': f'todo-{int(time.time() * 1000)}-{random.randint(100,999)}',
        'prio': prio,
        'status': request.form.get('status', 'Open'),
        'title': title,
        'body': request.form.get('body', '').strip(),
        'done': False,
        'created_at': datetime.utcnow().strftime('%Y-%m-%d %H:%M'),
    })
    save_admin_todos(items)
    flash('TODO toegevoegd.', 'success')
    return redirect(url_for('admin_todo'))

@app.route('/admin/todo/<todo_id>/update', methods=['POST'])
@login_required
@admin_required
def admin_todo_update(todo_id):
    items = get_admin_todos()
    for item in items:
        if item.get('id') == todo_id:
            if 'toggle_done' in request.form:
                item['done'] = not bool(item.get('done'))
            if 'prio' in request.form:
                item['prio'] = max(0, min(5, int(request.form.get('prio') or item.get('prio', 3))))
            if 'status' in request.form:
                item['status'] = request.form.get('status') or item.get('status', 'Open')
            if request.form.get('title', '').strip():
                item['title'] = request.form.get('title').strip()
            if 'body' in request.form:
                item['body'] = request.form.get('body', '').strip()
            break
    save_admin_todos(items)
    return redirect(url_for('admin_todo'))

@app.route('/admin/todo/<todo_id>/delete', methods=['POST'])
@login_required
@admin_required
def admin_todo_delete(todo_id):
    save_admin_todos([i for i in get_admin_todos() if i.get('id') != todo_id])
    return redirect(url_for('admin_todo'))

# â”€â”€ News â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/news')
def news():
    if current_user.is_authenticated and current_user.is_admin:
        articles = NewsArticle.query.order_by(NewsArticle.created_at.desc()).all()
    else:
        articles = NewsArticle.query.filter_by(status='approved').order_by(
            NewsArticle.created_at.desc()).all()
    return render_template('news.html', articles=articles)

@app.route('/news/submit', methods=['GET', 'POST'])
@login_required
def news_submit():
    if request.method == 'POST':
        title   = request.form.get('title',   '').strip()
        content = request.form.get('content', '').strip()
        consent = request.form.get('photo_consent') == 'on'
        if not title or not content:
            flash('Titel en inhoud zijn verplicht.', 'danger')
            return redirect(url_for('news_submit'))
        filename = None
        if 'image' in request.files:
            f2 = request.files['image']
            if f2 and f2.filename and allowed_file(f2.filename):
                if not consent:
                    flash('Geef toestemming voor de afbeelding.', 'danger')
                    return redirect(url_for('news_submit'))
                filename = save_image(f2, app.config['UPLOAD_FOLDER'])
        article = NewsArticle(
            user_id=current_user.id, title=title, content=content,
            image_filename=filename, photo_consent=consent,
            status='approved' if current_user.is_admin else 'pending',
        )
        db.session.add(article); db.session.commit()
        hub.broadcast('__news__', 'new_article',
                      {'id': article.id, 'title': title, 'username': current_user.username})
        flash('Gepubliceerd!' if current_user.is_admin else 'Ingediend â€” wacht op goedkeuring.',
              'success' if current_user.is_admin else 'info')
        return redirect(url_for('news'))
    return render_template('news_submit.html')

@app.route('/news/<int:aid>/approve', methods=['POST'])
@login_required
@admin_required
def news_approve(aid):
    a = NewsArticle.query.get_or_404(aid)
    a.status = 'approved'; a.approved_by = current_user.id; a.approved_at = datetime.utcnow()
    db.session.commit()
    hub.broadcast('__news__', 'article_approved', {'id': a.id})
    return jsonify(success=True)

@app.route('/news/<int:aid>/reject', methods=['POST'])
@login_required
@admin_required
def news_reject(aid):
    a = NewsArticle.query.get_or_404(aid)
    a.status = 'rejected'; db.session.commit(); return jsonify(success=True)

@app.route('/news/<int:aid>/delete', methods=['POST'])
@login_required
def news_delete(aid):
    a = NewsArticle.query.get_or_404(aid)
    if a.user_id != current_user.id and not current_user.is_admin:
        return jsonify(error='Geen rechten'), 403
    if a.image_filename:
        try: os.remove(os.path.join(app.config['UPLOAD_FOLDER'], a.image_filename))
        except: pass
    db.session.delete(a); db.session.commit(); return jsonify(success=True)

@app.route('/news/<int:aid>/like', methods=['POST'])
@login_required
def news_like(aid):
    a  = NewsArticle.query.get_or_404(aid)
    ex = NewsLike.query.filter_by(article_id=aid, user_id=current_user.id).first()
    if ex:
        db.session.delete(ex); a.likes = max(0, a.likes - 1); liked = False
    else:
        db.session.add(NewsLike(article_id=aid, user_id=current_user.id))
        a.likes += 1; liked = True
    db.session.commit(); return jsonify(likes=a.likes, liked=liked)

# â”€â”€ Admin â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/admin')
@login_required
@admin_required
def admin():
    users    = User.query.filter(User.is_bot.isnot(True)).order_by(User.created_at.desc()).all()
    games    = Game.query.order_by(Game.created_at.desc()).all()
    settings = {s.key: s.value for s in SiteSetting.query.all()}
    catalog_games = GameCatalog.query.order_by(GameCatalog.sort_order, GameCatalog.name).all()
    tab = request.args.get('tab') if request.args.get('tab') in ('news', 'catalog', 'users', 'games') else 'news'
    return render_template('admin.html', users=users, games=games, settings=settings,
                           catalog_games=catalog_games, active_tab=tab)

@app.route('/admin/settings', methods=['POST'])
@login_required
@admin_required
def admin_settings():
    """Settings shared by every theme (name, tagline, difficulty pictures). Colours, fonts, logo and
    background are per theme and live on Admin > Thema's & geluiden."""
    for key in ['site_name', 'site_tagline']:
        val = request.form.get(key, '').strip()
        if val: SiteSetting.set(key, val)
    for field in ('diff_easy_img', 'diff_medium_img', 'diff_hard_img', 'diff_custom_img'):
        if field in request.files:
            f2 = request.files[field]
            if f2 and f2.filename and allowed_file(f2.filename):
                SiteSetting.set(field, save_image(f2, app.config['BG_FOLDER'], (900, 600)))
        if request.form.get('clear_' + field):
            SiteSetting.set(field, '')
    flash('Instellingen opgeslagen!', 'success')
    return redirect(url_for('admin_sounds', theme=request.form.get('theme') or None))

@app.route('/admin/catalog/<int:cid>/edit', methods=['POST'])
@login_required
@admin_required
def admin_catalog_edit(cid):
    catalog_game = GameCatalog.query.get_or_404(cid)
    catalog_game.name = request.form.get('name', '').strip() or catalog_game.name
    catalog_game.tagline = request.form.get('tagline', '').strip()
    catalog_game.description = request.form.get('description', '').strip()
    catalog_game.icon = request.form.get('icon', '').strip() or 'fa-gamepad'
    catalog_game.color = request.form.get('color', '').strip() or '#e11d48'
    try:
        catalog_game.sort_order = int(request.form.get('sort_order', catalog_game.sort_order) or 0)
    except ValueError:
        pass
    catalog_game.is_active = request.form.get('is_active') == 'on'
    catalog_game.coming_soon = request.form.get('coming_soon') == 'on'
    if request.form.get('clear_logo'):
        catalog_game.logo_file = ''
    if 'logo_file' in request.files:
        f2 = request.files['logo_file']
        if f2 and f2.filename and allowed_file(f2.filename):
            catalog_game.logo_file = save_image(f2, app.config['BG_FOLDER'], (1200, 800))
    db.session.commit()
    flash(f'Speltype "{catalog_game.name}" opgeslagen.', 'success')
    return redirect(url_for('admin') + '#catalog')

@app.route('/admin/user/<int:uid>/edit', methods=['POST'])
@login_required
@admin_required
def admin_edit_user(uid):
    user = User.query.get_or_404(uid)
    if user.is_owner and not current_user.is_owner:
        return jsonify(error='Owner kan niet aangepast worden'), 403
    d = request.get_json()
    if 'username' in d and d['username'].strip(): user.username = d['username'].strip()
    if 'email'    in d: user.email    = d['email'].strip() or None
    if 'is_admin' in d and not user.is_owner: user.is_admin = bool(d['is_admin'])
    if 'password' in d and d['password']: user.set_password(d['password'])
    for field in ('total_points','hunter_wins','runner_wins','total_games','runners_caught'):
        if field in d: setattr(user, field, float(d[field]) if field=='total_points' else int(d[field]))
    db.session.commit(); return jsonify(success=True)

@app.route('/admin/user/<int:uid>/delete', methods=['POST'])
@login_required
@admin_required
def admin_delete_user(uid):
    user = User.query.get_or_404(uid)
    if user.is_owner: return jsonify(error='Owner kan niet verwijderd worden'), 403
    if uid == current_user.id: return jsonify(error='Kan jezelf niet verwijderen'), 400
    db.session.delete(user); db.session.commit(); return jsonify(success=True)

@app.route('/admin/game/<int:gid>/delete', methods=['POST'])
@login_required
@admin_required
def admin_delete_game(gid):
    game = Game.query.get_or_404(gid)
    # Explicit cascade: delete children before game
    GamePlayer.query.filter_by(game_id=gid).delete()
    Target.query.filter_by(game_id=gid).delete()
    Post.query.filter_by(game_id=gid).delete()
    ChatMessage.query.filter_by(game_id=gid).delete()
    db.session.delete(game)
    db.session.commit()
    return jsonify(success=True)

@app.route('/admin/cleanup', methods=['POST'])
@login_required
@admin_required
def admin_cleanup():
    cutoff = datetime.utcnow() - timedelta(hours=24)
    paused_cutoff = datetime.utcnow() - timedelta(days=14)
    old = Game.query.filter(
        db.or_(
            db.and_(Game.status.in_(['finished','lobby']), Game.created_at < cutoff),
            db.and_(Game.status == 'paused', Game.created_at < paused_cutoff),
        )
    ).all()
    n = len(old)
    for g in old: db.session.delete(g)
    db.session.commit(); return jsonify(success=True, deleted=n)

# -- Sound themes: helpers + API ------------------------------------------------
def get_default_sound_theme():
    return SoundTheme.query.filter_by(is_default=True).order_by(SoundTheme.id).first() or SoundTheme.query.order_by(SoundTheme.id).first()


def resolve_sound_theme(value):
    """Accept an existing ID or legacy theme slug; never use an invalid reference."""
    if value is None or value == '':
        return None
    try:
        return db.session.get(SoundTheme, int(value))
    except (ValueError, TypeError):
        return SoundTheme.query.filter_by(slug=str(value).lower().strip()).first()


def get_game_sound_theme(game):
    """An explicitly chosen game theme stays separate from the site default."""
    return resolve_sound_theme(get_game_extras(game).get('sound_theme')) or get_default_sound_theme()


def activate_sound_theme(theme):
    SoundTheme.query.update({SoundTheme.is_default: False})
    theme.is_default = True
    db.session.commit()


@app.after_request
def prevent_stale_theme_pages(response):
    # Dynamic HTML, manifest and sound-theme JSON must never be served from a
    # browser/CDN's previous seasonal selection. Static files retain caching.
    if response.mimetype in ('text/html', 'application/manifest+json') or request.endpoint in (
        'api_sound_theme_default', 'api_sound_theme_game'
    ):
        response.headers['Cache-Control'] = 'private, no-store, max-age=0'
    return response


def sound_theme_payload(theme):
    """Everything the browser needs to play a theme (no secrets, cache-friendly)."""
    if not theme:
        return {'id': 0, 'slug': 'none', 'name': 'Geen', 'skin': 'classic', 'synth': True, 'volume': 80,
                'near_m': 120, 'close_m': 40, 'ambient_min': 45, 'ambient_max': 150, 'events': {}, 'version': '0'}
    events = {}
    for c in theme.clips:
        if c.event in SOUND_EVENT_KEYS:
            events.setdefault(c.event, []).append({
                'id': c.id, 'url': f'/audio/themes/{c.filename}',
                'volume': max(0, min(100, c.volume if c.volume is not None else 100)),
            })
    builtin_events = {}
    if theme_skin(theme) == 'christmas':
        # The score and sound effects live outside the mounted admin upload volume.
        # Versioned paths prevent old MP3s from a previous service worker cache.
        for event in SOUND_EVENT_KEYS:
            if event in ('site_music', 'ambient') and not theme.synth:
                continue
            names = ('ambient', 'ambient_sleigh', 'ambient_footsteps', 'ambient_chimes') if event == 'ambient' else (event,)
            volume = 55 if event == 'site_music' else 42 if event == 'ambient' else 100
            clips = []
            for name in names:
                relative = f'static/sfx/christmas/v2/{name}.mp3'
                if os.path.isfile(os.path.join(app.root_path, relative)):
                    clips.append({'id': 0, 'url': '/' + relative, 'volume': volume})
            if clips:
                builtin_events[event] = clips
                events.setdefault(event, clips)  # Actual custom uploads always win.
    elif theme.slug in SEASONAL_AUDIO:
        for event in SOUND_EVENT_KEYS:
            if event in ('site_music', 'ambient') and not theme.synth:
                continue
            relative = f'static/sfx/seasonal/v1/{theme.slug}/{event}.mp3'
            if season_audio_path(theme.slug, event):
                volume = 55 if event == 'site_music' else 42 if event == 'ambient' else 100
                clips = [{'id': 0, 'url': '/' + relative, 'volume': volume}]
                builtin_events[event] = clips
                events.setdefault(event, clips)
    version = f"{theme.id}-{theme.volume}-{theme.near_m}-{theme.close_m}-" + '.'.join(str(c.id) for c in theme.clips)
    if theme_skin(theme)=='christmas': version+='-winter-fx2'
    elif theme.slug in SEASONAL_AUDIO: version+='-season-v1'
    return {
        'id': theme.id, 'slug': theme.slug, 'name': theme.name, 'skin': theme_skin(theme),
        'synth': bool(theme.synth), 'volume': max(0, min(100, theme.volume if theme.volume is not None else 80)),
        'near_m': theme.near_m or 120, 'close_m': theme.close_m or 40,
        'ambient_min': max(10, theme.ambient_min or 45), 'ambient_max': max(15, theme.ambient_max or 150),
        'events': events, 'builtin_events': builtin_events, 'version': version,
    }

def game_sound_ctx(game):
    from flask import g
    theme = get_game_sound_theme(game)
    g.theme_override = theme      # colours/fonts of this game's theme apply to the page
    zombie = get_game_extras(game).get('game_style') == 'zombie'
    return {'page_skin': theme_skin(theme), 'zombie_mode': zombie,
            'loot_words': loot_theme(game),
            'sound_theme': sound_theme_payload(theme)}

@app.route('/api/sound_theme')
def api_sound_theme_default():
    return jsonify(sound_theme_payload(get_default_sound_theme()))

@app.route('/api/sound_theme/<code>')
@login_required
def api_sound_theme_game(code):
    game = Game.query.filter_by(code=code).first_or_404()
    if not GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first() and not current_user.is_admin:
        return jsonify(error='Niet in spel'), 403
    return jsonify(sound_theme_payload(get_game_sound_theme(game)))

@app.route('/audio/themes/<fn>')
def sound_theme_file(fn):
    resp = send_from_directory(SOUND_FOLDER, fn, conditional=True)
    resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'  # filenames are unique per upload
    return resp

# -- Sound themes: admin portal -------------------------------------------------
def _slugify(text):
    s = ''.join(ch.lower() if ch.isalnum() else '-' for ch in (text or '').strip())
    s = '-'.join(part for part in s.split('-') if part)
    return (s or 'thema')[:40]

def _int_field(form, name, default, lo, hi):
    try:
        return max(lo, min(hi, int(form.get(name, default))))
    except (TypeError, ValueError):
        return default

def save_font(file, theme_id, role):
    """Store an uploaded font. Checks the real file header, not just the extension. Returns (filename, error)."""
    ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
    if ext not in ('woff2', 'woff', 'ttf', 'otf'):
        return None, 'Lettertype moet .woff2, .woff, .ttf of .otf zijn.'
    if upload_too_large(file, max_bytes=3 * 1024 * 1024):
        return None, 'Lettertype is te groot (max 3 MB).'
    head = file.stream.read(4)
    file.stream.seek(0)
    if FONT_MAGIC.get(head) is None:
        return None, 'Dit lijkt geen geldig lettertype-bestand.'
    os.makedirs(FONT_FOLDER, exist_ok=True)
    name = f"{theme_id}_{role}_{int(time.time())}_{random.randint(1000, 9999)}.{ext}"
    file.save(os.path.join(FONT_FOLDER, name))
    return name, None

def _drop_font_if_unused(filename, keep_for=None):
    """Delete an uploaded font file once no theme references it any more."""
    if not filename or not _FONT_FILE_RE.match(filename):
        return
    used = SoundTheme.query.filter(
        ((SoundTheme.font_head_file == filename) | (SoundTheme.font_body_file == filename))
        & (SoundTheme.id != (keep_for or 0))).count()
    if not used:
        try:
            os.remove(os.path.join(FONT_FOLDER, filename))
        except OSError:
            pass

@app.route('/admin/sounds')
@login_required
@admin_required
def admin_sounds():
    themes = SoundTheme.query.order_by(SoundTheme.name).all()
    try:
        selected_id = int(request.args.get('theme') or 0)
    except ValueError:
        selected_id = 0
    selected = next((t for t in themes if t.id == selected_id), None) or get_default_sound_theme()
    from flask import g
    g.theme_override = selected  # Preview only: default is changed by the explicit POST button.
    groups = {}
    for key, group, label, desc, loop in SOUND_EVENTS:
        groups.setdefault(group, []).append({'key': key, 'label': label, 'desc': desc})
    settings = {s.key: s.value for s in SiteSetting.query.filter(~SiteSetting.key.like('txt:%')).all()}
    return render_template('admin_sounds.html', themes=themes, selected=selected, groups=groups,
                           skins=SOUND_SKINS, payload=sound_theme_payload(selected) if selected else None,
                           ui=theme_ui(selected) if selected else None, settings=settings,
                           head_font_groups=HEAD_FONT_GROUPS, body_fonts=BODY_FONTS,
                           klassiek=SoundTheme.query.filter_by(slug='klassiek').first(),
                           selected_skin=theme_skin(selected))

@app.route('/admin/sounds/theme/new', methods=['POST'])
@login_required
@admin_required
def admin_sound_theme_new():
    name = (request.form.get('name') or '').strip()[:80]
    if not name:
        flash('Geef het thema een naam.', 'danger')
        return redirect(url_for('admin_sounds'))
    slug, n = _slugify(name), 2
    while SoundTheme.query.filter_by(slug=slug).first():
        slug = f'{_slugify(name)[:34]}-{n}'; n += 1
    theme = SoundTheme(slug=slug, name=name, description=(request.form.get('description') or '')[:300])
    # A new theme starts as a copy of another one (Klassiek unless chosen otherwise): look, settings and sounds.
    try:
        src_id = int(request.form.get('copy_from') or 0)
    except ValueError:
        src_id = 0
    src = db.session.get(SoundTheme, src_id) if src_id else SoundTheme.query.filter_by(slug='klassiek').first()
    if src:
        for col in ('skin', 'synth', 'volume', 'near_m', 'close_m', 'ambient_min', 'ambient_max', 'accent',
                    'bg_color', 'font_head', 'font_body', 'font_head_file', 'font_body_file', 'radius', 'bg_image', 'bg_overlay', 'logo'):
            setattr(theme, col, getattr(src, col))
    db.session.add(theme); db.session.commit()
    if src:
        import shutil
        for c in src.clips:            # own copy of each file, so deleting a clip here never breaks the original
            ext = c.filename.rsplit('.', 1)[-1]
            new_fn = f"{theme.id}_{c.event}_{int(time.time())}_{random.randint(1000, 9999)}.{ext}"
            try:
                shutil.copyfile(os.path.join(SOUND_FOLDER, os.path.basename(c.filename)), os.path.join(SOUND_FOLDER, new_fn))
            except OSError:
                continue
            db.session.add(SoundClip(theme_id=theme.id, event=c.event, filename=new_fn, label=c.label, volume=c.volume))
        db.session.commit()
    log_activity('sound_theme_new', name, user_id=current_user.id)
    flash(f'Thema "{name}" aangemaakt als kopie van {src.name if src else "een leeg thema"}. Pas het uiterlijk en de geluiden aan.', 'success')
    return redirect(url_for('admin_sounds', theme=theme.id))

@app.route('/admin/sounds/theme/<int:tid>/save', methods=['POST'])
@login_required
@admin_required
def admin_sound_theme_save(tid):
    theme = SoundTheme.query.get_or_404(tid)
    f = request.form
    name = (f.get('name') or '').strip()[:80]
    if name:
        theme.name = name
    theme.description = (f.get('description') or '')[:300]
    if theme.slug == 'kerst':
        theme.skin = 'christmas'
    elif f.get('skin') in dict(SOUND_SKINS):
        theme.skin = f.get('skin')
    theme.synth = f.get('synth') == 'on'
    theme.volume = _int_field(f, 'volume', 80, 0, 100)
    theme.near_m = _int_field(f, 'near_m', 120, 10, 2000)
    theme.close_m = _int_field(f, 'close_m', 40, 5, 1000)
    if theme.close_m >= theme.near_m:
        theme.close_m = max(5, theme.near_m // 3)
    if _HEX_RE.match(f.get('accent', '')):
        theme.accent = f.get('accent').lower()
    if _HEX_RE.match(f.get('bg_color', '')):
        theme.bg_color = f.get('bg_color').lower()
    if f.get('font_head') in HEAD_FONTS:
        theme.font_head = f.get('font_head')
    if f.get('font_body') in BODY_FONTS:
        theme.font_body = f.get('font_body')
    theme.radius = _int_field(f, 'radius', 12, 0, 24)
    theme.bg_overlay = _int_field(f, 'bg_overlay', 82, 30, 95)
    for field, col, size in (('logo', 'logo', (400, 400)), ('bg_image', 'bg_image', (2560, 1440))):
        up = request.files.get(field)
        if up and up.filename:
            if not allowed_file(up.filename):
                flash('Alleen png, jpg of webp afbeeldingen.', 'danger')
            else:
                try:
                    setattr(theme, col, save_image(up, app.config['BG_FOLDER'], size))
                except ValueError as e:
                    flash(f'Afbeelding niet opgeslagen: {e}', 'danger')
        elif f.get('clear_' + field):
            setattr(theme, col, '')
    for field, col, role in (('font_head_upload', 'font_head_file', 'head'), ('font_body_upload', 'font_body_file', 'body')):
        up = request.files.get(field)
        if up and up.filename:
            fn, err = save_font(up, theme.id, role)
            if err:
                flash(err, 'danger')
            else:
                old = getattr(theme, col)
                setattr(theme, col, fn)
                db.session.flush()
                _drop_font_if_unused(old)
        elif f.get('clear_' + field):
            old = getattr(theme, col)
            setattr(theme, col, '')
            db.session.flush()
            _drop_font_if_unused(old)
    theme.ambient_min = _int_field(f, 'ambient_min', 45, 10, 1800)
    theme.ambient_max = _int_field(f, 'ambient_max', 150, 15, 3600)
    if theme.ambient_max < theme.ambient_min:
        theme.ambient_max = theme.ambient_min + 15
    db.session.commit()
    if f.get('activate') == '1':
        activate_sound_theme(theme)
        flash(f'{theme.name} opgeslagen en actief voor de hele site.', 'success')
    else:
        flash('Thema opgeslagen.', 'success')
    return redirect(url_for('admin_sounds', theme=theme.id))

@app.route('/admin/sounds/theme/<int:tid>/default', methods=['POST'])
@login_required
@admin_required
def admin_sound_theme_default(tid):
    theme = SoundTheme.query.get_or_404(tid)
    activate_sound_theme(theme)
    flash(f'"{theme.name}" is nu het standaardthema voor de hele site en voor nieuwe spellen.', 'success')
    return redirect(url_for('admin_sounds', theme=theme.id))

@app.route('/admin/sounds/theme/<int:tid>/delete', methods=['POST'])
@login_required
@admin_required
def admin_sound_theme_delete(tid):
    theme = SoundTheme.query.get_or_404(tid)
    if SoundTheme.query.count() <= 1:
        flash('Er moet minimaal 1 thema overblijven.', 'danger')
        return redirect(url_for('admin_sounds', theme=theme.id))
    was_default = theme.is_default
    for c in list(theme.clips):
        _remove_sound_file(c.filename)
    db.session.delete(theme); db.session.commit()
    if was_default:
        first = SoundTheme.query.order_by(SoundTheme.id).first()
        if first:
            first.is_default = True; db.session.commit()
    flash('Thema verwijderd.', 'success')
    return redirect(url_for('admin_sounds'))

def _remove_sound_file(filename):
    try:
        os.remove(os.path.join(SOUND_FOLDER, os.path.basename(filename)))
    except OSError:
        pass

@app.route('/admin/sounds/theme/<int:tid>/upload', methods=['POST'])
@login_required
@admin_required
def admin_sound_upload(tid):
    theme = SoundTheme.query.get_or_404(tid)
    event = request.form.get('event', '')
    if event not in SOUND_EVENT_KEYS:
        return jsonify(error='Onbekende gebeurtenis'), 400
    f = request.files.get('file')
    if not f or not f.filename:
        return jsonify(error='Kies een geluidsbestand'), 400
    ext = f.filename.rsplit('.', 1)[-1].lower() if '.' in f.filename else ''
    if ext not in ALLOWED_SOUND_EXT:
        return jsonify(error='Alleen mp3, ogg, wav, m4a, aac of webm'), 400
    # event 'ambient' may hold many clips; every other event also may (random pick) - cap to keep things sane
    if SoundClip.query.filter_by(theme_id=theme.id, event=event).count() >= 12:
        return jsonify(error='Maximaal 12 geluidjes per gebeurtenis'), 400
    os.makedirs(SOUND_FOLDER, exist_ok=True)
    try:
        if upload_too_large(f, max_bytes=8 * 1024 * 1024):
            return jsonify(error='Bestand is te groot (max 8 MB)'), 400
        name = f"{theme.id}_{event}_{int(time.time())}_{random.randint(1000, 9999)}.{ext}"
        f.save(os.path.join(SOUND_FOLDER, name))
    except Exception:
        app.logger.exception('sound upload failed')
        return jsonify(error='Uploaden mislukt'), 500
    clip = SoundClip(theme_id=theme.id, event=event, filename=name,
                     label=secure_filename(f.filename)[:120], volume=100)
    db.session.add(clip); db.session.commit()
    return jsonify(success=True, id=clip.id, url=f'/audio/themes/{name}', label=clip.label, volume=clip.volume)

@app.route('/admin/sounds/clip/<int:cid>/save', methods=['POST'])
@login_required
@admin_required
def admin_sound_clip_save(cid):
    clip = SoundClip.query.get_or_404(cid)
    clip.volume = _int_field(request.get_json(silent=True) or request.form, 'volume', 100, 0, 100)
    db.session.commit()
    return jsonify(success=True, volume=clip.volume)

@app.route('/admin/sounds/clip/<int:cid>/delete', methods=['POST'])
@login_required
@admin_required
def admin_sound_clip_delete(cid):
    clip = SoundClip.query.get_or_404(cid)
    _remove_sound_file(clip.filename)
    db.session.delete(clip); db.session.commit()
    return jsonify(success=True)

# -- Editable pages: HTML sanitiser (allow-list; admins can't break the site by accident) --
from html.parser import HTMLParser as _HTMLParser

_CMS_TAGS = {'p', 'br', 'hr', 'h2', 'h3', 'h4', 'strong', 'b', 'em', 'i', 'u', 'ul', 'ol', 'li', 'a', 'img',
             'blockquote', 'code', 'pre', 'span', 'div', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'figure', 'figcaption'}
_CMS_ATTRS = {'a': {'href', 'title', 'target', 'rel'}, 'img': {'src', 'alt', 'title', 'width', 'height'}}
_CMS_VOID = {'br', 'hr', 'img'}

def _safe_url(url):
    url = (url or '').strip()
    low = url.lower()
    return url if low.startswith(('http://', 'https://', 'mailto:', '/', '#')) else ''

class _CmsSanitizer(_HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.skip = 0          # inside <script>/<style>: drop the content too, not just the tags
    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
            return
        if tag not in _CMS_TAGS:
            return
        keep = []
        for k, v in attrs:
            if k in _CMS_ATTRS.get(tag, ()):
                if k in ('href', 'src'):
                    v = _safe_url(v)
                    if not v:
                        continue
                keep.append(f' {k}="{html.escape(v or "", quote=True)}"')
        if tag == 'a':
            keep.append(' rel="noopener noreferrer"')
        self.out.append(f'<{tag}{"".join(keep)}>')
    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip = max(0, self.skip - 1)
        elif tag in _CMS_TAGS and tag not in _CMS_VOID:
            self.out.append(f'</{tag}>')
    def handle_data(self, data):
        if not self.skip:
            self.out.append(html.escape(data, quote=False))

def sanitize_cms_html(raw):
    p = _CmsSanitizer()
    p.feed(raw or '')
    p.close()
    return ''.join(p.out)

# -- Admin-managed pictures (roles, difficulty, extras, styles, classes) -------------------------
# key = SiteSetting key. The game screens show the picture when one is uploaded, else the built-in icon.
IMAGE_SLOTS = [
    ('Rollen', [('img_role_hunter', 'Hunter'), ('img_role_runner', 'Runner')]),
    ('Moeilijkheid', [('diff_easy_img', 'Makkelijk'), ('diff_medium_img', 'Gemiddeld'),
                      ('diff_hard_img', 'Moeilijk'), ('diff_custom_img', 'Custom')]),
    ("Extra's", [('img_extra_dropboxes', 'Dropboxes'), ('img_extra_landmine', 'Landmijn'), ('img_extra_laser', 'Laser detectie'),
                 ('img_extra_tripwire', 'Tripwire'), ('img_extra_hacker', 'Hacker'), ('img_extra_glitch', 'Glitch'),
                 ('img_extra_echo', 'Echo'), ('img_extra_shelter', 'Schuilkelders')]),
    ('Vangen', [('img_catch_tag', 'Tikken'), ('img_catch_lasso', 'Lasso'), ('img_catch_freeze', 'Freezegun')]),
    ('Speelveld tekenen', [('img_pf_field', 'Veld'), ('img_pf_circle', 'Verboden zone'), ('img_pf_line', 'Verboden lijn')]),
    ('Kleur buiten het veld', [('img_pfcolor_radiation', 'Radiation groen'), ('img_pfcolor_storm', 'Storm blauw'),
                               ('img_pfcolor_nuclear', 'Nuclear geel'), ('img_pfcolor_heat', 'Heat rood')]),
    ('Runner- en hunter-icoon op de kaart (liefst PNG met transparante achtergrond)', [('img_marker_hunter', 'Hunter op de kaart'), ('img_marker_runner', 'Runner op de kaart')]),
    ('Lootbox: wat je eruit haalt (PNG, transparant)', [('img_loot_points_small', '+ Punten (klein)'), ('img_loot_points_medium', '+ Punten (middel)'),
                                                         ('img_loot_points_big', '+ Punten (zeldzaam)'), ('img_loot_intel', 'Intel'),
                                                         ('img_loot_cooldown', 'Power direct klaar'), ('img_loot_shield', 'Schild'),
                                                         ('img_loot_emp', 'EMP'), ('img_loot_medkit', 'Medkit'), ('img_loot_box', 'De lootbox zelf')]),
    ('Spelstijl', [('img_style_classic', 'Classic'), ('img_style_adventure', 'Adventure'),
                   ('img_style_battlefield', 'Battlefield'), ('img_style_stealth', 'Shadow Ops'), ('img_style_survival', 'Survival'), ('img_style_custom', 'Custom'),
                   ('img_style_zone', 'Krimpende zone'), ('img_style_missions', 'Missies')]),
    ('Classes', [('img_class_signal_scout', 'Signal Scout'), ('img_class_codekraker', 'Codekraker'),
                 ('img_class_bomexpert', 'Bomexpert'), ('img_class_laserwachter', 'Laserwachter'),
                 ('img_class_saboteur', 'Saboteur'), ('img_class_glitcher', 'Glitcher'),
                 ('img_class_spoorzoeker', 'Spoorzoeker'), ('img_class_lokvogel', 'Lokvogel'),
                 ('img_class_trackerschutter', 'Trackerschutter')]),
]
IMAGE_SLOTS_FLAT = [(k, l) for _, items in IMAGE_SLOTS for k, l in items]
IMAGE_KEYS = {k for k, _ in IMAGE_SLOTS_FLAT}
_THEME_IMG_RE = __import__('re').compile(r'^img_soundtheme_\d+$')

def image_key_ok(key):
    return key in IMAGE_KEYS or bool(_THEME_IMG_RE.match(key))

def _image_theme_id():
    """Theme whose pictures are shown right now: the game's theme while in a game, else the site default."""
    from flask import g
    try:
        theme = getattr(g, 'theme_override', None) or get_default_sound_theme()
        return theme.id if theme else None
    except Exception:
        return None

def _img_setting(key, theme_id):
    return f'{key}@{theme_id}' if theme_id else key

# Legacy shipped file names are not custom uploads. They are upgraded even if
# a mounted production DB saved the old defaults before this release.
CHRISTMAS_LEGACY_ASSETS = {
    'vx-christmas-' + name + '.webp' for name in (
        'bg','hunter','runner','snowstar','winterguard','elf','reindeer','gift','gift-open',
        'compass','shield','lightning','medkit','mission','shelter','snowball','tracker'
    )
}
CHRISTMAS_ART = {
    'img_role_hunter':'card-hunter','img_role_runner':'card-runner',
    'img_marker_hunter':'card-hunter','img_marker_runner':'card-runner',
    'img_loot_box':'item-gift','img_loot_points_small':'item-points-small','img_loot_points_medium':'item-points-medium',
    'img_loot_points_big':'item-points-big','img_loot_intel':'item-compass','img_loot_cooldown':'item-lightning',
    'img_loot_shield':'item-shield','img_loot_emp':'item-emp','img_loot_medkit':'item-medkit',
    'img_extra_dropboxes':'card-dropboxes','img_extra_landmine':'card-landmine','img_extra_laser':'card-laser',
    'img_extra_tripwire':'card-tripwire','img_extra_hacker':'card-hacker','img_extra_glitch':'card-glitch','img_extra_echo':'card-echo',
    'img_extra_shelter':'card-survival','img_catch_tag':'card-tag','img_catch_lasso':'card-lasso','img_catch_freeze':'card-freeze',
    'diff_easy_img':'card-easy','diff_medium_img':'card-medium','diff_hard_img':'card-hard','diff_custom_img':'card-custom',
    'img_pf_field':'card-field','img_pf_circle':'card-zone','img_pf_line':'card-tripwire',
    'img_pfcolor_radiation':'item-tracker','img_pfcolor_storm':'item-emp','img_pfcolor_nuclear':'item-points-big','img_pfcolor_heat':'item-shield',
    'img_style_classic':'card-classic','img_style_adventure':'card-adventure','img_style_battlefield':'card-battlefield',
    'img_style_stealth':'card-stealth','img_style_survival':'card-survival','img_style_custom':'card-style-custom',
    'img_style_zone':'card-zone','img_style_missions':'card-missions',
    'img_class_signal_scout':'card-signal-scout','img_class_codekraker':'card-codekraker','img_class_bomexpert':'card-bomexpert',
    'img_class_laserwachter':'card-laserwachter','img_class_saboteur':'card-saboteur','img_class_glitcher':'card-glitcher',
    'img_class_spoorzoeker':'card-spoorzoeker','img_class_lokvogel':'card-lokvogel','img_class_trackerschutter':'card-trackerschutter'
}
# 16 illustrated motifs per season; related powers share a visual family while
# role, difficulty and each main gameplay mode have different art.
SEASONAL_ART = {
    'img_role_hunter':'hunter','img_role_runner':'runner',
    'img_marker_hunter':'hunter','img_marker_runner':'runner',
    'diff_easy_img':'easy','diff_medium_img':'medium','diff_hard_img':'hard','diff_custom_img':'custom',
    'img_style_classic':'classic','img_style_adventure':'adventure','img_style_battlefield':'battlefield',
    'img_style_stealth':'stealth','img_style_survival':'survival','img_style_custom':'custom',
    'img_style_zone':'battlefield','img_style_missions':'missions',
    'img_extra_dropboxes':'loot','img_extra_landmine':'battlefield','img_extra_laser':'gadgets',
    'img_extra_tripwire':'stealth','img_extra_hacker':'custom','img_extra_glitch':'gadgets',
    'img_extra_echo':'hunter','img_extra_shelter':'survival',
    'img_catch_tag':'runner','img_catch_lasso':'adventure','img_catch_freeze':'gadgets',
    'img_pf_field':'classic','img_pf_circle':'battlefield','img_pf_line':'stealth',
    'img_pfcolor_radiation':'gadgets','img_pfcolor_storm':'hunter','img_pfcolor_nuclear':'loot','img_pfcolor_heat':'powerups',
    'img_loot_box':'loot','img_loot_points_small':'easy','img_loot_points_medium':'medium',
    'img_loot_points_big':'hard','img_loot_intel':'hunter','img_loot_cooldown':'custom',
    'img_loot_shield':'survival','img_loot_emp':'gadgets','img_loot_medkit':'powerups',
    'img_class_signal_scout':'hunter','img_class_codekraker':'custom','img_class_bomexpert':'battlefield',
    'img_class_laserwachter':'gadgets','img_class_saboteur':'stealth','img_class_glitcher':'gadgets',
    'img_class_spoorzoeker':'adventure','img_class_lokvogel':'runner','img_class_trackerschutter':'hunter',
}
# The detailed Christmas items/personas stay. Upgrade the old stock portraits
# only for roles, difficulty and gameplay-mode cards; new cards tell the story.
CHRISTMAS_NEUTRAL_KEYS = {key for key in SEASONAL_ART if key.startswith(('img_role_', 'img_marker_', 'diff_', 'img_style_'))}

CHRISTMAS_PERSONAS = {
    'Kerstwachter':'kerstwachter','Sneeuwster':'sneeuwster','Winterwachter':'winterwachter',
    'Cadeau-elf':'pakjespiet','Pakjespiet':'pakjespiet','Kerstelf':'kerstelf','Rendier':'rendier',
}

def site_image(key, theme_id=None, *, theme=None, settings=None):
    """Use theme-specific custom uploads, then seasonal built-ins, then generic art."""
    tid = theme_id if theme_id is not None else _image_theme_id()
    read = settings.get if settings is not None else SiteSetting.get
    if tid and theme is None:
        theme = db.session.get(SoundTheme, tid)
    christmas = theme_skin(theme) == 'christmas'
    slug = theme.slug if theme else ''
    season_card = SEASONAL_ART.get(key)
    if key == f'img_soundtheme_{tid}':
        season_card = 'town'
    new_christmas_art = christmas and key in CHRISTMAS_NEUTRAL_KEYS
    default_name = f"vx-christmas-{CHRISTMAS_ART.get(key, '')}.webp"
    if tid:
        name = _existing_bg(read(_img_setting(key, tid), '') or '')
        if name and not (christmas and (name in CHRISTMAS_LEGACY_ASSETS or (new_christmas_art and name == default_name))):
            return f'/backgrounds/{name}'
    if new_christmas_art:
        name = seasonal_asset('kerst', season_card)
        if name:
            return f'/backgrounds/{name}'
    if christmas:
        asset = CHRISTMAS_ART.get(key)
        if key == f'img_soundtheme_{tid}':
            name = _existing_bg(read(key, '') or '')
            if name and name not in CHRISTMAS_LEGACY_ASSETS:
                return f'/backgrounds/{name}'
            asset = 'card-town'
        if asset:
            name = _existing_bg(f'vx-christmas-{asset}.webp')
            if name:
                return f'/backgrounds/{name}'
    if slug == 'zombiesurvival':
        if season_card in ('hunter','runner','town','survival','easy','medium','hard','custom'):
            name = seasonal_asset('halloween', season_card)
            if name: return f'/backgrounds/{name}'
        return ''
    global_name = _existing_bg(read(key, '') or '')
    if slug == 'klassiek' and global_name:
        return f'/backgrounds/{global_name}'  # legacy neutral user uploads
    if slug in SEASONAL_PACKS and season_card:
        # Keep a custom tile uploaded as the theme's unscoped preview.
        if key == f'img_soundtheme_{tid}' and global_name:
            return f'/backgrounds/{global_name}'
        name = seasonal_asset(slug, season_card)
        if name:
            return f'/backgrounds/{name}'
    return f'/backgrounds/{global_name}' if global_name else ''


def _image_scope():
    """?theme=<id> picks a theme, nothing means 'all themes'. Returns the theme id or None."""
    try:
        tid = int(request.args.get('theme') or 0)
    except ValueError:
        tid = 0
    return tid if tid and db.session.get(SoundTheme, tid) else None

@app.route('/admin/images')
@login_required
@admin_required
def admin_images():
    tid = _image_scope()
    groups = []
    theme = db.session.get(SoundTheme, tid) if tid else None
    all_slots = list(IMAGE_SLOTS) + [("Geluid & sfeer thema's (Nieuw Spel)",
                                      [(f'img_soundtheme_{t.id}', t.name) for t in SoundTheme.query.order_by(SoundTheme.name).all()])]
    for title, items in all_slots:
        row = []
        for k, label in items:
            own = _existing_bg(SiteSetting.get(_img_setting(k, tid), '') or '')
            own_url = f'/backgrounds/{own}' if own else ''
            displayed = site_image(k, tid, theme=theme) if tid else own_url
            # Stock references that were previously saved in the DB are still stock,
            # not custom uploads. Preview the actual themed fallback in the admin.
            custom = own_url if own_url == displayed and (not tid or not own.startswith(('vx-christmas-','vx-season-'))) else ''
            row.append({'key': k, 'label': label, 'url': custom,
                        'inherited': displayed if tid and not custom else '',
                        'source': 'Ingebouwd thema' if displayed.startswith(('/backgrounds/vx-season-','/backgrounds/vx-christmas-')) else 'Algemene afbeelding'})
        groups.append((title, row))
    return render_template('admin_images.html', groups=groups, themes=SoundTheme.query.order_by(SoundTheme.name).all(), scope=tid)

@app.route('/admin/images/<key>', methods=['POST'])
@login_required
@admin_required
def admin_image_upload(key):
    if not image_key_ok(key):
        return jsonify(error='Onbekende afbeelding'), 404
    f = request.files.get('file')
    if not f or not f.filename or not allowed_file(f.filename):
        return jsonify(error='Kies een png, jpg of webp afbeelding'), 400
    try:
        name = save_image(f, app.config['BG_FOLDER'], (1000, 1000))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    SiteSetting.set(_img_setting(key, _image_scope()), name)
    return jsonify(success=True, url=f'/backgrounds/{name}')

@app.route('/admin/images/<key>/clear', methods=['POST'])
@login_required
@admin_required
def admin_image_clear(key):
    if not image_key_ok(key):
        return jsonify(error='Onbekende afbeelding'), 404
    SiteSetting.set(_img_setting(key, _image_scope()), '')
    return jsonify(success=True)

# -- Personas: characters players pick in the lobby (per theme and role) ---------------------------
PERSONA_KINDS = {'good': 'Goed', 'bad': 'Slecht'}
PERSONA_GENDERS = {'guy': 'Jongen', 'girl': 'Meisje'}

def persona_kind(p):
    """good / bad. Older rows only have a role: hunters were the bad ones, runners the good ones."""
    return p.kind if p.kind in PERSONA_KINDS else ('bad' if p.role == 'hunter' else 'good')

def persona_map(theme_id):
    """Which kind each side picks from in this theme. Default: hunters pick good characters, runners bad ones."""
    try:
        m = json.loads(SiteSetting.get(f'persona_map:{theme_id}', '') or '{}')
    except Exception:
        m = {}
    hk = m.get('hunter') if m.get('hunter') in PERSONA_KINDS else 'good'
    return {'hunter': hk, 'runner': 'bad' if hk == 'good' else 'good'}

def persona_dict(p):
    if not p:
        return None
    name = _existing_bg(p.image or '')
    theme = db.session.get(SoundTheme, p.theme_id)
    if theme_skin(theme) == 'christmas' and p.name in CHRISTMAS_PERSONAS and (not name or name in CHRISTMAS_LEGACY_ASSETS):
        name = _existing_bg(f'vx-christmas-card-{CHRISTMAS_PERSONAS[p.name]}.webp')
    gender = p.gender if p.gender in PERSONA_GENDERS else ''
    default_icon = 'fa-person-dress' if gender == 'girl' else 'fa-person'
    return {'id': p.id, 'name': p.name, 'blurb': p.blurb or '', 'role': p.role, 'kind': persona_kind(p), 'gender': gender,
            'icon': p.icon if (p.icon and p.icon not in ('fa-skull', 'fa-shield-halved', 'fa-ghost')) else default_icon,
            'image': f'/backgrounds/{name}' if name else ''}

def persona_of(gp):
    """The character behind a player's codename (picture for the map), if the theme has one with that name."""
    if getattr(gp, 'persona_id', None):
        chosen = db.session.get(ThemePersona, gp.persona_id)
        theme = get_game_sound_theme(gp.game)
        if chosen and theme and chosen.theme_id == theme.id and persona_kind(chosen)==persona_map(theme.id)[gp.role]:
            return persona_dict(chosen)
    if not gp.codename:
        return None
    try:
        theme = get_game_sound_theme(gp.game)
        row = ThemePersona.query.filter_by(theme_id=theme.id, name=gp.codename).first() if theme else None
    except Exception:
        row = None
    return persona_dict(row) if row and persona_kind(row)==persona_map(theme.id)[gp.role] else None

@app.route('/api/game/<code>/personas')
@login_required
def api_game_personas(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first_or_404()
    theme = get_game_sound_theme(game)
    want = persona_map(theme.id)[me.role] if theme else 'good'
    rows = [r for r in (ThemePersona.query.filter_by(theme_id=theme.id)
                        .order_by(ThemePersona.sort_order, ThemePersona.id).all() if theme else []) if persona_kind(r) == want]
    taken = {gp.persona_id: gp.user.username for gp in game.players if gp.persona_id and gp.user_id != me.user_id}
    out = []
    for r in rows:
        d = persona_dict(r)
        d['taken_by'] = taken.get(r.id)
        out.append(d)
    return jsonify(personas=out, mine=me.persona_id, role=me.role, kind=want)

@app.route('/api/game/<code>/persona', methods=['POST'])
@login_required
def api_game_persona(code):
    game = Game.query.filter_by(code=code).first_or_404()
    if game.status != 'lobby':
        return jsonify(error='Je kunt je personage alleen in de lobby kiezen.'), 400
    me = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first_or_404()
    pid = (request.get_json(silent=True) or {}).get('id')
    if pid in (None, '', 0):
        me.persona_id = None
    else:
        pers = db.session.get(ThemePersona, int(pid))
        theme = get_game_sound_theme(game)
        if not pers or not theme or pers.theme_id != theme.id or persona_kind(pers) != persona_map(theme.id)[me.role]:
            return jsonify(error='Dit personage hoort niet bij jouw rol of thema.'), 400
        if any(gp.persona_id == pers.id and gp.user_id != me.user_id for gp in game.players):
            return jsonify(error='Dit personage is al gekozen door iemand anders.'), 409
        me.persona_id = pers.id
    db.session.commit()
    hub.broadcast(code, 'persona_changed', {'user_id': me.user_id, 'persona': persona_of(me)})
    return jsonify(success=True, persona=persona_of(me))

@app.route('/admin/personas')
@login_required
@admin_required
def admin_personas():
    themes = SoundTheme.query.order_by(SoundTheme.name).all()
    try:
        tid = int(request.args.get('theme') or 0)
    except ValueError:
        tid = 0
    theme = next((t for t in themes if t.id == tid), None) or get_default_sound_theme()
    rows = ThemePersona.query.filter_by(theme_id=theme.id).order_by(ThemePersona.sort_order, ThemePersona.id).all() if theme else []
    pers = sorted([persona_dict(r) for r in rows], key=lambda d: (d['kind'], d['gender']))
    return render_template('admin_personas.html', themes=themes, selected=theme, personas=pers,
                           pmap=persona_map(theme.id) if theme else {}, kinds=PERSONA_KINDS, genders=PERSONA_GENDERS)

@app.route('/admin/personas/map', methods=['POST'])
@login_required
@admin_required
def admin_persona_map():
    tid = int(request.form.get('theme_id') or 0)
    hk = request.form.get('hunter') if request.form.get('hunter') in PERSONA_KINDS else 'good'
    SiteSetting.set(f'persona_map:{tid}', json.dumps({'hunter': hk}))
    flash('Opgeslagen.', 'success')
    return redirect(url_for('admin_personas', theme=tid))

@app.route('/admin/personas/save', methods=['POST'])
@login_required
@admin_required
def admin_persona_save():
    f = request.form
    theme = db.session.get(SoundTheme, int(f.get('theme_id') or 0))
    name = (f.get('name') or '').strip()[:60]
    kind = f.get('kind') if f.get('kind') in PERSONA_KINDS else 'good'
    gender = f.get('gender') if f.get('gender') in PERSONA_GENDERS else ''
    role = 'hunter' if kind == 'bad' else 'runner'
    if not theme or not name:
        flash('Kies een thema en geef het personage een naam.', 'danger')
        return redirect(url_for('admin_personas', theme=theme.id if theme else None))
    pers = db.session.get(ThemePersona, int(f['id'])) if (f.get('id') or '').isdigit() else None
    if pers and pers.theme_id != theme.id:
        pers = None
    if not pers:
        pers = ThemePersona(theme_id=theme.id)
        db.session.add(pers)
    pers.name, pers.role, pers.kind, pers.gender = name, role, kind, gender
    pers.blurb = (f.get('blurb') or '').strip()[:160]
    icon = (f.get('icon') or '').strip()
    pers.icon = icon if _ICON_RE.match(icon) else None
    file = request.files.get('image')
    if file and file.filename and allowed_file(file.filename):
        try:
            pers.image = save_image(file, app.config['BG_FOLDER'], (600, 600))
        except ValueError as e:
            flash(str(e), 'danger')
    if f.get('clear_image'):
        pers.image = None
    db.session.commit()
    flash('Personage opgeslagen.', 'success')
    return redirect(url_for('admin_personas', theme=theme.id))

HALLOWEEN_PERSONAS_OLD = """
| Scream | Ghostface | Sidney Prescott |
| Halloween | Michael Myers | Laurie Strode |
| A Nightmare on Elm Street | Freddy Krueger | Nancy Thompson |
| Friday the 13th: Part 2 | Jason Voorhees | Ginny Field |
| Child's Play | Chucky | Andy Barclay |
| The Texas Chain Saw Massacre | Leatherface | Sally Hardesty |
| IT | Pennywise | Bill Denbrough en de Losers' Club |
| The Conjuring 2 | Valak, de demonische non | Lorraine en Ed Warren |
| The Black Phone | The Grabber | Finney Blake |
| The Invisible Man (2020) | Adrian Griffin | Cecilia Kass |
| The Shining | Jack Torrance, onder invloed van het hotel | Wendy en Danny Torrance |
| Alien | De Xenomorph | Ellen Ripley |
| Terrifier 2 | Art the Clown | Sienna Shaw |
| The Ring (2002) | Samara Morgan | Rachel Keller |
| Sleepy Hollow (1999) | De Ruiter zonder Hoofd en degene die hem aanstuurt | Ichabod Crane |
"""

_KIND_WORDS = {'goed': 'good', 'good': 'good', 'slecht': 'bad', 'bad': 'bad'}
_GENDER_WORDS = {'jongen': 'guy', 'guy': 'guy', 'man': 'guy', 'meisje': 'girl', 'girl': 'girl', 'vrouw': 'girl'}

HALLOWEEN_PERSONAS = """
Ghostface | slecht | jongen | Scream
Michael Myers | slecht | jongen | Halloween
Freddy Krueger | slecht | jongen | A Nightmare on Elm Street
Jason Voorhees | slecht | jongen | Friday the 13th: Part 2
Leatherface | slecht | jongen | The Texas Chain Saw Massacre
Samara Morgan | slecht | meisje | The Ring (2002)
Valak, de demonische non | slecht | meisje | The Conjuring 2
Esther | slecht | meisje | Orphan
Pamela Voorhees | slecht | meisje | Friday the 13th
Mary Shaw | slecht | meisje | Dead Silence
Ed Warren | goed | jongen | The Conjuring 2
Andy Barclay | goed | jongen | Child's Play
Bill Denbrough | goed | jongen | IT
Ichabod Crane | goed | jongen | Sleepy Hollow (1999)
Finney Blake | goed | jongen | The Black Phone
Sidney Prescott | goed | meisje | Scream
Laurie Strode | goed | meisje | Halloween
Nancy Thompson | goed | meisje | A Nightmare on Elm Street
Ellen Ripley | goed | meisje | Alien
Sally Hardesty | goed | meisje | The Texas Chain Saw Massacre
"""

def parse_persona_table(text):
    """Pasted lines -> [{'name','kind','gender','blurb'}].
    Per line:  Naam | goed/slecht | jongen/meisje | omschrijving      (the last two are optional)
    or the film table:  | Film | Slecht | Goed |  (bad character, good character; gender unknown)."""
    rows = []
    for line in (text or '').splitlines():
        line = line.replace('**', '').strip()
        if not line or set(line) <= set('|-: '):
            continue
        sep = '|' if '|' in line else (';' if ';' in line else ('\t' if '\t' in line else None))
        if not sep:
            continue
        cols = [c.strip() for c in line.strip('|').split(sep)]
        if cols and cols[0].lower() in ('film', 'naam'):
            continue                                    # header row
        if len(cols) >= 2 and cols[1].lower() in _KIND_WORDS:
            gender = _GENDER_WORDS.get((cols[2] if len(cols) > 2 else '').lower(), '')
            rows.append({'name': cols[0], 'kind': _KIND_WORDS[cols[1].lower()], 'gender': gender,
                         'blurb': cols[3] if len(cols) > 3 else (cols[2] if len(cols) > 2 and not gender else '')})
            continue
        cols = [c for c in cols if c != '']
        if len(cols) < 3:
            continue
        film, bad, good = cols[0], cols[1], cols[2]
        if film.lower().startswith('film') and 'slecht' in bad.lower():
            continue                                    # header row
        clean = lambda v: v.replace('\U0001F52A', '').replace('\U0001F6E1\uFE0F', '').strip()
        rows.append({'name': clean(bad), 'kind': 'bad', 'gender': '', 'blurb': clean(film)})
        rows.append({'name': clean(good), 'kind': 'good', 'gender': '', 'blurb': clean(film)})
    return rows

def add_personas_from_rows(theme, rows):
    """Adds the characters that do not exist yet (same name + kind); returns how many."""
    added = 0
    order = (db.session.query(db.func.max(ThemePersona.sort_order)).filter_by(theme_id=theme.id).scalar() or 0) + 1
    for r in rows:
        name = (r.get('name') or '')[:60]
        if not name:
            continue
        existing = [p for p in ThemePersona.query.filter_by(theme_id=theme.id, name=name).all() if persona_kind(p) == r['kind']]
        if existing:
            continue
        db.session.add(ThemePersona(theme_id=theme.id, role='hunter' if r['kind'] == 'bad' else 'runner', name=name,
                                    blurb=(r.get('blurb') or '')[:160], kind=r['kind'], gender=r.get('gender') or None,
                                    sort_order=order))
        order += 1
        added += 1
    return added

@app.route('/admin/personas/bulk', methods=['POST'])
@login_required
@admin_required
def admin_persona_bulk():
    theme = db.session.get(SoundTheme, int(request.form.get('theme_id') or 0))
    if not theme:
        flash('Kies een thema.', 'danger')
        return redirect(url_for('admin_personas'))
    rows = parse_persona_table(request.form.get('text'))
    n = add_personas_from_rows(theme, rows)
    db.session.commit()
    flash(f'{n} personage(s) toegevoegd.' if n else 'Niets nieuws gevonden. Gebruik per regel: Naam | goed | jongen | omschrijving', 'success' if n else 'warning')
    return redirect(url_for('admin_personas', theme=theme.id))

@app.route('/admin/personas/<int:pid>/delete', methods=['POST'])
@login_required
@admin_required
def admin_persona_delete(pid):
    pers = db.session.get(ThemePersona, pid)
    tid = pers.theme_id if pers else None
    if pers:
        GamePlayer.query.filter_by(persona_id=pid).update({'persona_id': None})
        db.session.delete(pers)
        db.session.commit()
    return redirect(url_for('admin_personas', theme=tid))

_ICON_RE = __import__('re').compile(r'^fa-[a-z0-9-]{2,30}$')

# -- Editable pages & texts -----------------------------------------------------
@app.route('/p/<slug>')
def cms_page(slug):
    page = CmsPage.query.filter_by(slug=slug).first_or_404()
    if not page.published and not (current_user.is_authenticated and current_user.is_admin):
        return render_template('page.html', page=None), 404
    return render_template('page.html', page=page)

@app.route('/admin/pages')
@login_required
@admin_required
def admin_pages():
    pages = CmsPage.query.order_by(CmsPage.sort_order, CmsPage.title).all()
    try:
        edit_id = int(request.args.get('edit') or 0)
    except ValueError:
        edit_id = 0
    editing = next((p for p in pages if p.id == edit_id), None)
    return render_template('admin_pages.html', pages=pages, editing=editing, new=request.args.get('new') == '1')

@app.route('/admin/pages/save', methods=['POST'])
@login_required
@admin_required
def admin_page_save():
    f = request.form
    title = (f.get('title') or '').strip()[:120]
    if not title:
        flash('Geef de pagina een titel.', 'danger')
        return redirect(url_for('admin_pages', new=1))
    page = db.session.get(CmsPage, int(f['id'])) if (f.get('id') or '').isdigit() else None
    if not page:
        slug, n = _slugify(f.get('slug') or title)[:60], 2
        while CmsPage.query.filter_by(slug=slug).first():
            slug = f'{_slugify(f.get("slug") or title)[:54]}-{n}'; n += 1
        page = CmsPage(slug=slug, title=title)
        db.session.add(page)
    page.title = title
    page.body = sanitize_cms_html(f.get('body') or '')
    page.published = f.get('published') == 'on'
    page.show_in_nav = f.get('show_in_nav') == 'on'
    page.sort_order = _int_field(f, 'sort_order', 0, -999, 999)
    db.session.commit()
    log_activity('page_saved', page.slug, user_id=current_user.id)
    flash('Pagina opgeslagen.', 'success')
    return redirect(url_for('admin_pages', edit=page.id))

@app.route('/admin/pages/upload_image', methods=['POST'])
@login_required
@admin_required
def admin_page_upload_image():
    f = request.files.get('file')
    if not f or not f.filename or not allowed_file(f.filename):
        return jsonify(error='Kies een png, jpg of webp afbeelding'), 400
    try:
        name = save_image(f, app.config['UPLOAD_FOLDER'], (1600, 1600))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(success=True, url=f'/uploads/{name}')

@app.route('/admin/pages/<int:pid>/delete', methods=['POST'])
@login_required
@admin_required
def admin_page_delete(pid):
    page = CmsPage.query.get_or_404(pid)
    db.session.delete(page); db.session.commit()
    flash('Pagina verwijderd.', 'success')
    return redirect(url_for('admin_pages'))

@app.route('/admin/texts', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_texts():
    if request.method == 'POST':
        for key, (group, label, default) in SITE_TEXTS.items():
            if ('txt__' + key) not in request.form:
                continue
            val = request.form.get('txt__' + key, '').strip()
            row = db.session.get(SiteSetting, 'txt:' + key)
            if val == default or (val == '' and default != ''):
                if row:
                    db.session.delete(row)          # back to the built-in text
            elif row:
                row.value = val
            else:
                db.session.add(SiteSetting(key='txt:' + key, value=val))
        db.session.commit()
        flash('Teksten opgeslagen.', 'success')
        return redirect(url_for('admin_texts'))
    groups = {}
    for key, (group, label, default) in SITE_TEXTS.items():
        groups.setdefault(group, []).append({'key': key, 'label': label, 'default': default, 'value': site_text(key),
                                             'long': len(default) > 70})
    return render_template('admin_texts.html', groups=groups)

# -- PWA: manifest + service worker (keeps permissions/sounds sticky on a phone) --
@app.route('/manifest.webmanifest')
def web_manifest():
    name = SiteSetting.get('site_name', 'VenTrax')
    resp = jsonify({
        'name': name, 'short_name': name[:12], 'start_url': '/', 'scope': '/',
        'display': 'standalone', 'orientation': 'portrait',
        'background_color': theme_ui(get_default_sound_theme())['bg_color'], 'theme_color': theme_ui(get_default_sound_theme())['bg_color'],
        'icons': [
            {'src': '/static/img/logo_round.png', 'sizes': '640x640', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/static/img/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
    })
    resp.mimetype = 'application/manifest+json'
    return resp

@app.route('/sw.js')
def service_worker():
    resp = send_from_directory(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'js'), 'sw.js')
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Service-Worker-Allowed'] = '/'
    resp.mimetype = 'application/javascript'
    return resp

# -- Runner missions: a spot on the map; who reaches it picks an easy, medium or hard mission --------
# A mission point on the map is shared. A runner who reaches it gets a choice of three missions (one per
# level) or "Laat maar". Picking or skipping uses up the point: it disappears and a new one appears
# somewhere else. The picked mission is personal. Doing it pays bonus points; failing costs nothing.
MISSION_RADIUS_M = 25          # reach a mission point within this distance to get the choice
MISSION_MAX = 3
MISSION_HOLD_RADIUS_M = 10     # easy "hold" mission: stay this close to the point
MISSION_TARGET_RADIUS_M = 15   # checkpoints of a personal mission
MISSION_TIER_FACTOR = {'easy': 1, 'medium': 2, 'hard': 3}
MISSION_TIER_NAME = {'easy': 'Makkelijk', 'medium': 'Middel', 'hard': 'Moeilijk'}

def _fmt_pts(x):
    x = round(float(x or 0), 2)
    return str(int(x)) if x == int(x) else f'{x:.2f}'.rstrip('0').rstrip('.').replace('.', ',')

def mission_config(game):
    ex = get_game_extras(game)
    if not ex.get('missions'):
        return None
    return {'hold_sec': int(ex.get('mission_hold_sec', 45)), 'duration_sec': int(ex.get('mission_duration_min', 12)) * 60,
            'points': int(ex.get('mission_points', 5)), 'hunters_see': bool(ex.get('mission_hunters_see', True))}

def _missions_key(game_id):
    return f'missions:{game_id}'

def _load_missions(game):
    try:
        st = json.loads(SiteSetting.get(_missions_key(game.id), '') or '{}')
    except Exception:
        st = {}
    if not isinstance(st, dict):
        st = {}
    st.setdefault('missions', []); st.setdefault('next_id', 1); st.setdefault('history', [])
    st.setdefault('active', {}); st.setdefault('offers', {}); st.setdefault('notes', {})
    return st

def _save_missions(game, st):
    SiteSetting.set(_missions_key(game.id), json.dumps(st))

def _point_ok(game, pf, lat, lng):
    if pf and len(pf.get('points') or []) >= 3:
        return _point_in_poly(lat, lng, pf['points']) and forbidden_penetration_m(pf, lat, lng) <= 0
    return True

def _mission_point(game, st, runners):
    """A spot inside the field (never in a forbidden area), away from earlier spots, other missions and the runners."""
    pf = get_playfield(game)
    avoid = [(h[0], h[1], 150) for h in st['history'][-8:]] + [(m['lat'], m['lng'], 150) for m in st['missions']] + \
            [(r.last_lat, r.last_lon, 100) for r in runners if r.last_lat is not None]
    best = None
    for attempt in range(80):
        lat, lng = _random_lootbox_point(game)
        if pf and forbidden_penetration_m(pf, lat, lng) > 0:
            continue
        best = best or (lat, lng)
        limit = 1.0 if attempt < 50 else 0.0                      # later attempts ignore the distances
        if all(botlib.haversine(lat, lng, a, b) >= d * limit for a, b, d in avoid):
            return lat, lng
    return best or _random_lootbox_point(game)

def _spot_from(game, lat, lng, min_m, max_m):
    """A reachable spot min_m..max_m from (lat, lng), inside the field and out of forbidden areas.
    In a small field it comes closer; it never returns a spot outside the field or in a forbidden area."""
    pf = get_playfield(game)
    ground = game_ground(game)
    if ground:
        for scale in (1.0, 0.6, 0.35, 0.2, 0.1):
            spot = ground.spot((pf or {}).get('points'), (pf or {}).get('forbidden'), (lat, lng), min_m * scale, max_m * scale)
            if spot:
                return spot
    for scale in (1.0, 0.6, 0.35, 0.2, 0.1):
        for _ in range(15):
            dlat, dlng = _destination_point(lat, lng, random.uniform(min_m * scale, max_m * scale), random.uniform(0, 360))
            if _point_ok(game, pf, dlat, dlng):
                return dlat, dlng
    for _ in range(40):                                          # anywhere in the field that is allowed
        dlat, dlng = _random_lootbox_point(game)
        if _point_ok(game, pf, dlat, dlng):
            return dlat, dlng
    return lat, lng

def _field_reach_m(game, lat, lng):
    """How far you can get from (lat, lng) inside the field (no field: no limit)."""
    pf = get_playfield(game)
    if not pf or len(pf.get('points') or []) < 3:
        return 10000.0
    return max(botlib.haversine(lat, lng, p['lat'], p['lng']) for p in pf['points'])

def get_game_missions(game, announce=True):
    """Shared mission points (created / replaced when needed). Time runs on game time, so a pause freezes them."""
    cfg = mission_config(game)
    if not cfg or game.status != 'active' or not game.is_headstart_over or ground_pending(game):
        return []
    st = _load_missions(game)
    now = game.effective_elapsed
    runners = [p for p in game.players.all() if p.role == 'runner' and not p.is_caught]
    st['missions'] = [m for m in st['missions'] if m['expires'] > now]
    want = max(1, min(MISSION_MAX, (len(runners) + 1) // 2)) if runners else 0
    created = []
    while len(st['missions']) < want:
        lat, lng = _mission_point(game, st, runners)
        m = {'id': st['next_id'], 'lat': lat, 'lng': lng, 'radius': MISSION_RADIUS_M,
             'expires': now + cfg['duration_sec']}
        st['next_id'] += 1
        st['missions'].append(m); created.append(m)
        st['history'] = (st['history'] + [[lat, lng]])[-12:]
    if created:
        _save_missions(game, st)
        if announce:
            for m in created:
                hub.broadcast(game.code, 'mission_new', {'id': m['id'], 'lat': m['lat'], 'lng': m['lng'],
                                                         'minutes': cfg['duration_sec'] // 60,
                                                         'points': cfg['points'], 'hunters_see': cfg['hunters_see']})
    return st['missions']

def missions_for_role(game, role):
    cfg = mission_config(game)
    if not cfg:
        return []
    if role == 'hunter' and not cfg['hunters_see']:
        return []
    now = game.effective_elapsed
    return [{'id': m['id'], 'lat': m['lat'], 'lng': m['lng'], 'radius': m['radius'],
             'expires_in': max(0, int(m['expires'] - now)), 'hold_sec': cfg['hold_sec'], 'points': cfg['points']}
            for m in get_game_missions(game)]

def _active_hunters(game):
    return [p for p in game.players.all() if p.role == 'hunter' and not p.is_caught and p.last_lat is not None]

# Every mission type. 'route' types visit their targets in order; 'walk' counts metres; 'hold' and the
# time types count seconds. The scout mission ('spion') gives the runner the spot of a hunter, so failing
# or stopping it costs points: otherwise you could take it only to learn where a hunter is.
MISSION_TYPES = {
    # easy
    'hold':       {'tier': 'easy', 'minutes': 4, 'title': 'Houd de plek bezet'},
    'walk':       {'tier': 'easy', 'minutes': 4, 'need': 250, 'title': 'Op pad', 'desc': 'Loop 250 meter binnen 4 minuten.'},
    'checkpoint': {'tier': 'easy', 'minutes': 5, 'title': 'Naar het vlaggetje', 'desc': 'Ga binnen 5 minuten naar een nieuw punt in de buurt.'},
    'shelter':    {'tier': 'easy', 'minutes': 5, 'title': 'Schuilen', 'desc': 'Ga binnen 5 minuten naar een schuilkelder.'},
    'lootbox':    {'tier': 'easy', 'minutes': 5, 'need': 1, 'title': 'Buit halen', 'desc': 'Open binnen 5 minuten een lootbox.'},
    # medium
    'relay':      {'tier': 'medium', 'minutes': 8, 'title': 'Estafette', 'desc': 'Haal binnen 8 minuten 2 punten, na elkaar.'},
    'circuit':    {'tier': 'medium', 'minutes': 8, 'title': 'Rondje', 'desc': 'Haal binnen 8 minuten 3 punten in de buurt, na elkaar.'},
    'escape':     {'tier': 'medium', 'minutes': 5, 'title': 'Wegwezen'},
    'race':       {'tier': 'medium', 'minutes': 6, 'need': 500, 'title': 'Sprintje', 'desc': 'Loop 500 meter binnen 6 minuten.'},
    'keepaway':   {'tier': 'medium', 'minutes': 6, 'need': 180, 'title': 'Uit de buurt',
                   'desc': 'Blijf in totaal 3 minuten verder dan 200 m van alle hunters, binnen 6 minuten.'},
    'loot2':      {'tier': 'medium', 'minutes': 10, 'need': 2, 'title': 'Schatzoeker', 'desc': 'Open binnen 10 minuten 2 lootboxen.'},
    # hard
    'scout':      {'tier': 'hard', 'minutes': 10, 'title': 'Spion',
                   'desc': 'Je krijgt nu de plek van een hunter. Kom binnen 10 minuten binnen 100 m van hem. Lukt het niet, dan gaan er punten af!'},
    'shadow':     {'tier': 'hard', 'minutes': 10, 'need': 120, 'title': 'Schaduw',
                   'desc': 'Blijf in totaal 2 minuten binnen 150 m van een hunter, binnen 10 minuten. Niet gepakt worden!'},
    'far':        {'tier': 'hard', 'minutes': 10, 'title': 'Verre reis', 'desc': 'Ga binnen 10 minuten naar een punt ver weg op de kaart.'},
    'grandtour':  {'tier': 'hard', 'minutes': 12, 'title': 'Grote tocht', 'desc': 'Haal binnen 12 minuten 3 punten ver uit elkaar, na elkaar.'},
    'marathon':   {'tier': 'hard', 'minutes': 10, 'need': 900, 'title': 'Marathon', 'desc': 'Loop 900 meter binnen 10 minuten.'},
    'shelterhop': {'tier': 'hard', 'minutes': 8, 'title': 'Kelderhopper', 'desc': 'Ga binnen 8 minuten langs 2 schuilkelders.'},
}
ROUTE_KINDS = ('checkpoint', 'relay', 'circuit', 'far', 'grandtour', 'shelter', 'shelterhop')
WALK_KINDS = ('walk', 'race', 'marathon')
LOOT_KINDS = ('lootbox', 'loot2')
SCOUT_RADIUS_M = 100

def _mission_offer(game, me, point, cfg):
    """Three missions to choose from at a mission point: one easy, one medium, one hard (random)."""
    lat, lng = float(point['lat']), float(point['lng'])
    reach = _field_reach_m(game, lat, lng)
    loot = [b for b in get_game_lootboxes(game) if b.get('team') in ('all', 'runner')]
    hunters = _active_hunters(game)
    shelters = get_game_shelters(game)

    def allowed(kind):
        if kind in LOOT_KINDS: return bool(loot)
        if kind in ('scout', 'shadow', 'keepaway'): return bool(hunters)
        if kind == 'shelter': return bool(shelters)
        if kind == 'shelterhop': return len(shelters) >= 2
        if kind in ('grandtour', 'marathon'): return reach > 300
        return True

    out = []
    for tier in ('easy', 'medium', 'hard'):
        kind = random.choice([k for k, t in MISSION_TYPES.items() if t['tier'] == tier and allowed(k)])
        t = MISSION_TYPES[kind]
        pts = round(cfg['points'] * MISSION_TIER_FACTOR[tier] * game.multiplier_for('runner'), 2)
        o = {'tier': tier, 'kind': kind, 'tier_name': MISSION_TIER_NAME[tier], 'points': pts,
             'minutes': t['minutes'], 'title': t['title'], 'desc': t.get('desc', ''), 'need': t.get('need')}
        if kind == 'hold':
            o.update(need=cfg['hold_sec'], desc=f"Blijf {cfg['hold_sec']} seconden binnen {MISSION_HOLD_RADIUS_M} m van dit punt.")
        elif kind == 'escape':
            need = int(min(300, max(120, reach * 0.6)) // 10 * 10)
            o.update(need=need, desc=f'Kom binnen 5 minuten {need} meter van dit punt vandaan.')
        if kind == 'scout':
            o['penalty'] = pts                                         # what you lose when it fails
        out.append(o)
    return out

def _start_mission(game, me, opt, point, now):
    """Turn a chosen option into an active personal mission."""
    lat, lng = float(point['lat']), float(point['lng'])
    a = {'tier': opt['tier'], 'kind': opt['kind'], 'title': opt['title'], 'desc': opt['desc'],
         'points': opt['points'], 'penalty': opt.get('penalty') or 0, 'deadline': now + opt['minutes'] * 60,
         'started': now, 'need': opt.get('need'), 'origin': [lat, lng], 'targets': [], 'idx': 0, 'value': 0.0}
    kind = a['kind']
    here = (me.last_lat, me.last_lon) if me.last_lat is not None else (lat, lng)
    if kind == 'hold':
        a['targets'] = [[lat, lng, MISSION_HOLD_RADIUS_M]]
    elif kind in ('checkpoint', 'relay', 'circuit', 'grandtour', 'far'):
        n, lo, hi = {'checkpoint': (1, 150, 250), 'relay': (2, 150, 250), 'circuit': (3, 100, 180),
                     'grandtour': (3, 250, 400), 'far': (1, 400, 600)}[kind]
        if kind == 'far':
            reach = _field_reach_m(game, lat, lng)
            if reach <= 700:
                lo, hi = reach * 0.55, reach * 0.85
        cur = (lat, lng)
        for _ in range(n):
            cur = _spot_from(game, cur[0], cur[1], lo, hi)
            a['targets'].append([cur[0], cur[1], MISSION_TARGET_RADIUS_M])
    elif kind in ('shelter', 'shelterhop'):
        sh = sorted(get_game_shelters(game), key=lambda s: botlib.haversine(here[0], here[1], s['lat'], s['lng']))
        a['targets'] = [[s['lat'], s['lng'], s['radius']] for s in sh[:1 if kind == 'shelter' else 2]]
    elif kind in WALK_KINDS:
        a['last'] = [here[0], here[1]]
    elif kind == 'scout':
        hunters = _active_hunters(game)
        h = min(hunters, key=lambda p: botlib.haversine(here[0], here[1], p.last_lat, p.last_lon))
        a['hunter_id'] = h.user_id
        a['targets'] = [[h.last_lat, h.last_lon, SCOUT_RADIUS_M]]          # where the hunter was when it started
    return a

def _mission_view(a, now):
    """What the runner's screen needs for the active mission."""
    left = max(0, int(a['deadline'] - now))
    need = a.get('need') or 0
    kind = a['kind']
    progress, status = 0.0, ''
    targets = [{'lat': t[0], 'lng': t[1], 'radius': t[2]} for t in a['targets']]
    if kind in ('hold', 'shadow', 'keepaway'):
        progress = min(1.0, a['value'] / max(1, need)); status = f"{int(a['value'])} van {need} s"
    elif kind in WALK_KINDS:
        progress = min(1.0, a['value'] / max(1, need)); status = f"{int(a['value'])} van {need} m"
    elif kind == 'escape':
        progress = min(1.0, a['value'] / max(1, need)); status = f"{int(a['value'])} van {need} m weg"
    elif kind in LOOT_KINDS:
        progress = min(1.0, a['value'] / max(1, need)); status = f"{int(a['value'])} van {need} lootbox" + ('en' if need > 1 else '')
    elif kind in ROUTE_KINDS:
        n = len(a['targets'])
        progress = a['idx'] / max(1, n)
        status = f"Punt {min(a['idx'] + 1, n)} van {n}" if n > 1 else 'Ga naar het punt'
        targets = targets[a['idx']:a['idx'] + 1]                        # one at a time
    elif kind == 'scout':
        status = 'Hier stond de hunter. Kom binnen 100 m van hem!'
    out = {'tier': a['tier'], 'tier_name': MISSION_TIER_NAME[a['tier']], 'kind': kind, 'title': a['title'],
           'desc': a['desc'], 'points': a['points'], 'penalty': a.get('penalty') or 0, 'left': left,
           'progress': round(progress, 3), 'status': status, 'targets': targets}
    return out

def _complete_mission(game, me, user, st, key, a):
    pts = a['points']
    me.points = (me.points or 0) + pts
    user.total_points = (user.total_points or 0) + pts
    st['active'].pop(key, None)
    _save_missions(game, st)
    hub.broadcast(game.code, 'mission_done', {'user_id': me.user_id, 'codename': me.codename or user.username,
                                              'points': pts, 'tier': a['tier'], 'tier_name': MISSION_TIER_NAME[a['tier']]})
    return pts

def _fail_mission(game, me, st, key, a, why):
    """End a mission that was not done. Only the scout mission costs points (it gave away a hunter)."""
    st['active'].pop(key, None)
    pen = float(a.get('penalty') or 0)
    if pen and not me.is_caught:
        me.points = (me.points or 0) - pen
        me.user.total_points = (me.user.total_points or 0) - pen
        db.session.commit()
        msg = f"{why}: missie '{a['title']}' niet gehaald. -{_fmt_pts(pen)} punten, want je kreeg de plek van een hunter."
    else:
        msg = f"{why}: missie '{a['title']}' niet gehaald. Geen straf, zoek een nieuwe!"
    _save_missions(game, st)
    return msg

def pop_mission_note(game, user_id):
    st = _load_missions(game)
    msg = st['notes'].pop(str(user_id), None)
    if msg:
        _save_missions(game, st)
    return msg

def get_my_mission(game, me):
    """Active personal mission of a runner (after timing it out when its time is up)."""
    if not mission_config(game) or me.role != 'runner':
        return None
    st = _load_missions(game)
    key = str(me.user_id)
    a = st['active'].get(key)
    if not a:
        return None
    if me.is_caught:
        st['active'].pop(key, None); _save_missions(game, st)
        return None
    now = game.effective_elapsed
    if now > a['deadline']:
        st['notes'][key] = _fail_mission(game, me, st, key, a, 'Tijd is op')
        _save_missions(game, st)
        return None
    return _mission_view(a, now)

def mission_progress(game, me, user, lat, lon, now_ts):
    """Called on every location update of a runner. Returns what the screen needs:
    {'active': ...} for a running mission (or 'done' points when it was completed now),
    {'offer': ...} when standing at a mission point without a mission, or None."""
    cfg = mission_config(game)
    if not cfg or me.role != 'runner' or me.is_caught:
        return None
    missions = get_game_missions(game)
    st = _load_missions(game)
    key = str(me.user_id)
    now = game.effective_elapsed
    a = st['active'].get(key)
    if a:
        if now > a['deadline']:
            return {'ended': _fail_mission(game, me, st, key, a, 'Tijd is op')}
        kind = a['kind']
        done = False
        delta = max(0.0, min(15.0, now_ts - float(a.get('ts') or 0))) if a.get('was_in') else 0.0
        hunters = _active_hunters(game) if kind in ('shadow', 'keepaway', 'scout') else []
        if kind == 'hold':
            t = a['targets'][0]
            inside = botlib.haversine(lat, lon, t[0], t[1]) <= t[2]
            a['value'] = a['value'] + delta if inside else 0.0          # stepping out starts over
            a['was_in'] = inside; a['ts'] = now_ts
            done = a['value'] >= a['need']
        elif kind in WALK_KINDS:
            last = a.get('last') or [lat, lon]
            d = botlib.haversine(last[0], last[1], lat, lon)
            if 2 <= d <= 80:                                            # ignore GPS jitter and jumps
                a['value'] += d; a['last'] = [lat, lon]
            elif d > 80:
                a['last'] = [lat, lon]
            done = a['value'] >= a['need']
        elif kind in ROUTE_KINDS:
            t = a['targets'][a['idx']] if a['idx'] < len(a['targets']) else None
            if t and botlib.haversine(lat, lon, t[0], t[1]) <= t[2]:
                a['idx'] += 1
            done = a['idx'] >= len(a['targets'])
        elif kind == 'escape':
            a['value'] = max(a['value'], botlib.haversine(lat, lon, a['origin'][0], a['origin'][1]))
            done = a['value'] >= a['need']
        elif kind == 'shadow':
            ok = any(botlib.haversine(lat, lon, h.last_lat, h.last_lon) <= 150 for h in hunters)
            a['value'] = a['value'] + (delta if ok else 0.0)            # time adds up, leaving does not reset it
            a['was_in'] = ok; a['ts'] = now_ts
            done = a['value'] >= a['need']
        elif kind == 'keepaway':
            ok = all(botlib.haversine(lat, lon, h.last_lat, h.last_lon) > 200 for h in hunters)
            a['value'] = a['value'] + (delta if ok else 0.0)
            a['was_in'] = ok; a['ts'] = now_ts
            done = a['value'] >= a['need']
        elif kind == 'scout':
            target = next((h for h in hunters if h.user_id == a.get('hunter_id')), None)
            pool = [target] if target else hunters                      # that hunter, or any if he is gone
            done = any(botlib.haversine(lat, lon, h.last_lat, h.last_lon) <= SCOUT_RADIUS_M for h in pool)
        if done:
            pts = _complete_mission(game, me, user, st, key, a)
            return {'active': None, 'done': pts, 'tier_name': MISSION_TIER_NAME[a['tier']]}
        st['active'][key] = a
        _save_missions(game, st)
        return {'active': _mission_view(a, now)}
    # no active mission: standing at a mission point offers the choice
    for m in missions:
        if botlib.haversine(lat, lon, m['lat'], m['lng']) <= m['radius']:
            offer = st['offers'].get(key)
            if not offer or offer.get('point') != m['id']:
                offer = {'point': m['id'], 'options': _mission_offer(game, me, m, cfg)}
                st['offers'][key] = offer
                _save_missions(game, st)
            return {'offer': {'point': m['id'], 'options': offer['options']}}
    return None

def _use_up_point(game, st, point_id):
    point = next((m for m in st['missions'] if m['id'] == point_id), None)
    st['missions'] = [m for m in st['missions'] if m['id'] != point_id]
    if point:
        st['history'] = (st['history'] + [[point['lat'], point['lng']]])[-12:]
    for k in list(st['offers']):
        if st['offers'][k].get('point') == point_id:
            st['offers'].pop(k, None)
    _save_missions(game, st)
    hub.broadcast(game.code, 'mission_gone', {'id': point_id})
    get_game_missions(game)                                              # the next point appears somewhere else

def _mission_runner(code):
    game = Game.query.filter_by(code=code).first_or_404()
    me = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me or me.role != 'runner':
        return game, None, (jsonify(error='Alleen runners doen missies'), 403)
    if game.status != 'active' or not mission_config(game):
        return game, None, (jsonify(error='Geen missies in dit spel'), 400)
    if me.is_caught:
        return game, None, (jsonify(error='Je bent al af'), 400)
    if get_game_pause_state(game).get('active'):
        return game, None, (jsonify(error='Pauze actief'), 400)
    return game, me, None

@app.route('/api/game/<code>/mission/choose', methods=['POST'])
@login_required
def api_mission_choose(code):
    game, me, err = _mission_runner(code)
    if err: return err
    d = request.get_json(silent=True) or {}
    try:
        point_id = int(d.get('point'))
    except Exception:
        return jsonify(error='Onbekend missiepunt'), 400
    choice = d.get('tier')
    st = _load_missions(game)
    key = str(me.user_id)
    if st['active'].get(key):
        return jsonify(error='Je hebt al een missie. Maak die eerst af of stop ermee.'), 400
    point = next((m for m in st['missions'] if m['id'] == point_id), None)
    if not point:
        return jsonify(error='Deze missie is er niet meer'), 404
    if me.last_lat is None or botlib.haversine(me.last_lat, me.last_lon, point['lat'], point['lng']) > MISSION_RADIUS_M + 15:
        return jsonify(error='Je staat niet meer bij het missiepunt'), 400
    if choice == 'skip':
        _use_up_point(game, st, point_id)
        return jsonify(success=True, skipped=True, message='Missie overgeslagen. Er komt een nieuwe op een andere plek.')
    offer = st['offers'].get(key)
    opt = next((o for o in (offer or {}).get('options', []) if o['tier'] == choice), None) \
        if offer and offer.get('point') == point_id else None
    if not opt:
        return jsonify(error='Kies een missie uit de lijst'), 400
    now = game.effective_elapsed
    if opt['kind'] == 'scout' and not _active_hunters(game):
        return jsonify(error='Er is nu geen hunter met GPS. Kies een andere missie.'), 400
    a = _start_mission(game, me, opt, point, now)
    st['active'][key] = a
    st['offers'].pop(key, None)
    _use_up_point(game, st, point_id)
    return jsonify(success=True, active=_mission_view(a, now), message=f"Missie gestart: {a['title']}")

@app.route('/api/game/<code>/mission/stop', methods=['POST'])
@login_required
def api_mission_stop(code):
    game, me, err = _mission_runner(code)
    if err: return err
    st = _load_missions(game)
    key = str(me.user_id)
    a = st['active'].get(key)
    if not a:
        return jsonify(error='Je hebt geen missie'), 400
    msg = _fail_mission(game, me, st, key, a, 'Gestopt')
    return jsonify(success=True, message=msg, points=round(me.points, 2))

def mission_on_lootbox(game, me, user):
    """Lootbox missions: done when the runner opened enough lootboxes in time."""
    if not mission_config(game) or me.role != 'runner':
        return None
    st = _load_missions(game)
    key = str(me.user_id)
    a = st['active'].get(key)
    if not a or a['kind'] not in LOOT_KINDS or game.effective_elapsed > a['deadline']:
        return None
    a['value'] = float(a.get('value') or 0) + 1
    if a['value'] >= (a.get('need') or 1):
        return _complete_mission(game, me, user, st, key, a)
    st['active'][key] = a
    _save_missions(game, st)
    return None

# -- Shrinking zone (Fortnite-style) --------------------------------------------------------------
import zone as zonelib

ZONE_TICK = 5.0
ZONE_PLAYER_SEC = 600           # a phone that was silent for longer does not count: the zone goes on without it
ZONE_LOOPS = set()

def _zone_shrink_key(game_id):
    return f'zone_shrink:{game_id}'

def zone_config(game):
    """Shrinking-zone settings of a game, or None when it is off."""
    ex = get_game_extras(game)
    return zone_settings(ex, game.duration_minutes or 0, game.headstart_minutes) if ex.get('shrinking_zone') else None

def zone_settings(ex, duration_min, headstart_min):
    """The options of a game as zone.py wants them."""
    every = int(ex.get('zone_interval_min', 8)) if duration_min else 8
    return {
        'headstart_sec': int(headstart_min * 60),
        'first_sec': int(ex.get('zone_first_min', 10)) * 60,
        'interval_sec': every * 60,                                  # 0 = automatic
        'transition_min_sec': max(3, int(ex.get('zone_transition_min', 3))) * 60,
        'walk_kmh': 4, 'safety_sec': 60,
        'warning_sec': every * 30,                                   # announced halfway: time to walk to the new centre
        'step_m': int(ex.get('zone_step_m') or 0),
        'factor': math.sqrt(1.0 - int(ex.get('zone_shrink_pct', 30)) / 100.0),      # 30% = the AREA gets 30% smaller
        'min_radius_m': float(ex.get('zone_min_m') or 0),
        'spread': .25,
        'duration_sec': int(duration_min * 60),
        'final_hold_sec': 300,
    }

@app.route('/api/zone_plan')
@login_required
def api_zone_plan():
    """Shown while making a game: what the zone will do, by the very rules the game uses."""
    def num(name, default, lo, hi):
        try:
            return max(lo, min(hi, float(request.args.get(name) or default)))
        except ValueError:
            return default
    ex = {'zone_first_min': num('first', 10, 1, 120), 'zone_interval_min': num('interval', 0, 0, 60),
          'zone_transition_min': num('transition', 3, 3, 15), 'zone_min_m': num('min', 0, 0, 1000),
          **zone_step(request.args.get('step'))}
    minutes = num('duration', 120, 5, 300)                           # the same limits as new_game
    start_m = num('radius', 600, 10, 50000)                          # without a field: a circle of 600 m around the players
    rows, smallest = zonelib.plan(zone_settings(ex, minutes, min(num('headstart', 5, 0, 30), minutes // 3)), start_m)
    return jsonify(start=round(start_m), smallest=round(smallest),
                   rows=[{'warn': round(warn / 60), 'at': round(at / 60), 'radius': round(r)} for warn, at, r in rows])

def zone_state(game):
    try:
        st = json.loads(SiteSetting.get(_zone_shrink_key(game.id), '{}') or '{}')
        return st if isinstance(st, dict) else {}
    except Exception:
        return {}

def zone_info(game):
    """What a client needs to show the shrinking zone (also after a reload or late join)."""
    cfg = zone_config(game)
    if not cfg:
        return None
    st = zone_state(game)
    pending = st.get('pending')
    if pending:
        t_next = pending['at']
    else:
        now_m = zonelib.mean_radius_m((get_playfield(game) or {}).get('points') or zonelib.regular_polygon(0, 0, 600))
        t_next = zonelib.next_shrink(st, cfg, now_m, zonelib.smallest_radius(st.get('start_m') or now_m, cfg['min_radius_m']))[0]
    return {'phase': st.get('phase', 0), 'final': bool(st.get('final')),
            'next_in': None if st.get('final') else max(0, int(t_next - game.effective_elapsed)),
            'pending': ({'phase': pending['phase'], 'points': pending['points'], 'center': pending['center'], 'revision':pending.get('revision',0)}
                        if pending else None)}

def ensure_zone_playfield(game):
    """A shrinking zone needs a field. Without one, make a circle around the players."""
    pf = get_playfield(game)
    if pf:
        return pf
    spots = [(p.last_lat, p.last_lon) for p in game.players.all() if p.last_lat is not None]
    if not spots:
        return None
    lat, lng = sum(a for a, _ in spots) / len(spots), sum(b for _, b in spots) / len(spots)
    pf = {'enabled': True, 'color': 'storm', 'points': zonelib.regular_polygon(lat, lng, 600), 'forbidden': []}
    SiteSetting.set(_playfield_key(game.id), json.dumps(pf))
    return pf

def start_zone_loop(code):
    if code in ZONE_LOOPS:
        return
    import gevent
    ZONE_LOOPS.add(code)
    gevent.spawn(_zone_loop, code)

def _zone_loop(code):
    """One round every few seconds. A round that fails (busy database, odd field) never stops the zone for good."""
    import gevent
    failed = 0
    try:
        while failed < 100:                                          # only errors for 8 minutes: give up
            gevent.sleep(ZONE_TICK)
            with app.app_context():
                try:
                    if not _zone_round(code):
                        break
                    failed = 0
                except Exception:
                    db.session.rollback()
                    failed += 1
                    if failed in (1, 100):
                        app.logger.exception(f'zone round for {code} failed ({failed}x in a row)')
    finally:
        ZONE_LOOPS.discard(code)

def _zone_round(code):
    """Announce or shrink when it is time. False: the game is over or has no shrinking zone."""
    game = Game.query.filter_by(code=code).first()
    if not game or game.status != 'active':
        return False
    cfg = zone_config(game)
    if not cfg:
        return False
    if get_game_pause_state(game).get('active'):
        return True
    pf = ensure_zone_playfield(game)
    if not pf:
        return True
    spots = [{'lat': p.last_lat, 'lng': p.last_lon} for p in game.players
             if not p.is_caught and p.last_lat is not None and p.last_lon is not None
             and (datetime.utcnow() - (p.last_gps_at or p.last_seen or datetime.min)).total_seconds() < ZONE_PLAYER_SEC]
    state, events = zonelib.step(zone_state(game), game.effective_elapsed, cfg, pf['points'],
                                 forbidden=pf.get('forbidden'), players=spots)
    # Warn hidden/stale clients at most once per threshold; no coordinates in push.
    pending=state.get('pending')
    if pending:
        left=pending['at']-game.effective_elapsed
        sent=pending.setdefault('push_thresholds',[])
        due=[t for t in (120,60,30) if 0<left<=t and t not in sent]
        if due:
            sent.extend(due)
            notify_zone_push(game, f'zone-{pending["phase"]}', f'Nieuwe zone over ongeveer {max(1,math.ceil(left))} seconden. Open het spel en ga via veilige paden naar de oranje zone.')
    # Both changes in one transaction (SiteSetting.set commits immediately).
    def stage_setting(key, value):
        row = db.session.get(SiteSetting, key)
        if row: row.value = value
        else: db.session.add(SiteSetting(key=key, value=value))
    stage_setting(_zone_shrink_key(game.id), json.dumps(state))
    for kind, info in events:
        if kind == 'shrink':
            pf = {**pf, 'points': info['points']}
            stage_setting(_playfield_key(game.id), json.dumps(pf))
    db.session.commit()
    for kind, info in events:
        if kind == 'warn':
            hub.broadcast(code, 'zone_warning', info)
            notify_zone_push(game, f'zone-{info["phase"]}', 'Er komt een kleinere zone. Open het spel om de kaart en looptijd te bekijken.')
        elif kind == 'shrink':
            log_activity('zone_shrunk', f"phase {info['phase']}", game_id=game.id)
            db.session.commit()
            hub.broadcast(code, 'zone_shrunk', info)
            notify_zone_push(game, f'zone-{info["phase"]}', 'De nieuwe zone is actief. Open het spel en controleer of je veilig binnen de groene grens bent.')
        elif kind == 'cancel':
            hub.broadcast(code,'zone_cancelled',info)
        elif kind == 'final':
            hub.broadcast(code, 'zone_final', info)
    return True

# -- Bots -----------------------------------------------------------------------
import bots as botlib

BOT_NAMES = ['Kees', 'Mira', 'Sven', 'Noor', 'Daan', 'Fenna', 'Bram', 'Lotte']
MAX_BOTS = len(BOT_NAMES)
BOT_TICK = 2.0                                           # seconds between bot moves
BOT_TIME_SCALE = 1.0                                     # tests run the clock faster than real time
BOT_CATCH_M = 6                                          # bot reach: the map grid is 6 m, so 2 m (human rule) is not reachable for a bot
OVERPASS_URL = os.environ.get('OVERPASS_URL') or 'https://overpass-api.de/api/interpreter'
TERRAIN_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'instance', 'terrain')
BOT_LOOPS = set()

def get_bot_user(name):
    """Shared computer-player account (created on first use). Cannot log in: random password, no e-mail."""
    username = f'Bot {name}'
    u = User.query.filter_by(username=username).first()
    if u and not u.is_bot:
        return None                       # a human already took that name
    if not u:
        import secrets
        u = User(username=username, is_bot=True, email_verified=True)
        u.set_password(secrets.token_hex(24))
        db.session.add(u); db.session.commit()
    return u

def bot_players(game):
    return [p for p in game.players.all() if p.user and p.user.is_bot]

@app.route('/api/game/<code>/bots', methods=['POST'])
@login_required
def api_add_bots(code):
    game = Game.query.filter_by(code=code).first_or_404()
    if game.creator_id != current_user.id:
        return jsonify(error='Alleen de spelmaker kan bots toevoegen'), 403
    if game.status != 'lobby':
        return jsonify(error='Bots kunnen alleen vóór de start worden toegevoegd'), 400
    d = request.get_json(silent=True) or {}
    role = d.get('role')
    if role not in ('hunter', 'runner'):
        return jsonify(error='Kies Hunter of Runner'), 400
    difficulty = d.get('difficulty') or game.difficulty or 'medium'
    if difficulty == 'custom': difficulty='medium'
    if difficulty not in ('easy','medium','hard'):
        return jsonify(error='Kies een geldige bot-moeilijkheid'),400
    pace = d.get('pace') or 'auto'
    if pace not in ('auto','slow','walk','jog'):
        return jsonify(error='Kies een geldig bot-tempo'),400
    pace = botlib.DEFAULT_PACE[difficulty] if pace=='auto' else pace
    try:
        count = max(1, min(3, int(d.get('count', 1))))
    except (TypeError, ValueError):
        count = 1
    me = GamePlayer.query.filter_by(game_id=game.id, user_id=current_user.id).first()
    if not me or me.last_lat is None or me.last_lon is None:
        return jsonify(error='Zet eerst je eigen GPS aan: de bots starten in de buurt van jou.'), 400
    existing = bot_players(game)
    if len(existing) + count > MAX_BOTS:
        return jsonify(error=f'Maximaal {MAX_BOTS} bots per spel'), 400
    taken = {p.user.username for p in existing}
    added = []
    for name in BOT_NAMES:
        if len(added) >= count:
            break
        if f'Bot {name}' in taken:
            continue
        u = get_bot_user(name)
        if not u or GamePlayer.query.filter_by(game_id=game.id, user_id=u.id).first():
            continue
        gp = GamePlayer(game_id=game.id, user_id=u.id, role=role, codename=assign_codename(role, game.id),
                        is_ready=True, gps_enabled=True, camera_enabled=True, last_lat=me.last_lat,
                        last_lon=me.last_lon, last_accuracy=5.0, last_seen=datetime.utcnow(),
                        offline_uses_left=game.offline_uses, bot_difficulty=difficulty, bot_pace=pace)
        db.session.add(gp); db.session.commit()
        added.append(gp)
        hub.broadcast(code, 'player_joined', {'user_id': u.id, 'username': u.username, 'codename': gp.codename, 'role': role, 'is_bot': True, 'bot_difficulty': difficulty, 'bot_pace': pace})
    log_activity('bots_added', f'{len(added)}x {role} in {code}', user_id=current_user.id, game_id=game.id)
    return jsonify(success=True, added=len(added))

@app.route('/api/game/<code>/bots/remove', methods=['POST'])
@login_required
def api_remove_bot(code):
    game = Game.query.filter_by(code=code).first_or_404()
    if game.creator_id != current_user.id or game.status != 'lobby':
        return jsonify(error='Niet toegestaan'), 403
    uid = (request.get_json(silent=True) or {}).get('user_id')
    gp = GamePlayer.query.filter_by(game_id=game.id, user_id=uid).first()
    if not gp or not gp.user.is_bot:
        return jsonify(error='Geen bot'), 404
    db.session.delete(gp); db.session.commit()
    hub.broadcast(code, 'player_left', {'user_id': uid})
    return jsonify(success=True)

def bot_catch(game, hunter, runner):
    """A bot hunter tags a runner (same distance and timing rules as a human hunter, no user statistics)."""
    if runner.is_caught or hit_protected(runner): return
    left = subtract_life(runner)
    if left:
        db.session.commit()
        hub.broadcast(game.code, 'life_hit', {'user_id': runner.user_id, 'lives': left,
                      'max_lives': player_max_lives(runner), 'by': hunter.user_id})
        return
    runner.is_caught = True
    runner.caught_by = hunter.user_id
    runner.caught_at = datetime.utcnow()
    runner.real_name_revealed = True
    hunter.points = (hunter.points or 0) + 10 * game.multiplier_for('hunter')
    db.session.commit()
    hub.broadcast(game.code, 'runner_caught', {
        'runner_id': runner.user_id, 'runner_codename': runner.codename, 'runner_username': runner.user.username,
        'caught_by': hunter.user.username, 'caught_by_codename': hunter.codename,
    })
    if GamePlayer.query.filter_by(game_id=game.id, role='runner', is_caught=False).count() == 0:
        finish_game(game, 'all_caught')

def start_bot_loop(code):
    """Start the bot simulation for a running game (once)."""
    if code in BOT_LOOPS:
        return
    import gevent
    BOT_LOOPS.add(code)
    gevent.spawn(_bot_loop, code)

def resume_bot_games():
    """After a server restart: pick up running games that have bots."""
    with app.app_context():
        for g in Game.query.filter_by(status='active').all():
            if bot_players(g):
                start_bot_loop(g.code)
            if zone_config(g):
                start_zone_loop(g.code)

def _bot_loop(code):
    import gevent
    pool = gevent.get_hub().threadpool          # heavy work (map download, routes) runs in a thread, never blocks the server
    rng = random.Random()
    try:
        with app.app_context():
            game = Game.query.filter_by(code=code).first()
            if not game or game.status!='active' or not bot_players(game):
                return
            pf = get_playfield(game)
            pf_pts = [(p['lat'], p['lng']) for p in pf['points']] if pf else None
            forbidden = (pf or {}).get('forbidden') or []
            humans = [(p.last_lat, p.last_lon) for p in game.players.all()
                      if not p.user.is_bot and p.last_lat is not None]
            pts = (pf_pts or []) + humans
            if not pts:
                return
            bbox = botlib.bbox_of(pts, margin_m=250 if pf_pts else 700)
            difficulty = game.difficulty or 'medium'
            for gp in bot_players(game):
                gp.gps_enabled=False;gp.last_lat=gp.last_lon=None
            db.session.commit()
        terrain = pool.spawn(botlib.load_terrain, bbox, OVERPASS_URL, pf_pts, TERRAIN_CACHE_DIR, None, forbidden).get()
        while terrain.degraded:
            hub.broadcast(code, 'bot_notice', {'message': 'Loopkaart tijdelijk niet beschikbaar. Bots wachten op kaartdata.'})
            with app.app_context():
                game=Game.query.filter_by(code=code).first()
                if not game or game.status!='active': return
                for gp in bot_players(game):
                    gp.gps_enabled=False
                    gp.last_lat=gp.last_lon=None
                db.session.commit()
            gevent.sleep(30)
            with app.app_context():
                game=Game.query.filter_by(code=code).first()
                if not game or game.status!='active': return
                pf=get_playfield(game)
                pf_pts=[(p['lat'],p['lng']) for p in pf['points']] if pf else None
                forbidden=(pf or {}).get('forbidden') or []
                humans=[(p.last_lat,p.last_lon) for p in game.players.all() if not p.user.is_bot and p.last_lat is not None and p.last_lon is not None]
                pts=(pf_pts or [])+humans
                if pts: bbox=botlib.bbox_of(pts,margin_m=250 if pf_pts else 700)
            terrain=pool.spawn(botlib.load_terrain,bbox,OVERPASS_URL,pf_pts,TERRAIN_CACHE_DIR,None,forbidden).get()

        states = {}
        field_sig = None
        with app.app_context():
            game = Game.query.filter_by(code=code).first()
            centre = None
            if humans:
                centre = terrain.to_xy(sum(h[0] for h in humans) / len(humans), sum(h[1] for h in humans) / len(humans))
            for gp in bot_players(game):
                cell = terrain.random_walkable(rng, near=centre, min_m=120, max_m=400) if centre else None
                cell = cell or terrain.random_walkable(rng)
                if not cell: # sparse paths: choose any mapped cell without guessing open ground
                    choices=[i for i,c in enumerate(terrain.cost) if c]
                    if choices:
                        i=rng.choice(choices);cell=(i%terrain.w,i//terrain.w)
                if not cell:
                    gp.gps_enabled=False;gp.last_lat=gp.last_lon=None
                    continue
                lat, lon = terrain.to_latlon(*cell)
                gp.last_lat, gp.last_lon, gp.last_seen = lat, lon, datetime.utcnow()
                gp.last_gps_at = gp.last_seen
                gp.gps_enabled=True
                states[gp.user_id] = botlib.Bot(gp.user_id, gp.role, lat, lon, gp.bot_difficulty or difficulty, pace=gp.bot_pace)
            db.session.commit()

        while True:
            gevent.sleep(BOT_TICK)
            with app.app_context():
                game = Game.query.filter_by(code=code).first()
                if not game or game.status != 'active':
                    break
                if get_game_pause_state(game).get('active'):
                    continue
                pf_now = get_playfield(game)
                sig = json.dumps(pf_now, sort_keys=True) if pf_now else None
                if sig != field_sig:                                   # the zone shrank: bots must stay inside the new one
                    field_sig = sig
                    botlib.apply_field(terrain, [(p['lat'], p['lng']) for p in pf_now['points']] if pf_now else None, (pf_now or {}).get('forbidden'))
                    for state in states.values():
                        state.set_route([])
                        state.replan_at=0
                now = time.time() * BOT_TIME_SCALE
                players = game.players.all()
                hunters = [(p.last_lat, p.last_lon) for p in players
                           if p.role == 'hunter' and not p.is_caught and p.last_lat is not None]
                prey = [(p, (p.last_lat, p.last_lon)) for p in players
                        if p.role == 'runner' and not p.is_caught and not p.is_offline and not p.is_paused
                        and p.last_lat is not None]
                headstart_over = game.is_headstart_over
                for gp in players:
                    bot = states.get(gp.user_id)
                    if not bot or gp.is_caught:
                        continue
                    if gp.role == 'hunter' and not headstart_over:
                        gp.last_seen = gp.last_gps_at = datetime.utcnow()          # hunters wait for the head start to end
                        continue
                    others = [ll for _, ll in prey] if gp.role == 'hunter' else [h for h in hunters if h != (bot.lat, bot.lon)]
                    if not terrain.at(*terrain.to_xy(bot.lat, bot.lon)):
                        # A shrinking field can strand a bot. Snap only to mapped walkable ground,
                        # never award distance or a catch for this corrective relocation.
                        cell=terrain.nearest_walkable(*terrain.to_xy(bot.lat,bot.lon))
                        if not cell: continue
                        bot.lat,bot.lon=terrain.to_latlon(*cell)
                        bot.set_route([]);bot.replan_at=0
                        gp.last_lat,gp.last_lon=bot.lat,bot.lon
                        gp.last_seen=gp.last_gps_at=datetime.utcnow()
                        continue
                    if now >= bot.replan_at:
                        pool.spawn(botlib.plan, terrain, bot, others, now).get()
                    moved = bot.walk(BOT_TICK * BOT_TIME_SCALE)
                    gp.last_lat, gp.last_lon = bot.lat, bot.lon
                    gp.last_accuracy, gp.last_speed_ms = 5.0, bot.last_speed
                    gp.last_seen = gp.last_gps_at = datetime.utcnow()
                    gp.gps_enabled = True
                    gp.distance = (gp.distance or 0) + moved
                    if gp.role == 'hunter' and game.progress_pct >= catch_min_progress(game):
                        for runner, ll in prey:
                            if botlib.haversine(bot.lat, bot.lon, ll[0], ll[1]) <= max(CATCH_MAX_DISTANCE_M, BOT_CATCH_M) and not runner.is_caught and botlib.segment_clear(terrain,(bot.lat,bot.lon),ll):
                                db.session.commit()
                                bot_catch(game, gp, runner)
                                break
                db.session.commit()
    except Exception:
        app.logger.exception(f'bot loop for {code} crashed')
    finally:
        BOT_LOOPS.discard(code)

# â”€â”€ Static files â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.route('/uploads/<fn>')
def uploaded_file(fn): return send_from_directory(app.config['UPLOAD_FOLDER'], fn)
@app.route('/audio/<fn>')
def audio_file(fn): return send_from_directory(AUDIO_FOLDER, fn)
IMG_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'img')
# Older databases point at files that were never uploaded; map them to the shipped defaults.
IMG_ALIASES = {'logo_default.png': 'logo_round.png'}

@app.route('/backgrounds/<fn>')
def bg_file(fn):
    # Site logo / background are chosen in the admin portal and live in the (volume-mounted)
    # backgrounds folder. If the file is missing there, fall back to the images shipped in
    # static/img instead of serving a broken image.
    pack = season_art_archive(fn)
    if pack:
        return serve_season_member(pack, fn, 'image/webp', 86400)
    if fn.startswith(('vx-christmas-', 'vx-season-')) and os.path.isfile(os.path.join(IMG_FOLDER, fn)):
        return send_from_directory(IMG_FOLDER, fn)
    if os.path.isfile(os.path.join(app.config['BG_FOLDER'], os.path.basename(fn))):
        return send_from_directory(app.config['BG_FOLDER'], fn)
    fallback = IMG_ALIASES.get(fn, fn)
    if os.path.isfile(os.path.join(IMG_FOLDER, os.path.basename(fallback))):
        return send_from_directory(IMG_FOLDER, fallback)
    return ('', 404)
@app.route('/static/sfx/seasonal/v1/<slug>/<event>.mp3')
def seasonal_audio_file(slug, event):
    path = season_audio_path(slug, event)
    if not path:
        return ('', 404)
    if event == 'site_music':
        return send_from_directory(os.path.dirname(path), 'site_music.mp3', max_age=31536000)
    return serve_season_member(path, event + '.mp3', 'audio/mpeg', 31536000)

@app.route('/handleiding')
def handleiding():
    return render_template('handleiding.html')
@app.route('/gps_test')
@login_required
def gps_test(): return render_template('gps_test.html')
@app.route('/gps_help')
def gps_help(): return render_template('gps_help.html')

# â”€â”€ Init â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def ensure_column(table, column, coltype):
    """Lightweight SQLite auto-migration: add a column if it's missing.
    There's no Alembic in this project, so db.create_all() alone won't pick up
    new columns on tables that already exist - this keeps existing deployments
    in sync when a model gains a field."""
    try:
        existing = {row[1] for row in db.session.execute(sql_text(f'PRAGMA table_info({table})'))}
        if column not in existing:
            db.session.execute(sql_text(f'ALTER TABLE {table} ADD COLUMN {column} {coltype}'))
            db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception(f"ensure_column failed for {table}.{column}")

def init_db():
    with app.app_context():
        db.create_all()
        ensure_column('post', 'audio_filename', 'VARCHAR(256)')
        ensure_column('user', 'requires_email_verification', 'BOOLEAN DEFAULT 0')
        ensure_column('user', 'is_bot', 'BOOLEAN DEFAULT 0')
        ensure_column('user', 'is_guest', 'BOOLEAN DEFAULT 0')
        ensure_column('user', 'guest_game_id', 'INTEGER')
        for col, typ in (('max_lives', 'INTEGER'), ('lives_left', 'INTEGER'), ('last_hit_at', 'DATETIME'), ('last_shot_at', 'DATETIME')):
            ensure_column('game_player', col, typ)
        ensure_column('game', 'hunter_multiplier', 'FLOAT')
        ensure_column('game', 'runner_multiplier', 'FLOAT')
        ensure_column('game_player', 'persona_id', 'INTEGER')
        ensure_column('game_player', 'last_gps_at', 'DATETIME')
        ensure_column('game_player', 'bot_difficulty', 'VARCHAR(8)')
        ensure_column('game_player', 'bot_pace', 'VARCHAR(8)')
        ensure_column('theme_persona', 'kind', 'VARCHAR(8)')
        ensure_column('theme_persona', 'gender', 'VARCHAR(8)')
        for col, typ in (('accent', 'VARCHAR(9)'), ('bg_color', 'VARCHAR(9)'), ('font_head', 'VARCHAR(40)'),
                         ('font_body', 'VARCHAR(40)'), ('radius', 'INTEGER'), ('bg_image', 'VARCHAR(200)'),
                         ('bg_overlay', 'INTEGER'), ('logo', 'VARCHAR(200)'),
                         ('font_head_file', 'VARCHAR(120)'), ('font_body_file', 'VARCHAR(120)')):
            ensure_column('sound_theme', col, typ)
        os.makedirs(AUDIO_FOLDER, exist_ok=True)
        os.makedirs(SOUND_FOLDER, exist_ok=True)
        if not SiteSetting.get('site_logo'):
            SiteSetting.set('site_logo', 'logo_round.png')
        if not SiteSetting.get('site_bg_overlay'):
            SiteSetting.set('site_bg_overlay', '0.75')
        # Seed initial changelog if empty
        if Changelog.query.count() == 0:
            entries = [
                Changelog(version='1.0.0', title='Eerste release', type='feature',
                          body='â€¢ VenTrax platform gelanceerd\nâ€¢ VenTrax: GPS-gebaseerd jachtspel\nâ€¢ Hunter vs Runner gameplay\nâ€¢ Real-time satellietkaart\nâ€¢ Foto feed tijdens spel'),
                Changelog(version='1.1.0', title='Lobby & WebSocket fix', type='fix',
                          body='â€¢ WebSocket crash opgelost (flask-sock â†’ gevent-websocket)\nâ€¢ Nieuwe spelers verschijnen nu direct in lobby\nâ€¢ GPS toestemming vÃ³Ã³r start'),
                Changelog(version='1.2.0', title='Spel UI verbeterd', type='update',
                          body='â€¢ Fullscreen kaart op mobiel\nâ€¢ Schuilnamen (codenames) per speler\nâ€¢ 5-seconden countdown bij start\nâ€¢ Noodknop toegevoegd\nâ€¢ QR code voor lobby'),
                Changelog(version='1.3.0', title='Game dashboard fixes', type='fix',
                          body='â€¢ Navigatiebalk verwijderd tijdens spel\nâ€¢ Camera knoppen werken nu correct\nâ€¢ Hunter acties via klik op runner (target/pakken)\nâ€¢ Chat werkt en toont berichten\nâ€¢ Runner gepakt â†’ iedereen ziet melding\nâ€¢ Panel toggle (nogmaals klikken = sluiten)'),
                Changelog(version='1.4.0', title='Reports, Changelog & Anti-cheat', type='feature',
                          body='â€¢ Meldingssysteem voor bugs, tips en valsspelen\nâ€¢ Activiteitenlog voor admins\nâ€¢ Changelog pagina\nâ€¢ Snelheidspenalty verbeterd\nâ€¢ Disclaimer veilig spelen\nâ€¢ Admin TODO overzicht'),
                Changelog(version='1.5.0', title='VenTrax platform en spelcatalogus', type='feature',
                          body='â€¢ VenTrax is nu het platform voor meerdere speltypes\nâ€¢ Classic is het eerste GPS jachtspel\nâ€¢ Nieuwe platform homepage met spel-keuze\nâ€¢ Leaderboard prominent bovenaan homepage'),
            ]
            for e in entries:
                db.session.add(e)
            db.session.commit()
        if not Changelog.query.filter_by(version='1.6.0').first():
            db.session.add(Changelog(version='1.6.0', title='Codex herstelronde VenTrax', type='fix',
                          body='â€¢ Nieuw spel rolselectie en difficulty presets hersteld\nâ€¢ QR-code gebruikt logo_round.png\nâ€¢ Foto-upload foutmeldingen verbeterd\nâ€¢ Target, catch en naam raden robuuster\nâ€¢ Offline countdowns, chat badges en snelheid waarschuwing verbeterd\nâ€¢ Eindmail met fotoâ€™s, chat en standen toegevoegd\nâ€¢ Dashboard badges toegevoegd'))
            db.session.commit()
        if not Changelog.query.filter_by(version='1.6.1').first():
            db.session.add(Changelog(version='1.6.1', title='Dashboard hotfix en Binnenkort', type='fix',
                          body='â€¢ Dashboard 500 error opgelost\nâ€¢ Binnenkort-sectie toegevoegd voor spelers\nâ€¢ Nieuwe spelideeÃ«n toegevoegd: De Avonturier, Escape City en Player vs Player\nâ€¢ Extraâ€™s en speelveld zichtbaar gemaakt als toekomstige VenTrax uitbreiding'))
            db.session.commit()
        if not Changelog.query.filter_by(version='1.6.2').first():
            db.session.add(Changelog(version='1.6.2', title='Speelveld instellen Prio 1', type='feature',
                          body='- Spelmaker kan bij Nieuw Spel een speelveld tekenen op de kaart\n- Speelveld sluit automatisch vanaf 3 punten\n- Buitengebied-kleur toegevoegd: Radiation, Storm, Nuclear en Heat\n- Speelveld wordt per game opgeslagen en in het spel getoond\n- Kaart wordt begrensd tot speelveld plus buffer\n- Extra speelelementen verplaatst naar Prio 2'))
            db.session.commit()
        if not Changelog.query.filter_by(version='1.6.3').first():
            db.session.add(Changelog(version='1.6.3', title='Admin knop desktop hotfix', type='fix',
                          body='- Admin knop in de desktop navigatie is weer een directe link naar het Admin Panel\n- Admin dropdown blijft beschikbaar voor Admin TODO, activiteitenlog, meldingen en changelog beheer'))
            db.session.commit()
        if not Changelog.query.filter_by(version='1.6.4').first():
            db.session.add(Changelog(version='1.6.4', title='Spel verlaten en nieuwe hunter', type='fix',
                          body='- Spel Verlaten stopt het spel als er geen hunter of runner meer overblijft\n- Als de enige hunter vertrekt en er minimaal 2 runners zijn, wordt automatisch een runner gekozen als nieuwe hunter\n- Spelers krijgen hiervan direct een melding in beeld'))
            db.session.commit()
        if not Changelog.query.filter_by(version='1.6.5').first():
            db.session.add(Changelog(version='1.6.5', title='Speelveld bewaren in profiel', type='fix',
                          body='- Speelveld wordt automatisch opgeslagen bij het profiel van de spelmaker\n- Nieuw Spel laadt het laatst opgeslagen speelveld automatisch opnieuw\n- Eerder gemaakte speelvelden worden als fallback uit recente spellen teruggehaald'))
            db.session.commit()
        if not Changelog.query.filter_by(version='1.6.6').first():
            db.session.add(Changelog(version='1.6.6', title='Extra instellingen en Hunter difficulty', type='update',
                          body='- Moeilijkheidsgraad aangepast vanuit Hunter-oogpunt\n- Custom start nu op x1.25\n- Extra opties zoals dropboxes, landmijn, laser, tripwire, hacker, glitch en echo zijn aanvinkbaar bij Nieuw Spel\n- Lobby toont uitleg over gekozen extra opties\n- Buiten het speelveld is de gekleurde wolkenlaag ondoorzichtiger\n- Prio-labels en dubbele speelveldkleur verwijderd uit Nieuw Spel'))
            db.session.commit()
        if not Changelog.query.filter_by(version='2.0.0').first():
            db.session.add(Changelog(version='2.0.0', title='VenTrax v2.0 gameplay powers', type='feature',
                          body='- Class powers met cooldown toegevoegd\n- Dropboxes kunnen geopend worden en geven punten/effecten\n- Landmijnen, laser detectie en tripwires werken als GPS-triggers\n- Bomexpert kan landmijnen ontmantelen\n- Hacker, Echo en Glitch werken als echte powers\n- Spelstijl presets zoals Classic, Adventure, Battlefield en Shadow Ops toegevoegd'))
            db.session.commit()
        if not Changelog.query.filter_by(version='2.3.0').first():
            db.session.add(Changelog(version='2.3.0', title='VenTrax naam en veilige 2.2.6/2.2.7 herintroductie', type='fix',
                          body='- Projectmap en documentatie hernoemd naar VenTrax\n- 2.2.6 admin TODO en spelencatalogus veilig meegenomen\n- 2.2.7 badge/timer/tip fixes veilig meegenomen zonder countdown-engine te vervangen\n- Countdown en tips blijven op de stabiele 2.2.2 basis\n- Databasebestandsnaam blijft venfaye.db voor compatibiliteit'))
            db.session.commit()
        if not Changelog.query.filter_by(version='2.3.1').first():
            db.session.add(Changelog(version='2.3.1', title='Speelveld marge, target overlay en laatste speler', type='fix',
                          body='- Runners zien tijdens voorsprong de kaart met compacte teller\n- Buiten speelveld heeft nu 5 meter GPS-marge en een levensbalk\n- Te lang buiten het speelveld betekent af en kan het spel stoppen\n- Target overlay voor runners is fullscreen vastgezet\n- Hunters zien target countdown\n- Laatste actieve speler wint alleen als minimaal 75% van de speeltijd voorbij is'))
            db.session.commit()
        if not Changelog.query.filter_by(version='2.3.2').first():
            db.session.add(Changelog(version='2.3.2', title='Missieverslag, fotos en chatkanalen', type='update',
                          body='- Eindscherm toont status zoals resultaat, afstand, offline en targetgebruik\n- Missieverslag per mail bevat nu spelstatus per speler\n- Fotos worden inline en als bijlage meegestuurd waar mogelijk\n- Chat is gescheiden per Team, Globaal en Proxy\n- Teamchat toont echte naam; Globaal en Proxy tonen schuilnaam'))
            db.session.commit()
        if not Changelog.query.filter_by(version='2.3.3').first():
            db.session.add(Changelog(version='2.3.3', title='P0 lobby, GPS, countdown en chat hotfix', type='fix',
                          body='- Oude open spellen worden opgeschoond of afgesloten voordat je join/new game gebruikt\n- Bestaand geldig spel stuurt direct door naar lobby of game\n- GPS weigeren in lobby haalt speler uit het spel\n- Start vereist echte GPS-fix uit de lobby\n- QR scanner opent camera via join?scan=1\n- Powers zijn geblokkeerd tot na de voorsprong\n- Countdown ruimt zichzelf op en forceert refresh naar actieve game\n- Offline teller staat onder de offlineknop\n- Chat-rendering robuuster gemaakt\n- Mail toont foto via publieke upload-link plus bijlage waar mogelijk'))
            db.session.commit()
        # Seed sound themes. Halloween is the default; switch it in Admin > Geluiden.
        if SoundTheme.query.count() == 0:
            db.session.add(SoundTheme(slug='klassiek', name='Klassiek', skin='classic', is_default=True,
                                      description='OLED-zwart met donkerrood. Basis voor nieuwe thema\'s.'))
            db.session.add(SoundTheme(slug='halloween', name='Halloween', skin='halloween', is_default=False,
                                      description='Enge sfeer: hartslag, gefluister en dreigende geluiden.'))
            db.session.commit()
        if not SiteSetting.get('migr_themes_v1'):
            # Seasonal themes: Klassiek-based, each with its own colours and fonts (sounds/pictures per theme in Admin)
            extra = [
                ('pasen', 'Pasen', 'Frisse lentekleuren: eieren zoeken, zacht groen en geel.', '#a3e635', '#060a05', 'Outfit', 'DM Sans'),
                ('sinterklaas', 'Sinterklaas', 'Pakjesavond: rood en goud, met pepernoten-sfeer.', '#dc2626', '#0b0505', 'Cinzel', 'DM Sans'),
                ('kerst', 'Kerst', 'Warm donkergroen met rood en goud.', '#22c55e', '#030a06', 'Playfair Display', 'DM Sans'),
                ('oudennieuw', 'Oud & Nieuw', 'Goud op zwart, vuurwerksfeer.', '#eab308', '#05050a', 'Bebas Neue', 'DM Sans'),
                ('koningsdag', 'Koningsdag', 'Oranje feest.', '#f97316', '#0a0603', 'Montserrat', 'DM Sans'),
                ('zomer', 'Zomer', 'Zonnig blauw voor lange avonden.', '#0ea5e9', '#030a10', 'Sora', 'DM Sans'),
                ('neon', 'Neon Cyber', 'Cyaan en magenta, sciencefiction.', '#22d3ee', '#04040c', 'Orbitron', 'DM Sans'),
            ]
            for slug, name, desc, acc, bgc, fh, fb in extra:
                if not SoundTheme.query.filter_by(slug=slug).first():
                    db.session.add(SoundTheme(slug=slug, name=name, description=desc, skin='classic', accent=acc, bg_color=bgc,
                                              font_head=fh, font_body=fb, radius=12, bg_overlay=82))
            db.session.commit()
            SiteSetting.set('migr_themes_v1', '1')
        # Add new adventure packs to existing installations as well as fresh databases.
        # Keep the selected default, custom theme metadata and earlier deletions intact.
        if not SiteSetting.get('migr_gaming_film_2026'):
            extra = [
                ('gaming', 'Gaming', 'Speelse arcade-avonturen met sterren, power-ups en retro gamegeluiden.', '#a3e635', '#09162d', 'Oxanium'),
                ('film', 'Filmavontuur', 'Op avontuur in een filmwereld met schijnwerpers, filmpremières en heldenmuziek.', '#f7b84b', '#071c24', 'Outfit'),
            ]
            for slug, name, desc, acc, bgc, fh in extra:
                if not SoundTheme.query.filter_by(slug=slug).first():
                    db.session.add(SoundTheme(slug=slug, name=name, description=desc, skin='classic', accent=acc, bg_color=bgc,
                                              font_head=fh, font_body='DM Sans', radius=18, bg_overlay=55, is_default=False))
            # SiteSetting.set commits the inserts and migration marker together.
            SiteSetting.set('migr_gaming_film_2026', '1')
        if not SiteSetting.get('migr_personas_v1'):
            hw = SoundTheme.query.filter_by(slug='halloween').first()
            if hw:
                for i, (role, name, blurb, icon) in enumerate([
                        ('hunter', 'Leatherface', 'Zwaar, ruw en onstopbaar.', 'fa-skull'),
                        ('hunter', 'Ghostface', 'Belt je op en jaagt in stilte.', 'fa-ghost'),
                        ('runner', 'Sidney', 'De Final Girl: slim en niet klein te krijgen.', 'fa-person-running')]):
                    if not ThemePersona.query.filter_by(theme_id=hw.id, name=name).first():
                        db.session.add(ThemePersona(theme_id=hw.id, role=role, name=name, blurb=blurb, icon=icon, sort_order=i))
                db.session.commit()
            SiteSetting.set('migr_personas_v1', '1')
        if not SiteSetting.get('migr_personas_v2'):
            hw = SoundTheme.query.filter_by(slug='halloween').first()
            if hw:
                add_personas_from_rows(hw, parse_persona_table(HALLOWEEN_PERSONAS_OLD))
                db.session.commit()
            SiteSetting.set('migr_personas_v2', '1')
        if not SiteSetting.get('migr_personas_v3'):
            # 5 good guys, 5 bad guys, 5 good girls, 5 bad girls; characters without a picture that are not in that list go
            for pr in ThemePersona.query.filter(ThemePersona.kind.is_(None)).all():
                pr.kind = persona_kind(pr)
            hw = SoundTheme.query.filter_by(slug='halloween').first()
            if hw:
                keep = parse_persona_table(HALLOWEEN_PERSONAS)
                names = {r['name'] for r in keep}
                for r in keep:
                    ex = ThemePersona.query.filter_by(theme_id=hw.id, name=r['name']).first()
                    if ex:
                        ex.kind, ex.gender, ex.role = r['kind'], r['gender'], ('hunter' if r['kind'] == 'bad' else 'runner')
                        ex.blurb = r['blurb']
                add_personas_from_rows(hw, keep)
                for pr in ThemePersona.query.filter_by(theme_id=hw.id).all():
                    if pr.name not in names and not pr.image:
                        GamePlayer.query.filter_by(persona_id=pr.id).update({'persona_id': None})
                        db.session.delete(pr)
            db.session.commit()
            SiteSetting.set('migr_personas_v3', '1')
        if not SiteSetting.get('migr_christmas_2026'):
            kerst = SoundTheme.query.filter_by(slug='kerst').first()
            if kerst is None:
                kerst = SoundTheme(slug='kerst', name='Kerst', is_default=False, accent='#d1a947',
                                   bg_color='#071610', font_head='Playfair Display', font_body='DM Sans')
                db.session.add(kerst); db.session.flush()
            if kerst.skin == 'classic':
                kerst.skin = 'christmas'
            if not kerst.bg_image:
                kerst.bg_image = 'vx-christmas-bg.webp'
                kerst.bg_overlay = 66
            db.session.commit()
            rows = [
                ('good','Kerstwachter','guy','Houdt het dorp veilig.','vx-christmas-hunter.webp'),
                ('good','Sneeuwster','girl','Spoort de verdwenen pakjes op.','vx-christmas-hunter.webp'),
                ('good','Winterwachter','guy','Volgt de sporen in de sneeuw.','vx-christmas-hunter.webp'),
                ('bad','Pakjespiet','guy','Een snelle pakjesverzamelaar.','vx-christmas-runner.webp'),
                ('bad','Kerstelf','girl','Verdwijnt tussen de dennen.','vx-christmas-runner.webp'),
                ('bad','Rendier','guy','Vindt een slimme weg naar de eindstreep.','vx-christmas-runner.webp'),
            ]
            if not ThemePersona.query.filter_by(theme_id=kerst.id).count():
                for order,(kind,name,gender,blurb,imgfile) in enumerate(rows):
                    db.session.add(ThemePersona(theme_id=kerst.id, role='hunter' if kind=='good' else 'runner',
                                    kind=kind, gender=gender, name=name, blurb=blurb, image=imgfile, sort_order=order))
            db.session.commit()
            for key, filename in ((f'img_soundtheme_{kerst.id}', 'vx-christmas-bg.webp'),
                                  ('img_role_hunter', 'vx-christmas-hunter.webp'), ('img_role_runner', 'vx-christmas-runner.webp')):
                scope = _img_setting(key, None if key.startswith('img_soundtheme_') else kerst.id)
                if SiteSetting.get(scope) is None:
                    SiteSetting.set(scope, filename)
            SiteSetting.set('migr_christmas_2026', '1')
        if not SiteSetting.get('migr_christmas_cartoon_2026'):
            kerst=SoundTheme.query.filter_by(slug='kerst').first()
            if kerst:
                portraits={'Kerstwachter':'hunter','Sneeuwster':'snowstar','Winterwachter':'winterguard',
                           'Pakjespiet':'elf','Kerstelf':'runner','Rendier':'reindeer'}
                for persona in ThemePersona.query.filter_by(theme_id=kerst.id):
                    if persona.name in portraits and (not persona.image or persona.image.startswith('vx-christmas-')):
                        persona.image=f'vx-christmas-{portraits[persona.name]}.webp'
                # Scoped preset illustrations, not global changes to other seasons.
                names = CHRISTMAS_ART
                for key,asset in names.items():
                    scope=_img_setting(key,kerst.id)
                    if SiteSetting.get(scope) is None:
                        SiteSetting.set(scope,f'vx-christmas-{asset}.webp')
                db.session.commit()
            SiteSetting.set('migr_christmas_cartoon_2026','1')
        if not SiteSetting.get('migr_christmas_visible_2026'):
            kerst = SoundTheme.query.filter_by(slug='kerst').first()
            if kerst:
                kerst.skin = 'christmas'
                if not _existing_bg(kerst.bg_image or ''):
                    kerst.bg_image = CHRISTMAS_BG
                    kerst.bg_overlay = CHRISTMAS_UI['bg_overlay']
                if kerst.accent == '#22c55e' and kerst.bg_color == '#030a06':
                    kerst.accent = CHRISTMAS_UI['accent']
                    kerst.bg_color = CHRISTMAS_UI['bg_color']
                db.session.commit()
            SiteSetting.set('migr_christmas_visible_2026', '1')
        if not SiteSetting.get('migr_christmas_story_art_2026'):
            kerst = SoundTheme.query.filter_by(slug='kerst').first()
            if kerst:
                kerst.skin = 'christmas'
                if not _existing_bg(kerst.bg_image or '') or kerst.bg_image in CHRISTMAS_LEGACY_ASSETS:
                    kerst.bg_image = CHRISTMAS_BG
                    kerst.bg_overlay = CHRISTMAS_UI['bg_overlay']
                if not kerst.logo or kerst.logo in ('logo_round.png', 'logo_default.png', '_logo_round.png'):
                    kerst.logo = CHRISTMAS_LOGO
                if (kerst.accent, kerst.bg_color) in (('#22c55e', '#030a06'), ('#ff6a13', '#06040a')):
                    kerst.accent = CHRISTMAS_UI['accent']
                    kerst.bg_color = CHRISTMAS_UI['bg_color']
                    kerst.font_head = CHRISTMAS_UI['font_head']
                for persona in ThemePersona.query.filter_by(theme_id=kerst.id):
                    if persona.name in CHRISTMAS_PERSONAS and (not persona.image or persona.image in CHRISTMAS_LEGACY_ASSETS):
                        persona.image = f'vx-christmas-card-{CHRISTMAS_PERSONAS[persona.name]}.webp'
                for key, asset in CHRISTMAS_ART.items():
                    scope = _img_setting(key, kerst.id)
                    old = SiteSetting.get(scope)
                    if not old or old in CHRISTMAS_LEGACY_ASSETS:
                        SiteSetting.set(scope, f'vx-christmas-{asset}.webp')
                key = f'img_soundtheme_{kerst.id}'
                old = SiteSetting.get(key)
                if not old or old in CHRISTMAS_LEGACY_ASSETS:
                    SiteSetting.set(key, 'vx-christmas-card-town.webp')
                db.session.commit()
            SiteSetting.set('migr_christmas_story_art_2026', '1')
        if not SiteSetting.get('migr_neutral_christmas_roles_2026'):
            kerst = SoundTheme.query.filter_by(slug='kerst').first()
            if kerst:
                for key in CHRISTMAS_NEUTRAL_KEYS:
                    scope = _img_setting(key, kerst.id)
                    old = SiteSetting.get(scope)
                    name = seasonal_asset('kerst', SEASONAL_ART[key])
                    if name and (not old or old in CHRISTMAS_LEGACY_ASSETS or old == f'vx-christmas-{CHRISTMAS_ART[key]}.webp'):
                        SiteSetting.set(scope, name)
            SiteSetting.set('migr_neutral_christmas_roles_2026','1')
        if not SiteSetting.get('migr_kerst_sinterklaas_personas_2026'):
            kerst = SoundTheme.query.filter_by(slug='kerst').first()
            if kerst:
                # The existing illustration is a Christmas elf, not a Sinterklaas Piet.
                # Preserve the persona ID and any administrator-uploaded portrait.
                old = ThemePersona.query.filter_by(theme_id=kerst.id, name='Pakjespiet').first()
                if old:
                    name = 'Cadeau-elf'
                    taken = {p.name for p in ThemePersona.query.filter_by(theme_id=kerst.id)}
                    i = 2
                    while name in taken:
                        name = f'Cadeau-elf {i}'
                        i += 1
                    old.name = name
                    # Keep currently running/lobby games consistent, including generated aliases.
                    for gp in GamePlayer.query.join(Game).filter(
                            Game.status.in_(('lobby', 'active')),
                            GamePlayer.codename.like('Pakjespiet%')).all():
                        theme = get_game_sound_theme(gp.game)
                        match = re.fullmatch(r'Pakjespiet(\d*)', gp.codename or '')
                        if theme and theme.id == kerst.id and match:
                            gp.codename = name + match.group(1)
            sint = SoundTheme.query.filter_by(slug='sinterklaas').first()
            if sint:
                rows = [
                    ('good', 'Pakjeswachter', 'Bewaakt de verdwenen pakjes.', 'hunter', 'fa-gift'),
                    ('good', 'Stoombootkapitein', 'Houdt de Pakjesavond op koers.', 'hunter', 'fa-ship'),
                    ('good', 'Maanwachter', 'Volgt de sporen in het maanlicht.', 'hunter', 'fa-moon'),
                    ('bad', 'Pakjespiet', 'Verzamelt slim alle pakjes.', 'runner', 'fa-gift'),
                    ('bad', 'Pepernotenpiet', 'Ontsnapt met een zak pepernoten.', 'runner', 'fa-cookie-bite'),
                    ('bad', 'Schoorsteenpiet', 'Vindt creatieve routes door de wijk.', 'runner', 'fa-person-running'),
                ]
                order = (db.session.query(db.func.max(ThemePersona.sort_order)).filter_by(theme_id=sint.id).scalar() or 0) + 1
                for kind, name, blurb, role, icon in rows:
                    if not ThemePersona.query.filter_by(theme_id=sint.id, name=name).first():
                        # Sinterklaas already has its own seasonal art and sound pack.
                        db.session.add(ThemePersona(theme_id=sint.id, role=role, kind=kind, name=name, blurb=blurb,
                            icon=icon, image=f'vx-season-sinterklaas-{role}.webp', sort_order=order))
                        order += 1
            SiteSetting.set('migr_kerst_sinterklaas_personas_2026', '1')
        # Add one built-in zombie theme, without changing the active default.
        if not SiteSetting.get('migr_zombie_morality_v1'):
            z = SoundTheme.query.filter_by(slug='zombiesurvival').first()
            if not z:
                z = SoundTheme(slug='zombiesurvival', name='Zombie Survival', description='Overleef de uitbraak: groene mist, verlaten stad en schaarse voorraden.', skin='classic', accent='#9fce48', bg_color='#10160d', font_head='Oxanium', font_body='DM Sans', is_default=False)
                db.session.add(z); db.session.flush()
            for kind, name, desc, icon in [
                ('good','Veldarts','Beschermt andere overlevenden.','fa-kit-medical'),
                ('good','Verkenner','Zoekt veilige routes en voorraden.','fa-compass'),
                ('good','Reddingswerker','Helpt de groep overleven.','fa-shield-halved'),
                ('bad','Besmette jager','Jaagt op de laatste overlevenden.','fa-skull'),
                ('bad','Dwaalzombie','Dwaalt door de verlaten stad.','fa-biohazard'),
                ('bad','Horde-aanvoerder','Leidt de besmette horde.','fa-skull-crossbones')]:
                if not ThemePersona.query.filter_by(theme_id=z.id, name=name).first():
                    db.session.add(ThemePersona(theme_id=z.id, kind=kind, role='hunter' if kind=='bad' else 'runner', name=name, blurb=desc, icon=icon))
            SiteSetting.set(f'persona_map:{z.id}', json.dumps({'hunter':'bad'}))
            for slug, names, villains in [
                ('kerst', ('Pakjespiet','Cadeau-elf','Kerstelf','Rendier'), ('IJstiran','Pakjesrover','Schaduwmonster')),
                ('sinterklaas', ('Pakjespiet','Pepernotenpiet','Schoorsteenpiet'), ('Pakjesdief','Schaduwrover','Nachtboef'))]:
                th = SoundTheme.query.filter_by(slug=slug).first()
                if not th: continue
                for p in ThemePersona.query.filter_by(theme_id=th.id).all():
                    if p.name in names:
                        p.kind = 'good'
                        p.role = 'hunter' if persona_map(th.id)['hunter']=='good' else 'runner'
                for name in villains:
                    if not ThemePersona.query.filter_by(theme_id=th.id,name=name).first():
                        db.session.add(ThemePersona(theme_id=th.id,kind='bad',role='runner' if persona_map(th.id)['hunter']=='good' else 'hunter',name=name,blurb='Probeert het feest te saboteren.',icon='fa-mask'))
            SiteSetting.set('migr_zombie_morality_v1','1')
        # themes made before colours were per theme: give them a look (Halloween keeps its orange)
        for th in SoundTheme.query.all():
            base = HALLOWEEN_UI if th.skin == 'halloween' else {}
            for key, val in {**THEME_UI_DEFAULTS, **base}.items():
                if getattr(th, key) in (None, ''):
                    setattr(th, key, val)
        db.session.commit()
        # Syne is very wide and looked cheap: move themes that still have it to the new default, once.
        if not SiteSetting.get('migr_near_v2'):       # new default: sound at 100 m (was 120 m / 40 m)
            for th in SoundTheme.query.filter_by(near_m=120, close_m=40).all():
                th.near_m, th.close_m = 100, 30
            db.session.commit()
            SiteSetting.set('migr_near_v2', '1')
        if not SiteSetting.get('migr_font_v2'):
            for th in SoundTheme.query.filter(SoundTheme.font_head == 'Syne').all():
                th.font_head = THEME_UI_DEFAULTS['font_head']
            db.session.commit()
            SiteSetting.set('migr_font_v2', '1')
        if not Changelog.query.filter_by(version='3.0.0').first():
            db.session.add(Changelog(version='3.0.0', title='Halloween-update: geluidsthema\'s, nieuwe look, bewerkbare pagina\'s', type='feature',
                          body='- Geluidsthema\'s: kies per thema geluidjes bij start, einde, lootbox, offline, target, buiten de zone en Hunter in de buurt\n- Admin > Geluiden: upload en beluister geluidjes per gebeurtenis\n- Eng Halloween-uiterlijk voor site en spel\n- Admin kan pagina\'s en teksten zelf aanpassen\n- Kapotte logo\'s en achtergronden hersteld\n- Eenmalige toestemmingen (locatie/geluid) en installeerbare app zodat de popup niet steeds terugkomt'))
            db.session.commit()
        if not Changelog.query.filter_by(version='3.1.0').first():
            db.session.add(Changelog(version='3.1.0', title='Bots, eigen lettertypes en rustigere typografie', type='feature',
                          body='- Bots: computerspelers (Runner of Hunter) om te testen, met regels: niet door water, bosjes half tempo, snelheid volgt de moeilijkheid\n- Eigen lettertypes per thema, ook horror-lettertypes of een eigen upload\n- Leesbare dropdowns en een rustiger, minder uitgerekt lettertype\n- Dashboard opnieuw vormgegeven'))
            db.session.commit()
        if not Changelog.query.filter_by(version='3.2.0').first():
            db.session.add(Changelog(version='3.2.0', title='Nieuw Spel vernieuwd, eerlijke punten, krimpende zone en missies', type='feature',
                          body='- Spel startte soms direct af: opgelost (spelers uit de lobby werden als weggegaan gezien)\n- Hunter-in-de-buurt-geluid speelt 1x per nadering (100 m), opnieuw na 1 minuut buiten de straal\n- Nieuw Spel opnieuw opgezet met afbeeldingskaarten en uitleg-knoppen; afbeeldingen via Admin > Afbeeldingen\n- Eerlijke punten: hunters en runners hebben elk een eigen multiplier\n- Speelveld: verboden zones en lijnen, elk speelveld bewaard en te delen met een code\n- Krimpende zone (Fortnite-stijl) en missies voor runners als speelopties\n- Lobby: duidelijk overzicht en brede instellingen-popup'))
            db.session.commit()
        if not Changelog.query.filter_by(version='3.3.0').first():
            db.session.add(Changelog(version='3.3.0', title='Personages, themas per seizoen, wolken en reparaties', type='feature',
                          body='- Kaart springt niet meer naar Amersfoort: hunters starten op hun eigen plek en de kaart volgt je ook na offline\n- Klokjes en aftelling zichtbaar (cijfers gebruiken nu altijd het leesbare lettertype)\n- Geluid: een melding als je nog op het scherm moet tikken\n- Zone-wolken: doorzichtig, giftig en met ronde hoeken\n- Afbeeldingen per thema (Admin > Afbeeldingen)\n- Personages per thema en rol, te kiezen in de lobby (Admin > Personages)\n- Nieuwe themas: Pasen, Sinterklaas, Kerst, Oud & Nieuw, Koningsdag, Zomer, Neon Cyber'))
            db.session.commit()
        if not Changelog.query.filter_by(version='3.4.0').first():
            db.session.add(Changelog(version='3.4.0', title='Jachtseizoen: rennen, laatste kwart, boxen en pakken', type='feature',
                          body='- Rennen = live zichtbaar: wie rent staat live op de kaart van de tegenstanders, runners en hunters\n- Laatste kwart: vanaf 75% van de speeltijd komen locaties en afstanden 2x zo vaak (10 minuten wordt 5)\n- Pakken lukt weer als je naast elkaar staat: het spel houdt rekening met de GPS-afwijking. Twijfelt de GPS, dan krijgt de runner de vraag of het klopt\n- Boxen, schuilkelders en missiepunten liggen op paden en niet meer in het water of een verboden zone\n- Runners zien hun eigen boxen en die voor iedereen. Hunters zien alles: groen is van hen, geel voor iedereen, rood van de runners\n- Schuilkelders zitten op slot: runners vinden een sleutel in een box\n- Staat het target-systeem uit, dan is de target-knop ook echt weg'))
            db.session.commit()
        if not Changelog.query.filter_by(version='3.4.1').first():
            db.session.add(Changelog(version='3.4.1', title='Noodknop en meldingen komen direct aan', type='fix',
                          body='- Noodknop: iedereen krijgt nu echt een melding en ziet 10 minuten lang waar je bent. Eerst kwam dit bij niemand aan\n- Directe verbinding hersteld: chat, "is gepakt", pauze, foto\'s en wie er rent zie je meteen in plaats van na enkele seconden\n- Teamchat gaat alleen naar je eigen team\n- Lobby: wie erbij komt of klaar is, zie je direct'))
            db.session.commit()
        if not Changelog.query.filter_by(version='3.4.2').first():
            db.session.add(Changelog(version='3.4.2', title='Krimpende zone krimpt weer', type='fix',
                          body='- Kleine velden krimpen nu ook. Een snel veld van 300 meter stond meteen op "laatste zone", omdat het kleinste veld 350 meter was\n- Kleinste veld staat standaard op automatisch: tot de helft van je veld\n- Een speler buiten het veld of zonder GPS houdt de zone niet meer tegen\n- De nieuwe zone komt rond de spelers\n- Van de lobby naar het spel vraagt je telefoon de locatie niet opnieuw'))
            db.session.commit()
        if not Changelog.query.filter_by(version='3.4.3').first():
            db.session.add(Changelog(version='3.4.3', title='Zone krimpt verdeeld over het hele spel', type='feature',
                          body='- De krimpende zone wordt verdeeld over het hele spel. Eerst was een veld van 300 meter na 39 minuten al op zijn kleinst, ook als je 2 uur speelde\n- De rand schuift in meters naar binnen: standaard ongeveer 50 meter per keer. Procenten kan ook nog\n- Bij een groot veld worden de stappen vanzelf groter, zodat het kleinste veld aan het eind gehaald wordt\n- Moest iemand ver lopen en krimpt de zone later? Dan halen de volgende krimpen dat weer in\n- Bij Nieuw Spel zie je precies wanneer de zone krimpt'))
            db.session.commit()
        # Seed game catalog if empty
        if GameCatalog.query.count() == 0:
            catalog = [
                GameCatalog(slug='ventrax', name='VenTrax', sort_order=1,
                            icon='fa-crosshairs', color='#e11d48',
                            logo_file='logo_round.png',
                            tagline='Het ultieme GPS jachtspel',
                            description='Hunter vs Runner â€” verstop je, word gezocht, pak ze of ontsnapt. Real-time GPS-tracking op een satellietkaart.',
                            is_active=True, coming_soon=False),
                GameCatalog(slug='venzoek', name='VenZoek', sort_order=2,
                            icon='fa-magnifying-glass', color='#7c3aed',
                            tagline='Zoek de locatie',
                            description='Herken je een plek aan een foto? Vind de exacte GPS-locatie en verdien punten. Binnenkort beschikbaar.',
                            is_active=False, coming_soon=True),
                GameCatalog(slug='venrace', name='VenRace', sort_order=3,
                            icon='fa-flag-checkered', color='#2563eb',
                            tagline='GPS Checkpoint Race',
                            description='Bereik checkpoints zo snel mogelijk. Binnenkort beschikbaar.',
                            is_active=False, coming_soon=True),
            ]
            for g in catalog:
                db.session.add(g)
            db.session.commit()
        classic_base = GameCatalog.query.filter_by(slug='ventrax').first()
        if classic_base:
            classic_base.name = 'Classic'
            classic_base.sort_order = 0
            classic_base.icon = classic_base.icon or 'fa-person-running'
            classic_base.tagline = 'De basis: vluchten, jagen en offline gaan'
            classic_base.description = 'De klassieke VenTrax-modus: runners proberen uit handen van de hunters te blijven. Simpel, snel te starten en ideaal voor het eerste spel.'
            classic_base.is_active = True
            classic_base.coming_soon = False
        extra_catalog = [
            dict(slug='operation-dead-drop', name='Operation Dead Drop', sort_order=2,
                 icon='fa-user-secret', color='#0f766e',
                 tagline='Spionnen, geheime documenten en extractie',
                 description='Runners zoeken geheime documenten en een extractiepunt. Hunters krijgen vooraf tijd om lasers te plaatsen en proberen de missie te onderscheppen.',
                 is_active=False, coming_soon=True),
            dict(slug='de-avonturier', name='De Avonturier', sort_order=4,
                 icon='fa-compass', color='#10b981', tagline='Ontdek wat dichtbij is',
                 description='Krijg informatie over bezienswaardigheden, winkels, musea, kerken, kastelen en natuur in de buurt van je GPS-locatie.',
                 is_active=False, coming_soon=True),
            dict(slug='escape-city', name='Escape City', sort_order=5,
                 icon='fa-key', color='#f59e0b', tagline='Vind de foto-locatie',
                 description='Gebruik veilige spelersfotoâ€™s en cryptische hints om echte locaties terug te vinden.',
                 is_active=False, coming_soon=True),
            dict(slug='player-vs-player', name='Player vs Player', sort_order=6,
                 icon='fa-bolt', color='#3b82f6', tagline='GPS strijd met power-ups',
                 description='Een avontuurlijk GPS-spel met dropboxes, acties en slimme power-ups.',
                 is_active=False, coming_soon=True),
        ]
        for item in extra_catalog:
            if not GameCatalog.query.filter_by(slug=item['slug']).first():
                db.session.add(GameCatalog(**item))
        db.session.commit()

if __name__ == '__main__':
    init_db()
    resume_bot_games()
    from gevent import pywsgi
    port = int(os.environ.get('PORT', 5000))
    print(f'\nVenTrax -> http://0.0.0.0:{port}\n')
    server = pywsgi.WSGIServer(('0.0.0.0', port), app,
                               handler_class=WebSocketHandler)
    server.serve_forever()
