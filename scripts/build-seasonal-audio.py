"""Generate original, recognizable seasonal music + principal game cues.

Uses the same local synthesizer as the Christmas pack; no existing melodies,
recordings, samples, or external assets. Python 3, numpy, ffmpeg.
"""
import importlib.util
import random
import argparse
from zipfile import ZipFile, ZIP_STORED
from pathlib import Path

spec = importlib.util.spec_from_file_location('winter_synth', Path(__file__).with_name('build-christmas-audio-v2.py'))
synth = importlib.util.module_from_spec(spec)
spec.loader.exec_module(synth)
class Mix(synth.Mix):
    def note(self, at, midi, duration, instrument="celesta", volume=.20, pan=0):
        if instrument != 'chip':
            return super().note(at, midi, duration, instrument, volume, pan)
        # Soft, band-limited pulse lead inspired by early synthesizer hardware.
        # The melodies are generated here, not taken from existing games.
        np = synth.np
        t = np.arange(int((duration+.10)*synth.RATE))/synth.RATE
        f = synth.freq(midi)
        phase = 2*np.pi*f*t
        sig = sum(np.sin(phase*k)/k for k in (1,3,5,7) if f*k < synth.RATE/2)
        env = np.minimum(1,t/.008)*np.exp(-np.maximum(t-duration,0)/.025)
        self.add(at, sig*env, volume, pan)

# (tempo, tonic MIDI, major/minor, lead, backing, rhythm, seed)
PROFILES = {
    'klassiek': (112, 62, 'major', 'pluck', 'strings', 'adventure', 14),
    'halloween': (100, 57, 'minor', 'celesta', 'pluck', 'spooky', 71),
    'pasen': (126, 67, 'major', 'flute', 'pluck', 'spring', 19),
    'koningsdag': (130, 65, 'major', 'brass', 'pluck', 'parade', 27),
    'oudennieuw': (119, 60, 'major', 'bell', 'brass', 'party', 31),
    'zomer': (108, 64, 'major', 'pluck', 'flute', 'summer', 24),
    'sinterklaas': (104, 60, 'major', 'flute', 'strings', 'march', 5),
    'neon': (136, 59, 'minor', 'celesta', 'bass', 'arcade', 88),
    'gaming': (144, 60, 'major', 'chip', 'pluck', 'arcade', 93),
    'film': (100, 65, 'major', 'brass', 'strings', 'cinema', 43),
}

def pack(slug, profile):
    bpm, tonic, mode, lead, backing, rhythm, seed = profile
    rng = random.Random(seed)
    pulse = 60 / bpm
    third = 3 if mode == 'minor' else 4
    roots = [0,5,7,0,9 if mode=='major' else 8,5,2,7,0,5,7,0,5,7,5,0]
    steps = [0,2,third,5,7,9 if mode=='major' else 8,10 if mode=='minor' else 11,12]
    out = Path(__file__).resolve().parents[1] / 'static/sfx/seasonal/v1' / slug
    out.mkdir(parents=True, exist_ok=True)
    synth.OUT=out
    # A stable original two-bar hook per theme; variations over the chord progression.
    hook = [0,rng.choice([2,4,5]),rng.choice([3,5,6]),2,4,3,1,0]
    mix = Mix(16*4*pulse, loop=True)
    for bar, root in enumerate(roots):
        t = bar*4*pulse
        r = tonic+root-12
        chord = (r,r+(3 if root in (2,9,8) or root==0 and mode=='minor' else 4),r+7)
        for i in range(8):
            at=t+i*pulse/2
            idx=(hook[(i+bar//4)%len(hook)]+(1 if bar%4==1 else 0))%len(steps)
            if rhythm=='cinema':
                # Long heroic phrases over a rising orchestral backing.
                if i in (0,3,6):
                    mix.note(at,tonic+steps[idx],pulse*(1.3 if i!=6 else .85),lead,.10,-.18)
                    mix.note(at,tonic+steps[idx]+12,pulse*.95,'flute',.045,.38)
                if i in (0,4): mix.hit(at,.24,55)
            elif not (bar%4==3 and i>4):
                mix.note(at,tonic+steps[idx]+12,pulse*.36,lead,.13 if lead!='brass' else .075,-.15)
            if i%2==0 or rhythm=='arcade':
                mix.note(at,chord[i%3]+12,pulse*.40,backing,.065,-.45 if i%4==0 else .45)
            if i%2==0:
                mix.note(at,chord[0]-12,pulse*.65,'bass',.15)
            if rhythm in ('parade','party','arcade','march') and i%2==0:
                mix.hit(at,.075 if i%4==0 else .04,75)
                mix.noise(at,.12,'metal',.10 if i%4==2 else .035)
            if rhythm in ('spring','summer','adventure') and i in (0,3,6):
                mix.noise(at,.12,'paper',.045,(-1)**i*.4)
            if rhythm=='spooky' and i in (1,5):
                mix.note(at,tonic+24,.22,'bell',.055,.45)
        for n in chord[1:]:
            mix.note(t,n,3.8*pulse,'strings',.040)
    mix.finish('site_music',music=True,peak=.69)
    motifs = {
        'intro': ([0,third,7,12,7,third,12], 'happy', 5.2),
        'go': ([0,third,7,12], 'happy', 2.0),
        'countdown_tick': ([7], 'tick', .55),
        'lootbox_open': ([12,16,19,24], 'happy', 2.6),
        'hunter_near': ([0,7,0], 'near', 1.8),
        'hunter_close': ([12,10,12,10], 'alert', 1.8),
        'zone_out': ([12,0,12,0], 'alert', 2.1),
        'zone_back': ([0,7,12], 'happy', 1.8),
        'end_win': ([0,third,7,12,16], 'happy', 3.1),
        'end_lose': ([7,5,third,0], 'quiet', 2.7),
        'ambient': ([7,12,third], 'quiet', 4.0),
    }
    for event,(notes,kind,duration) in motifs.items():
        m=Mix(duration)
        gap=.23 if kind=='alert' else .48 if event in ('ambient','intro') else .18
        for i,n in enumerate(notes):
            at=.04+i*gap
            m.note(at,tonic+n+(12 if kind=='happy' else 0),.24 if kind=='alert' else .40,
                'brass' if kind=='alert' else lead,.11 if kind=='quiet' else .18,(-1)**i*.25)
            if kind=='happy':
                m.note(at,tonic+n,.50,backing,.075,-.28)
                if i%2==0:m.note(at,tonic+n+12,.35,'bell',.07,.35)
            if kind=='alert':
                m.hit(at,.22,90);m.sweep(at,.18,850,590,.15)
        if kind=='quiet':m.noise(.02,duration*.92,'wind',.11)
        if event=='lootbox_open':m.noise(.03,.6,'paper',.18)
        if event=='hunter_near':m.hit(.04,.18,70);m.hit(.5,.12,70)
        m.finish(event,peak=.82 if kind=='alert' else .42 if event=='ambient' else .72)
    with ZipFile(out/'effects.zip','w',compression=ZIP_STORED) as archive:
        for clip in sorted(out.glob('*.mp3')):
            if clip.name != 'site_music.mp3':
                archive.write(clip, clip.name)

if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('slugs', nargs='*', metavar='THEME', help='Optional themes to rebuild (default: all)')
    args = parser.parse_args()
    for slug in args.slugs or PROFILES:
        if slug not in PROFILES:
            parser.error(f'Unknown theme: {slug}')
        pack(slug,PROFILES[slug])
