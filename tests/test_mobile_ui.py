from pathlib import Path
from conftest import make_user
from test_catch_items_shelters import setup_game, login, CODE

def test_theme_personas_stay_separate(appmodule):
    m=appmodule
    with m.app.app_context():
        kerst=m.SoundTheme.query.filter_by(slug='kerst').one()
        sint=m.SoundTheme.query.filter_by(slug='sinterklaas').one()
        assert 'Pakjespiet' not in m.theme_codenames(kerst,'runner')
        assert 'Cadeau-elf' in m.theme_codenames(kerst,'hunter')
        assert 'Kerstelf' not in m.theme_codenames(kerst,'runner')
        assert 'Pakjespiet' in m.theme_codenames(sint,'hunter')
        assert len(m.theme_codenames(sint,'hunter'))==6
        assert len(m.theme_codenames(sint,'runner'))==3
        m.init_db()
        assert len(m.theme_codenames(sint,'runner'))==3

def test_legacy_christmas_name_is_updated_only_for_open_christmas_game(appmodule):
    m=appmodule
    gid,hid,rids=setup_game(m,{})
    with m.app.app_context():
        kerst=m.SoundTheme.query.filter_by(slug='kerst').one()
        persona=m.ThemePersona.query.filter_by(theme_id=kerst.id,name='Cadeau-elf').one()
        persona.name='Pakjespiet'
        m.SiteSetting.set(m._extras_key(gid),'{"sound_theme": "%d"}'%kerst.id)
        player=m.GamePlayer.query.filter_by(game_id=gid,user_id=rids[0]).one()
        player.codename='Pakjespiet';player.persona_id=persona.id
        marker=m.SiteSetting.query.filter_by(key='migr_kerst_sinterklaas_personas_2026').one()
        m.db.session.delete(marker);m.db.session.commit()
        m.init_db()
        assert player.codename=='Cadeau-elf'
        assert player.persona_id==persona.id

def test_mobile_map_and_wizard_render(appmodule,client):
    m=appmodule
    gid,hid,rids=setup_game(m,{})
    login(client,hid)
    page=client.get('/game/'+CODE).get_data(as_text=True)
    assert 'id="runnerPanel" hidden' in page
    assert 'aria-controls="runnerPanel"' in page
    assert page.index('id="vxControls"')<page.index('id="menuDisplay"')<page.index('id="ambientBtn"')
    assert page.index('id="menuLocation"')<page.index('id="gpsRecovery"')
    uid=make_user(m,username='creator',email='creator@example.com')
    login(client,uid)
    response=client.get('/new_game')
    assert response.status_code==200
    wizard=response.get_data(as_text=True)
    for section in ['pfPanel','extrasPanel','missionsPanel','zonePanel','classesPanel']:
        assert '<details class="panel wz-setting" id="'+section+'"' in wizard
    assert wizard.index('id="step5"')<wizard.index('id="extrasPanel"')<wizard.index('id="step6"')
    assert all('name="'+name+'"' in wizard for name in ['mission_points','classes_enabled','extra_dropboxes','dropboxes_per_team','hunter_lives','runner_lives','playfield_json'])
