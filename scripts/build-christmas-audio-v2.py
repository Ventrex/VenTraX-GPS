"""Original VenTrax winter score and sound design. Python 3 + NumPy + FFmpeg.
No recorded samples, soundfonts or existing melodies. Renders all clips to stereo
MP3 under the versioned static/sfx/christmas/v2 directory.
"""
from pathlib import Path
import math
import random
import subprocess
import tempfile
import wave

import numpy as np

RATE = 32000
OUT = Path(__file__).resolve().parents[1] / "static/sfx/christmas/v2"
OUT.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(20261219)


def freq(midi):
    return 440 * 2 ** ((midi - 69) / 12)


class Mix:
    def __init__(self, seconds, loop=False):
        self.data = np.zeros((int(seconds * RATE), 2), dtype=np.float32)
        self.loop = loop

    def add(self, at, sig, volume=.2, pan=0):
        pos = max(0, round(at * RATE))
        stereo = sig[:, None] * np.array([math.cos((pan + 1) * math.pi / 4),
                                          math.sin((pan + 1) * math.pi / 4)])
        stereo = stereo.astype(np.float32) * volume
        if self.loop:
            indices = (np.arange(len(stereo)) + pos) % len(self.data)
            np.add.at(self.data, indices, stereo)
        elif pos < len(self.data):
            n = min(len(stereo), len(self.data) - pos)
            self.data[pos:pos+n] += stereo[:n]

    def note(self, at, midi, duration, instrument="celesta", volume=.20, pan=0):
        f = freq(midi)
        tail = {"celesta": .8, "bell": 1.6, "pluck": .32, "strings": .34,
                "flute": .2, "bass": .32, "brass": .26}[instrument]
        t = np.arange(int((duration+tail)*RATE)) / RATE
        phase = 2*np.pi*f*t
        if instrument in ("celesta", "bell", "pluck"):
            # Inharmonic tuned metal bars, struck bells, and a damped plucked string.
            if instrument == "celesta":
                ratios, levels, decays = (1, 2.01, 3.99, 5.42), (1,.32,.13,.06), (3.3,6,9,16)
            elif instrument == "bell":
                ratios, levels, decays = (1, 2.01, 2.78, 4.12, 5.38), (1,.40,.32,.14,.08), (2,4,5,8,13)
            else:
                ratios, levels, decays = (1,2,3,4,5,6), (1,.43,.22,.11,.08,.04), (3,5,8,11,14,18)
            sig = sum(a*np.sin(phase*r)*np.exp(-t*d) for r,a,d in zip(ratios,levels,decays))
            env = np.minimum(1,t/.006) * np.exp(-np.maximum(t-duration,0)/max(.08,tail*.45))
        else:
            vibrato = .055*np.sin(t*2*np.pi*5.2)
            if instrument == "strings":
                sig = sum(np.sin(phase*(k*1.001)+vibrato*k + k*.4)/k**1.55 for k in range(1,8))
                sig += .22*np.sin(phase*.996+vibrato)
                attack=.15
            elif instrument == "flute":
                sig = np.sin(phase+vibrato)+.2*np.sin(phase*2+vibrato)+.06*np.sin(phase*3)
                attack=.07
            elif instrument == "brass":
                sig = sum(np.sin(phase*k+vibrato)/k**.85 for k in range(1,8)); attack=.045
            else:
                sig=np.sin(phase)+.44*np.sin(phase*2)+.18*np.sin(phase*3); attack=.035
            env=np.minimum(1,t/attack)*np.exp(-np.maximum(t-duration,0)/max(.06,tail*.32))
        self.add(at, sig*env, volume, pan)

    def noise(self, at, duration, kind="snow", volume=.12, pan=0):
        t=np.arange(int(duration*RATE))/RATE
        raw=rng.normal(0,.35,len(t))
        # Moving-average noise bands without third-party samples.
        smooth=np.convolve(raw,np.ones(35)/35,mode='same')
        bright=raw-np.convolve(raw,np.ones(3)/3,mode='same')
        if kind=="snow":
            sig=(.7*raw+.4*bright)*np.exp(-t*8)*(1+.25*np.sin(t*97)**2)
            env=np.minimum(1,t/.012)
        elif kind=="wind":
            sig=(smooth*4+.08*raw)*(1+.24*np.sin(2*np.pi*1.8*t))
            env=np.sin(np.pi*t/duration)**1.25
        elif kind=="paper":
            sig=(raw*.45+bright*.7)*(0.5+.5*np.sin(t*58)**2)
            env=np.sin(np.pi*t/duration)*np.exp(-t*1.6)
        elif kind=="ice":
            sig=bright*(1+.35*np.sin(t*174)**2)
            env=np.minimum(1,t/.006)*np.exp(-t*14)
        else:
            sig=bright
            env=np.minimum(1,t/.008)*np.exp(-t*18)
        self.add(at,sig*env,volume,pan)

    def sweep(self,at,dur,hz0,hz1,volume=.16,pan=0):
        t=np.arange(int(dur*RATE))/RATE
        phase=2*np.pi*(hz0*t+(hz1-hz0)*t*t/(2*dur))
        env=np.sin(np.pi*t/dur)**.7
        self.add(at,(np.sin(phase)+.22*np.sin(phase*2))*env,volume,pan)

    def hit(self,at,level=.22,deep=82):
        t=np.arange(int(.48*RATE))/RATE
        phase=2*np.pi*(deep*t-28*t*t)
        self.add(at,(np.sin(phase)+.18*np.sin(2*phase))*np.exp(-t*14)*np.minimum(1,t/.008),level)

    def sleigh(self,at,level=.11,pan=0):
        # Multiple little bells jingle together, rather than a single electronic beep.
        for j in range(3):
            off=at+j*.027
            self.noise(off,.11,"metal",level*.85,pan)
            self.note(off, 84+j*3, .075,"bell",level*.32,pan)

    def finish(self,name,music=False,peak=.76):
        dry=self.data.copy()
        # A compact stereo room, not long echo that masks warnings.
        for delay,amount,flip in ((.043,.105,True),(.089,.070,False),(.157,.047,True),(.23,.026,False)):
            n=int(delay*RATE)
            src=dry[:,::-1] if flip else dry
            if self.loop:self.data+=amount*np.roll(src,n,axis=0)
            else:self.data[n:]+=amount*src[:-n]
        self.data=np.tanh(self.data*1.25)
        actual=np.max(np.abs(self.data))
        if actual:self.data*=peak/actual
        if not self.loop:
            n=min(int(.075*RATE),len(self.data)//4)
            self.data[-n:]*=np.linspace(1,0,n)[:,None]
        samples=(np.clip(self.data,-1,1)*32767).astype('<i2')
        with tempfile.TemporaryDirectory() as tmp:
            wav=Path(tmp)/"clip.wav"
            with wave.open(str(wav),"wb") as w:
                w.setnchannels(2);w.setsampwidth(2);w.setframerate(RATE);w.writeframes(samples.tobytes())
            subprocess.run(["ffmpeg","-y","-loglevel","error","-i",str(wav),"-codec:a","libmp3lame",
                            "-b:a","96k" if music else "64k",str(OUT/(name+".mp3"))],check=True)


# Original melody and original 24-bar arrangement. The rhythm is a festive
# 6/8 adventure march in D major, with a minor-key middle section.
# Chords: (root, third, fifth, optional seventh), MIDI note numbers.
D=(50,54,57,62); G=(43,55,59,62); A=(45,57,61,64); Bm=(47,54,59,62)
Em=(40,55,59,64); Fsm=(42,54,57,61)
CHORDS=[D,G,Bm,A,D,Em,G,A,Bm,Fsm,G,D,Em,Bm,G,A,D,G,Bm,A,Em,G,A,D]
MELODY=[
 [74,81,78,76,74,69],[71,74,79,78,74,None],[78,76,74,71,74,78],[76,81,79,76,73,None],
 [74,78,81,78,76,74],[76,79,83,81,79,None],[79,74,71,74,76,79],[81,76,73,76,74,None],
 [71,74,78,81,78,74],[73,76,78,81,78,None],[74,79,83,81,79,74],[78,76,74,69,74,None],
 [76,79,83,79,76,71],[74,78,81,78,74,None],[79,81,83,86,83,81],[81,79,76,73,76,None],
 [74,81,78,76,74,69],[71,74,79,78,74,None],[78,76,74,71,74,78],[76,81,85,81,76,None],
 [79,83,81,79,76,71],[79,74,71,74,79,83],[81,85,81,76,73,76],[74,78,81,74,None,None],
]


def score():
    pulse=.345
    bar=6*pulse
    mix=Mix(bar*len(CHORDS),loop=True)
    for b,(ch,mel) in enumerate(zip(CHORDS,MELODY)):
        start=b*bar
        # The melody has breath, phrased accents and a richer orchestration after bar 16.
        for i,n in enumerate(mel):
            if n is not None:
                mix.note(start+i*pulse,n,pulse*.81,"celesta",.13 if b<8 else .15,-.1)
                if i in (0,3) or b>=16:
                    mix.note(start+i*pulse,n-12,pulse*.90,"flute",.075,.25)
        mix.note(start,ch[0],bar*.93,"bass",.16,.0)
        mix.note(start+3*pulse,ch[0]+12,3*pulse*.9,"bass",.085,.02)
        for k,n in enumerate(ch[1:]):
            mix.note(start,n,bar*.94,"strings",.07,(-.6,.1,.6)[k])
        for i in range(6):
            note=ch[1+(i%3)]+(12 if i in (1,4) else 0)
            mix.note(start+i*pulse,note,pulse*.6,"pluck",.12 if i in (0,3) else .075,-.48 if i%2 else .48)
            if b not in (8,9,10,11) and i in (0,2,3,5):
                mix.sleigh(start+i*pulse,.065 if i in (0,3) else .035,.55 if i%2 else -.55)
        if b>=16 and b%2==0:
            mix.note(start, ch[2]+12, .8,"bell",.065,.6)
        if b not in (8,9,10,11):
            mix.hit(start,.06,72);mix.hit(start+3*pulse,.035,65)
    mix.finish("site_music",music=True,peak=.70)


# Key-specific motifs. Alerts have distinctive pitch/rhythm and a harder
# attack; success/loot are clear major arpeggios; loss uses descending minor.
MOTIFS={
 "countdown_tick":([81],"tick",.55),"go":([62,69,74,78,81],"fanfare",2.5),
 "end":([81,78,76,74],"resolve",2.7),"end_win":([74,78,81,86,90],"fanfare",3.7),
 "end_lose":([78,76,73,71],"loss",2.7),"hunter_near":([62,69,62],"near",2.0),
 "hunter_close":([76,74,76,74],"danger",1.9),"zone_out":([79,67,79,67],"zone",2.1),
 "zone_back":([69,74,78],"success",1.85),"zone_shrink":([81,78,74,69],"zone_soon",2.7),
 "gps_lost":([76,69,64],"gps",1.9),"snowball_hit":([86,81],"impact",1.1),
 "snowball_miss":([74],"miss",.85),"life_hit":([62,55],"hit",1.4),
 "caught":([76,72,67,62],"loss",2.0),"mission_new":([69,74,78],"success",1.65),
 "mission_done":([74,78,81,86],"gift",2.7),"lootbox_open":([74,81,86,90],"gift",2.75),
 "power":([69,74,81],"magic",1.65),"freeze":([88,85,81],"ice",1.65),
 "item":([74,81],"success",1.45),"shelter":([62,66,69],"wind",2.0),
 "target_start":([64,71,64,76],"danger",2.1),"target_end":([74,78],"success",1.5),
 "location_reveal":([81,76,81],"tick",1.35),"tracked":([69,76,69],"magic",1.5),
 "mission_fail":([78,74,71],"loss",1.6),"offline_start":([76,69],"wind",1.6),
 "offline_end":([69,74,81],"success",1.6),"badge":([74,78,81,86],"gift",2.05),
 "chat":([81,85],"tick",.85),"photo":([78,81],"tick",.95),"pause":([74,69],"resolve",1.1),
 "resume":([69,74,78],"success",1.35),"speed_warning":([76,69],"danger",1.3),
 "hazard":([71,66],"ice",1.35),"emergency":([81,69,81,69,81],"zone",2.6),
 "player_left":([76,74,69],"resolve",1.55)
}


def effect(name,notes,mode,duration):
    m=Mix(duration)
    danger=mode in ("danger","zone","zone_soon","gps","hit","near")
    if mode in ("danger","zone","zone_soon","gps","near"):
        spacing=.34 if mode!="near" else .50
        for i,n in enumerate(notes):
            t=.035+i*spacing
            m.hit(t,.28 if mode!="near" else .17,80 if mode!="near" else 60)
            m.note(t,n-12,.16,"brass",.21 if mode!="near" else .10)
            m.note(t,n,.12,"bell",.12,(-.15 if i%2 else .15))
            if mode=="zone":m.sweep(t+.025,.25,670,900,.15)
            elif mode=="danger":m.sweep(t+.03,.17,530,680,.12)
            else:m.sleigh(t+.05,.10,.35)
    elif mode=="fanfare":
        for i,n in enumerate(notes):
            t=.055+i*.19
            m.note(t,n,.33,"brass",.18)
            m.note(t,n+12,.18,"celesta",.10,.35)
            m.note(t,n-12,.5,"strings",.10,-.3)
            m.sleigh(t,.09)
        m.hit(.06,.17);m.hit(.85,.18)
        for n in (62,66,69,74):m.note(.91,n,1.05,"strings",.10)
    elif mode=="gift":
        m.noise(.015,.42,"paper",.40,-.2)
        m.hit(.23,.15,95)
        m.sweep(.22,.45,440,1200,.11,.25)
        for i,n in enumerate(notes):
            t=.28+i*.16
            m.note(t,n,.35,"celesta",.23,-.25 if i%2 else .25)
            m.note(t,n+12,.25,"bell",.085,.4)
        for i in range(4):m.sleigh(.45+i*.14,.065,(-1)**i*.5)
    elif mode in ("miss","impact","hit"):
        m.noise(0,.25,"wind",.25,-.3);m.sweep(.015,.25,1000,430,.11,.4)
        if mode!="miss":m.noise(.24,.27,"snow",.65);m.hit(.25,.28,88)
        else:m.noise(.24,.20,"snow",.13)
        for i,n in enumerate(notes):m.note(.28+i*.16,n,.20,"celesta",.16 if mode!="hit" else .10)
    elif mode in ("magic","ice"):
        m.sweep(.015,.32,350,1400,.14)
        for i in range(5):m.noise(.05+i*.07,.12,"ice",.26,(-1)**i*.5)
        for i,n in enumerate(notes):m.note(.10+i*.18,n,.28,"bell",.14)
    elif mode in ("wind","loss"):
        m.noise(.02,duration*.8,"wind",.28)
        for i,n in enumerate(notes):
            t=.06+i*.25
            m.note(t,n,.45,"flute",.16);m.note(t,n-12,.55,"strings",.11)
    else:
        for i,n in enumerate(notes):
            t=.04+i*.17
            m.note(t,n,.25,"celesta",.21,(-.2 if i%2 else .2))
            if mode!="tick":m.note(t,n-12,.35,"strings",.08)
        if mode=="success":m.sleigh(.10,.09)
    m.finish(name,peak=.83 if danger else .68 if mode=="tick" else .76)


def intro():
    m=Mix(11.0)
    pulse=.39
    for b in range(4):
        ch=CHORDS[b];start=b*6*pulse
        for i,n in enumerate(MELODY[b]):
            if n is not None:
                m.note(start+i*pulse,n,.30,"celesta",.17,-.16)
                if b>=2:m.note(start+i*pulse,n-12,.33,"brass",.13,.25)
        for n in ch:m.note(start,n,2.1,"strings",.09,0)
        for i in (0,2,3,5):m.sleigh(start+i*pulse,.10,.4)
        m.hit(start,.16,70)
    for n in (62,66,69,74,81):m.note(9.38,n,1.05,"bell",.11)
    m.finish("intro",music=True,peak=.77)


def atmos():
    for name in ("ambient","ambient_sleigh","ambient_footsteps","ambient_chimes"):
        m=Mix(4.0)
        m.noise(.02,3.8,"wind",.22)
        if name=="ambient_sleigh":
            for i in range(8):m.sleigh(.32+i*.26,.08+i*.006, -.8+i*.20)
        elif name=="ambient_footsteps":
            for i in range(5):m.noise(.38+i*.57,.28,"snow",.45,(-1)**i*.25);m.hit(.4+i*.57,.07,60)
        elif name=="ambient_chimes":
            for i,n in enumerate((79,86,83,81)):m.note(.4+i*.68,n,.7,"bell",.11,(-1)**i*.55)
        else:
            for i,n in enumerate((74,81,78)):m.note(.48+i*.8,n,.55,"celesta",.075,.3)
        m.finish(name,peak=.40)


if __name__=="__main__":
    score()
    intro()
    atmos()
    for event,(notes,mode,duration) in MOTIFS.items():
        effect(event,notes,mode,duration)
