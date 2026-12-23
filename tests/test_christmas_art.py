from pathlib import Path
import json
from PIL import Image
from test_catch_items_shelters import setup_game, login, CODE

def test_all_original_art_is_packaged():
    assets=[p for p in Path('static/img').glob('vx-christmas-*.webp')
            if not p.stem.startswith(('vx-christmas-card-', 'vx-christmas-item-')) and p.stem not in ('vx-christmas-logo', 'vx-christmas-town')]
    assert len(assets)==17
    for p in assets:
        with Image.open(p) as im:
            assert im.format=='WEBP'
            if p.stem!='vx-christmas-bg':
                assert im.size==(320,320) and 'A' in im.getbands()

def test_christmas_assets_follow_game_not_default(appmodule,client):
    m=appmodule;gid,hid,rids=setup_game(m,{})
    with m.app.app_context():
        th=m.SoundTheme.query.filter_by(slug='kerst').one()
        personas=m.ThemePersona.query.filter_by(theme_id=th.id).all()
        assert len({p.image for p in personas if p.image})==6
        assert all(m.persona_kind(p)=='good' for p in personas if p.name in ('Kerstelf','Rendier','Cadeau-elf'))
        m.SiteSetting.set(m._extras_key(gid),json.dumps({'sound_theme':th.id,'snowball_enabled':True}))
    login(client,hid)
    page=client.get(f'/game/{CODE}').get_data(as_text=True)
    assert 'data-skin="christmas"' in page and 'vx-christmas-item-gift.webp' in page
    assert 'vx-christmas-item-shelter.webp' in page and 'vx-christmas-item-mission.webp' in page
    assert client.get('/backgrounds/vx-christmas-item-gift.webp').status_code==200

def test_original_sound_pack_used_for_christmas(appmodule,client):
    m=appmodule
    with m.app.app_context():
        th=m.SoundTheme.query.filter_by(slug='kerst').one()
        payload=m.sound_theme_payload(th)
        assets=list(Path('static/sfx/christmas').glob('*.mp3'))
        assert len(assets)==40
        assert len(list(Path('static/sfx/christmas/v2').glob('*.mp3')))==44
        assert len(payload['events']['ambient'])==4
        for event in m.SOUND_EVENT_KEYS:
            clip=payload['events'][event][0]
            assert clip['url'].startswith('/static/sfx/christmas/v2/')
            assert Path(clip['url'].lstrip('/')).stat().st_size>1000
        classic=m.SoundTheme.query.filter_by(slug='klassiek').one()
        assert not any(c['url'].startswith('/static/sfx/christmas/') for clips in m.sound_theme_payload(classic)['events'].values() for c in clips)
    assert client.get('/static/sfx/christmas/zone_out.mp3').status_code==200

def test_selected_admin_theme_previews_then_explicitly_activates(appmodule, client):
    from test_themes_pages import login as admin_login
    m = appmodule
    admin_login(client, m)
    with m.app.app_context():
        th = m.SoundTheme.query.filter_by(slug='kerst').one()
        tid = th.id
        assert not th.font_head_file and not th.font_body_file
        default_id = m.get_default_sound_theme().id

    # Opening the admin editor is a visible preview, not a global mutation.
    html = client.get(f'/admin/sounds?theme={tid}').get_data(as_text=True)
    assert 'data-skin="christmas"' in html
    assert 'Seasonal styling is independent' in html
    assert 'id="activateTheme"' in html
    assert 'Voorbeeld – nog niet actief' in html
    assert '/backgrounds/vx-christmas-town.webp' in html
    with m.app.app_context():
        assert m.get_default_sound_theme().id == default_id

    # The explicit action activates on every subsequently rendered page, even for an anonymous visitor.
    assert client.post(f'/admin/sounds/theme/{tid}/default').status_code == 302
    anon = m.app.test_client()
    site = anon.get('/').get_data(as_text=True)
    assert 'data-skin="christmas"' in site
    assert 'Seasonal styling is independent' in site
    assert "background:url('/backgrounds/vx-christmas-town.webp')" in site
    assert 'body{isolation:isolate;' in site
    assert 'fx-layer' in site
    assert anon.get('/api/sound_theme').get_json()['skin'] == 'christmas'
    assert anon.get('/backgrounds/vx-christmas-town.webp').status_code == 200
    assert client.post(f'/admin/sounds/theme/{default_id}/default').status_code == 302
    assert 'data-skin="classic"' in anon.get('/').get_data(as_text=True)


def test_old_christmas_record_with_missing_assets_has_runtime_defaults(appmodule):
    m = appmodule
    with m.app.app_context():
        th = m.SoundTheme.query.filter_by(slug='kerst').one()
        th.skin = 'classic'
        th.bg_image = 'removed-custom-background.jpg'
        th.accent = '#22c55e'
        th.bg_color = '#030a06'
        m.SiteSetting.set(m._img_setting('img_loot_box', th.id), 'removed-custom-box.png')
        m.db.session.commit()
        assert m.theme_skin(th) == 'christmas'
        assert m.theme_ui(th)['bg_image'] == 'vx-christmas-town.webp'
        assert m.theme_ui(th)['accent'] == '#d9b560'
        assert m.site_image('img_loot_box', th.id) == '/backgrounds/vx-christmas-item-gift.webp'
        assert m.sound_theme_payload(th)['events']['go'][0]['url'].endswith('/christmas/v2/go.mp3')


def test_wizard_can_switch_to_kerst_and_back_to_classic(appmodule, client):
    import re
    from test_themes_pages import login as admin_login
    m = appmodule
    admin_login(client, m)
    with m.app.app_context():
        xmas_id = m.SoundTheme.query.filter_by(slug='kerst').one().id
        classic_id = m.SoundTheme.query.filter_by(slug='klassiek').one().id
    html = client.get('/new_game').get_data(as_text=True)
    previews = json.loads(re.search(r'const THEME_PREVIEWS=(.*?);\n', html).group(1))
    festive, classic = previews[str(xmas_id)], previews[str(classic_id)]
    assert festive['skin'] == 'christmas'
    assert festive['bg_image'] == 'vx-christmas-town.webp'
    assert festive['images']['img_role_hunter'].endswith('vx-season-kerst-hunter.webp')
    assert festive['images']['img_class_bomexpert'].endswith('vx-christmas-card-bomexpert.webp')
    assert classic['skin'] == 'classic'
    assert classic['images']['img_role_hunter'].endswith('vx-season-klassiek-hunter.webp')
    assert 'id="themePreviewStatus"' in html
    assert 'root.dataset.skin=preview.skin' in html
    assert "el.style.backgroundImage=asset?" in html
    assert "data-vx-picture=\"img_role_hunter\"" in html


def test_theme_selection_is_immediate_and_game_selection_is_separate(appmodule, client):
    from test_themes_pages import login as admin_login
    m = appmodule
    uid = admin_login(client, m)
    with m.app.app_context():
        hw = m.SoundTheme.query.filter_by(slug='halloween').one().id
        xc = m.SoundTheme.query.filter_by(slug='kerst').one().id
    client.post(f'/admin/sounds/theme/{hw}/default')
    assert 'data-skin="halloween"' in client.get('/').get_data(as_text=True)
    client.post(f'/admin/sounds/theme/{xc}/default')
    home = m.app.test_client().get('/')
    assert 'data-skin="christmas"' in home.get_data(as_text=True)
    assert 'vx-christmas-logo.webp' in home.get_data(as_text=True)
    assert 'Kerstmodus aan' in home.get_data(as_text=True)
    assert 'Halloween-modus aan' not in home.get_data(as_text=True)
    assert 'no-store' in home.headers['Cache-Control']
    assert 'no-store' in client.get('/api/sound_theme').headers['Cache-Control']
    wizard = client.get('/new_game').get_data(as_text=True)
    assert wizard.index('id="themePanel"') < wizard.index('data-vx-picture="img_role_hunter"')
    assert f'<option value="{xc}" selected>Kerst</option>' in wizard
    resp = client.post('/new_game', data={'name':'Kersttest','role':'hunter','sound_theme': str(xc),'guest_join':'on'})
    assert resp.status_code == 302
    code = resp.location.rsplit('/',1)[1]
    # Changing the default does not silently change a game's chosen theme.
    client.post(f'/admin/sounds/theme/{hw}/default')
    assert 'data-skin="christmas"' in client.get(f'/lobby/{code}').get_data(as_text=True)
    guest = m.app.test_client().get(f'/join/{code}/guest').get_data(as_text=True)
    assert 'data-skin="christmas"' in guest
    assert 'vx-season-kerst-hunter.webp' in guest and 'vx-season-kerst-runner.webp' in guest
    assert m.app.test_client().get('/api/sound_theme').json['skin'] == 'halloween'
    assert client.get(f'/api/sound_theme/{code}').json['skin'] == 'christmas'

def test_complete_story_art_is_present_and_legacy_stock_is_upgraded(appmodule, client):
    m = appmodule
    cards = list(Path('static/img').glob('vx-christmas-card-*.webp'))
    items = list(Path('static/img').glob('vx-christmas-item-*.webp'))
    assert len(cards) == 41 and len(items) == 16
    for p in cards:
        with Image.open(p) as im:
            assert im.format == 'WEBP' and min(im.size) >= 300
    for p in items:
        with Image.open(p) as im:
            assert im.format == 'WEBP' and im.size == (320,320) and 'A' in im.getbands()
    with m.app.app_context():
        kerst = m.SoundTheme.query.filter_by(slug='kerst').one()
        assert set(m.IMAGE_KEYS) == set(m.CHRISTMAS_ART)
        for key in m.IMAGE_KEYS:
            url = m.site_image(key, kerst.id)
            assert url.endswith('.webp') and ('vx-christmas-' in url or 'vx-season-kerst-' in url), key
            assert client.get(url).status_code == 200
        assert m.site_image('img_role_hunter', kerst.id) != m.site_image('img_role_runner', kerst.id)
        assert m.site_image('img_loot_points_small', kerst.id) != m.site_image('img_loot_points_big', kerst.id)
        # Simulate the previous Docker DB's stored stock images and palette.
        kerst.bg_image = 'vx-christmas-bg.webp'
        kerst.accent = '#ff6a13'
        kerst.bg_color = '#06040a'
        m.SiteSetting.set(m._img_setting('img_role_hunter', kerst.id), 'vx-christmas-hunter.webp')
        assert m.site_image('img_role_hunter', kerst.id).endswith('vx-season-kerst-hunter.webp')
        assert m.theme_ui(kerst)['bg_image'] == 'vx-christmas-town.webp'
        assert m.theme_ui(kerst)['accent'] == '#d9b560'
        custom = next(Path('static/backgrounds').glob('179*.png')).name
        m.SiteSetting.set(m._img_setting('img_role_hunter', kerst.id), custom)
        assert m.site_image('img_role_hunter', kerst.id) == '/backgrounds/' + custom

def test_music_and_effects_are_versioned_and_custom_clips_win(appmodule):
    m=appmodule
    with m.app.app_context():
        th=m.SoundTheme.query.filter_by(slug='kerst').one()
        payload=m.sound_theme_payload(th)
        assert payload['events']['site_music'][0]['url'].endswith('/v2/site_music.mp3')
        assert payload['events']['site_music'][0]['volume'] < payload['events']['zone_out'][0]['volume']
        assert len(payload['events']['ambient']) == 4
        m.db.session.add(m.SoundClip(theme_id=th.id,event='lootbox_open',filename='custom.mp3',volume=0))
        m.db.session.commit()
        payload=m.sound_theme_payload(th)
        assert payload['events']['lootbox_open'][0]['url']=='/audio/themes/custom.mp3'
        assert payload['events']['lootbox_open'][0]['volume']==0
        assert payload['builtin_events']['lootbox_open'][0]['url'].endswith('/v2/lootbox_open.mp3')
        th.synth=False
        payload=m.sound_theme_payload(th)
        assert 'site_music' not in payload['events'] and 'ambient' not in payload['events']
        assert 'zone_out' in payload['events']
