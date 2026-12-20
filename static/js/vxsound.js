/* VenTrax sound engine.
 *
 *   VXSound.init({code: 'ABC123'})   load the theme of a game (or the site default)
 *   VXSound.play('hunter_near')      play a random clip of that event (or the synth fallback)
 *   VXSound.stop('intro')            stop a playing event
 *   VXSound.nearby(distanceM)        runner: drives hunter_near / hunter_close from a distance
 *
 * Browsers only allow sound after a tap. We unlock on the very first touch/click anywhere
 * (no popup, no extra button), and the theme + audio files are cached by the service worker.
 */
(function () {
  'use strict';
  var Ctx = window.AudioContext || window.webkitAudioContext;
  var ctx = null, master = null;
  var theme = null, buffers = {}, playing = {}, lastPlayed = {};
  var themeEpoch=0, initEpoch=0, eventEpoch={};
  var unlocked = false, pending = [], compactHint = false;
  var muted = false, ambientMuted=false, testHook = null;
  try { muted = localStorage.getItem('vx_muted') === '1'; ambientMuted=localStorage.getItem('vx_ambient_muted')==='1'; } catch (e) {}

  function now() { return Date.now(); }
  function pick(arr) { return arr[Math.floor(Math.random() * arr.length)]; }

  function ensureCtx() {
    if (!Ctx) return null;
    if (!ctx) {
      ctx = new Ctx();
      master = ctx.createGain();
      master.connect(ctx.destination);
      applyVolume();
    }
    return ctx;
  }
  function applyVolume() {
    if (!master) return;
    var v = theme ? theme.volume / 100 : 0.8;
    master.gain.value = muted ? 0 : v;
  }

  function unlock() {
    if (unlocked && ctx && ctx.state === 'running') { hideTapHint(); return; }
    var c = ensureCtx();
    if (!c) { unlocked = true; flush(); return; }
    var go = function () {
      unlocked = true; hideTapHint();
      // a silent blip makes iOS Safari treat the context as user-started
      try { var o = c.createOscillator(), g = c.createGain(); g.gain.value = 0; o.connect(g); g.connect(c.destination); o.start(); o.stop(c.currentTime + 0.01); } catch (e) {}
      flush();
      if (musicWanted) startMusicNow();
    };
    if (c.state !== 'running') c.resume().then(function(){ if(c.state==='running')go(); }, function(){}); else go();
  }
  var unlockEvents = ['touchstart', 'touchend', 'pointerdown', 'click', 'keydown'];
  function removeUnlockListeners() { unlockEvents.forEach(function (e) { document.removeEventListener(e, unlock, true); }); }
  unlockEvents.forEach(function (e) { document.addEventListener(e, unlock, true); });
  // Returning to the tab/app can suspend the context again.
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible' && ctx && ctx.state !== 'running' && unlocked) ctx.resume();
  });
  // Sounds asked for before the first tap / before the theme loaded wait a few seconds, then are dropped
  // (a "hunter is near" sound that arrives 2 minutes late is worse than none).
  function later(fn) {
    pending.push({fn: fn, at: now()}); if (pending.length > 12) pending.shift();
    if (!unlocked) showTapHint();
  }
  // A new page starts "locked" again (browser rule). Tell the player once, instead of staying silent.
  var hintEl = null;
  function showTapHint() {
    if (compactHint || hintEl || !document.body || muted) return;
    hintEl = document.createElement('div');
    hintEl.setAttribute('role', 'button');
    hintEl.textContent = '\uD83D\uDD0A Tik op het scherm voor geluid en trillen';
    hintEl.style.cssText = 'position:fixed;left:50%;top:64px;transform:translateX(-50%);z-index:99999;background:rgba(0,0,0,.82);color:#fff;border:1px solid rgba(255,255,255,.25);border-radius:999px;padding:9px 16px;font:600 13px system-ui,sans-serif;box-shadow:0 4px 20px rgba(0,0,0,.5)';
    document.body.appendChild(hintEl);
  }
  function hideTapHint() { if (hintEl) { hintEl.remove(); hintEl = null; } }
  function flush() { var q = pending; pending = []; q.forEach(function (p) { if (now() - p.at < 20000) p.fn(); }); }

  // ---------- loading ----------
  function loadBuffer(url) {
    if (buffers[url]) return buffers[url];
    buffers[url] = fetch(url).then(function (r) {
      if (!r.ok) throw new Error('http ' + r.status);
      return r.arrayBuffer();
    }).then(function (ab) {
      var c = ensureCtx();
      return new Promise(function (res, rej) { c.decodeAudioData(ab, res, rej); });
    }).catch(function () { delete buffers[url]; return null; });
    return buffers[url];
  }
  function preload() {
    if (!theme || !Ctx) return;
    Object.keys(theme.events).forEach(function (ev) {
      // Critical alerts and first-use sounds are preloaded; other clips load on demand.
      if(theme.skin==='christmas' && !['zone_out','zone_back','zone_shrink','gps_lost','life_hit','go','intro','countdown_tick','snowball_hit','snowball_miss','lootbox_open','ambient','hunter_near','hunter_close'].includes(ev))return;
      theme.events[ev].forEach(function (c) { loadBuffer(c.url); });
    });
  }

  // ---------- synth fallbacks (so a brand-new theme is never silent) ----------
  function osc(type, f0, f1, t0, dur, vol, dest) {
    var c = ctx, o = c.createOscillator(), g = c.createGain();
    o.type = type; o.frequency.setValueAtTime(f0, t0);
    if (f1 && f1 !== f0) o.frequency.exponentialRampToValueAtTime(Math.max(1, f1), t0 + dur);
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.exponentialRampToValueAtTime(Math.max(0.0002, vol), t0 + Math.min(0.03, dur / 4));
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    o.connect(g); g.connect(dest || master); o.start(t0); o.stop(t0 + dur + 0.05);
    return o;
  }
  function noise(t0, dur, vol, filterType, f0, f1, dest) {
    var c = ctx, n = Math.max(1, Math.floor(c.sampleRate * dur));
    var buf = c.createBuffer(1, n, c.sampleRate), d = buf.getChannelData(0);
    for (var i = 0; i < n; i++) d[i] = Math.random() * 2 - 1;
    var s = c.createBufferSource(); s.buffer = buf;
    var f = c.createBiquadFilter(); f.type = filterType || 'bandpass';
    f.frequency.setValueAtTime(f0 || 800, t0);
    if (f1) f.frequency.exponentialRampToValueAtTime(f1, t0 + dur);
    f.Q.value = 3;
    var g = c.createGain();
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.exponentialRampToValueAtTime(Math.max(0.0002, vol), t0 + dur * 0.3);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    s.connect(f); f.connect(g); g.connect(dest || master); s.start(t0); s.stop(t0 + dur + 0.05);
  }
  function heartbeat(t0, vol, bpm) {
    var gap = 60 / (bpm || 70);
    osc('sine', 62, 38, t0, 0.16, vol);
    osc('sine', 56, 34, t0 + 0.18, 0.2, vol * 0.8);
    return gap;
  }
  function drone(t0, dur, base, vol) {
    osc('sawtooth', base, base * 0.97, t0, dur, vol * 0.5);
    osc('sawtooth', base * 1.5, base * 1.47, t0, dur, vol * 0.25);
    osc('sine', base / 2, base / 2, t0, dur, vol * 0.6);
  }
  function whisper(t0, dur, vol) { noise(t0, dur, vol, 'bandpass', 2600, 1400); noise(t0 + 0.1, dur, vol * 0.7, 'bandpass', 3400, 1800); }
  function bell(t0, f, vol) { osc('sine', f, f, t0, 2.2, vol); osc('sine', f * 2.76, f * 2.76, t0, 1.4, vol * 0.4); osc('sine', f * 5.4, f * 5.4, t0, 0.7, vol * 0.2); }
  function scream(t0, vol) { osc('sawtooth', 900, 1900, t0, 0.5, vol * 0.4); osc('square', 1100, 2300, t0, 0.5, vol * 0.2); noise(t0, 0.5, vol * 0.5, 'bandpass', 2500, 4200); }
  function creak(t0, vol) { osc('sawtooth', 160, 90, t0, 0.9, vol * 0.3); noise(t0, 0.9, vol * 0.3, 'bandpass', 500, 220); }
  function bat(t0, vol) { for (var i = 0; i < 5; i++) noise(t0 + i * 0.07, 0.09, vol * 0.5, 'highpass', 1800, 900); }
  function tick(t0, f, vol) { osc('square', f, f, t0, 0.08, vol); }

  var SYNTH = {
    halloween: {
      intro: function (t, v) { drone(t, 6, 55, v); bell(t + 0.2, 220, v * 0.5); bell(t + 2.8, 196, v * 0.4); whisper(t + 4, 1.6, v * 0.2); },
      countdown_tick: function (t, v) { heartbeat(t, v * 0.9, 90); },
      go: function (t, v) { scream(t, v * 0.7); drone(t, 2.4, 70, v); bell(t, 330, v * 0.5); },
      end: function (t, v) { drone(t, 3.2, 49, v); bell(t, 174, v * 0.6); bell(t + 1.4, 147, v * 0.5); },
      end_win: function (t, v) { bell(t, 392, v * 0.5); bell(t + 0.5, 523, v * 0.5); bell(t + 1, 659, v * 0.5); },
      end_lose: function (t, v) { drone(t, 3.4, 44, v); creak(t + 0.3, v); },
      ambient: function (t, v) { pick([function () { whisper(t, 1.8, v * 0.45); }, function () { creak(t, v); }, function () { bat(t, v); }, function () { bell(t, 130, v * 0.6); }])(); },
      hunter_near: function (t, v) { var g = heartbeat(t, v, 78); heartbeat(t + g, v, 78); whisper(t + 0.2, 1.2, v * 0.25); },
      hunter_close: function (t, v) { var g = heartbeat(t, v * 1.2, 125); heartbeat(t + g, v * 1.2, 125); heartbeat(t + g * 2, v * 1.2, 125); noise(t, 0.6, v * 0.25, 'bandpass', 3000, 1500); },
      zone_out: function (t, v) { drone(t, 1.6, 82, v); osc('sawtooth', 300, 120, t, 1.2, v * 0.3); whisper(t, 1.2, v * 0.3); },
      zone_back: function (t, v) { bell(t, 262, v * 0.4); bell(t + 0.25, 330, v * 0.4); },
      zone_shrink: function (t, v) { drone(t, 2.6, 62, v); osc('sawtooth', 500, 90, t, 2.2, v * 0.25); noise(t, 2.2, v * 0.3, 'bandpass', 600, 150); bell(t + 0.1, 147, v * 0.5); },
      speed_warning: function (t, v) { creak(t, v * 0.9); },
      caught: function (t, v) { scream(t, v); drone(t, 1.8, 60, v * 0.8); },
      mission_new: function (t, v) { bell(t, 330, v * 0.45); bell(t + 0.3, 440, v * 0.45); whisper(t, 1.0, v * 0.2); },
      mission_done: function (t, v) { bell(t, 523, v * 0.5); bell(t + 0.18, 659, v * 0.5); bell(t + 0.36, 784, v * 0.5); },
      lootbox_open: function (t, v) { creak(t, v * 0.8); bell(t + 0.7, 392, v * 0.5); bell(t + 0.95, 523, v * 0.4); },
      offline_start: function (t, v) { noise(t, 1.1, v * 0.4, 'lowpass', 1500, 120); osc('sine', 400, 60, t, 1.0, v * 0.4); },
      offline_end: function (t, v) { noise(t, 0.8, v * 0.35, 'lowpass', 120, 1800); osc('sine', 80, 500, t, 0.7, v * 0.35); },
      target_start: function (t, v) { drone(t, 1.4, 90, v); osc('square', 880, 880, t, 0.12, v * 0.35); osc('square', 880, 880, t + 0.2, 0.12, v * 0.35); osc('square', 880, 880, t + 0.4, 0.12, v * 0.35); },
      target_end: function (t, v) { bell(t, 220, v * 0.5); },
      power: function (t, v) { osc('sawtooth', 200, 800, t, 0.5, v * 0.3); noise(t, 0.5, v * 0.25, 'bandpass', 800, 3000); },
      hazard: function (t, v) { noise(t, 0.7, v * 0.8, 'lowpass', 600, 60); osc('sine', 120, 30, t, 0.7, v * 0.8); },
      pause: function (t, v) { bell(t, 196, v * 0.4); },
      resume: function (t, v) { bell(t, 262, v * 0.4); },
      chat: function (t, v) { tick(t, 520, v * 0.15); },
      photo: function (t, v) { noise(t, 0.1, v * 0.4, 'highpass', 3000, 3000); },
      badge: function (t, v) { bell(t, 523, v * 0.4); bell(t + 0.2, 784, v * 0.4); },
      emergency: function (t, v) { for (var i = 0; i < 4; i++) { osc('square', 800, 800, t + i * 0.3, 0.14, v * 0.4); osc('square', 600, 600, t + i * 0.3 + 0.15, 0.14, v * 0.4); } },
      location_reveal: function (t, v) { bell(t, 196, v * 0.6); whisper(t + 0.1, 1.0, v * 0.3); heartbeat(t + 0.4, v * 0.8, 100); },
      freeze: function (t, v) { noise(t, 1.2, v * 0.5, 'highpass', 6000, 2500); bell(t, 1047, v * 0.35); bell(t + 0.15, 1319, v * 0.3); },
      tracked: function (t, v) { for (var i = 0; i < 3; i++) osc('square', 1400, 1400, t + i * 0.18, 0.08, v * 0.3); drone(t, 1.2, 70, v * 0.6); },
      item: function (t, v) { osc('sawtooth', 120, 900, t, 0.45, v * 0.35); bell(t + 0.4, 523, v * 0.35); },
      mission_fail: function (t, v) { bell(t, 220, v * 0.5); bell(t + 0.35, 185, v * 0.5); creak(t + 0.6, v * 0.6); },
      shelter: function (t, v) { creak(t, v * 0.7); osc('sine', 110, 110, t + 0.6, 0.8, v * 0.4); },
      player_left: function (t, v) { creak(t, v * 0.6); }
    },
    classic: {
      snowball_hit: function(t,v){tick(t,784,v*.3);tick(t+.15,1047,v*.4);},
      snowball_miss: function(t,v){osc('sine',440,180,t,.25,v*.3);},
      life_hit: function(t,v){tick(t,220,v*.45);tick(t+.16,165,v*.45);},
      gps_lost: function(t,v){tick(t,880,v*.45);tick(t+.2,440,v*.45);},
      intro: function (t, v) { tick(t, 392, v * 0.3); tick(t + 0.15, 523, v * 0.3); tick(t + 0.3, 659, v * 0.3); },
      countdown_tick: function (t, v) { tick(t, 660, v * 0.3); },
      go: function (t, v) { tick(t, 523, v * 0.4); tick(t + 0.12, 659, v * 0.4); tick(t + 0.24, 784, v * 0.5); },
      end: function (t, v) { tick(t, 523, v * 0.4); tick(t + 0.2, 392, v * 0.4); tick(t + 0.4, 262, v * 0.5); },
      hunter_near: function (t, v) { tick(t, 440, v * 0.3); tick(t + 0.2, 440, v * 0.3); },
      hunter_close: function (t, v) { tick(t, 880, v * 0.3); tick(t + 0.12, 880, v * 0.3); tick(t + 0.24, 880, v * 0.3); },
      zone_out: function (t, v) { for (var i = 0; i < 3; i++) { osc('sawtooth', 520, 520, t + i * 0.32, 0.18, v * 0.3); osc('sawtooth', 390, 390, t + i * 0.32 + 0.16, 0.14, v * 0.3); } },
      zone_back: function (t, v) { tick(t, 523, v * 0.3); tick(t + 0.12, 784, v * 0.35); },
      end_win: function (t, v) { tick(t, 523, v * 0.35); tick(t + 0.15, 659, v * 0.35); tick(t + 0.3, 784, v * 0.4); tick(t + 0.5, 1047, v * 0.45); },
      end_lose: function (t, v) { tick(t, 392, v * 0.35); tick(t + 0.2, 330, v * 0.35); tick(t + 0.4, 262, v * 0.4); },
      location_reveal: function (t, v) { tick(t, 988, v * 0.35); tick(t + 0.14, 988, v * 0.35); tick(t + 0.28, 740, v * 0.4); },
      freeze: function (t, v) { osc('sine', 1800, 600, t, 0.6, v * 0.3); tick(t + 0.05, 1568, v * 0.2); },
      tracked: function (t, v) { for (var i = 0; i < 4; i++) tick(t + i * 0.15, 1200, v * 0.3); },
      item: function (t, v) { osc('sine', 200, 1200, t, 0.35, v * 0.3); tick(t + 0.35, 880, v * 0.3); },
      mission_fail: function (t, v) { tick(t, 440, v * 0.35); tick(t + 0.2, 349, v * 0.35); tick(t + 0.4, 294, v * 0.4); },
      shelter: function (t, v) { tick(t, 330, v * 0.3); tick(t + 0.15, 440, v * 0.3); },
      player_left: function (t, v) { tick(t, 392, v * 0.25); tick(t + 0.15, 330, v * 0.25); },
      zone_shrink: function (t, v) { osc('sawtooth', 600, 200, t, 1.2, v * 0.25); tick(t + 0.1, 440, v * 0.3); tick(t + 0.4, 330, v * 0.3); },
      speed_warning: function (t, v) { osc('sawtooth', 330, 330, t, 0.4, v * 0.2); },
      caught: function (t, v) { tick(t, 330, v * 0.4); tick(t + 0.15, 247, v * 0.4); },
      mission_new: function (t, v) { tick(t, 440, v * 0.3); tick(t + 0.15, 660, v * 0.3); },
      mission_done: function (t, v) { tick(t, 523, v * 0.3); tick(t + 0.1, 659, v * 0.3); tick(t + 0.2, 880, v * 0.35); },
      lootbox_open: function (t, v) { tick(t, 523, v * 0.3); tick(t + 0.1, 659, v * 0.3); tick(t + 0.2, 784, v * 0.4); },
      offline_start: function (t, v) { osc('sine', 600, 200, t, 0.5, v * 0.3); },
      offline_end: function (t, v) { osc('sine', 200, 600, t, 0.5, v * 0.3); },
      target_start: function (t, v) { tick(t, 880, v * 0.35); tick(t + 0.2, 880, v * 0.35); },
      target_end: function (t, v) { tick(t, 440, v * 0.3); },
      power: function (t, v) { osc('sine', 300, 900, t, 0.4, v * 0.3); },
      hazard: function (t, v) { osc('sawtooth', 200, 60, t, 0.5, v * 0.4); },
      pause: function (t, v) { tick(t, 330, v * 0.3); },
      resume: function (t, v) { tick(t, 523, v * 0.3); },
      chat: function (t, v) { tick(t, 660, v * 0.15); },
      photo: function (t, v) { tick(t, 1200, v * 0.15); },
      badge: function (t, v) { tick(t, 523, v * 0.3); tick(t + 0.1, 659, v * 0.3); tick(t + 0.2, 784, v * 0.3); tick(t + 0.3, 1047, v * 0.4); },
      emergency: function (t, v) { for (var i = 0; i < 3; i++) tick(t + i * 0.25, 900, v * 0.4); }
    }
  };
  // Original short Christmas-inspired motifs (not recordings of commercial music).
  function chimes(t,v,notes,spacing){notes.forEach(function(f,i){bell(t+i*spacing,f,v*.31);});}
  function sleigh(t,v){for(var i=0;i<5;i++)noise(t+i*.13,.09,v*.20,'highpass',4500,6500);chimes(t+.08,v,[659,880,1047],.19);}
  SYNTH.christmas = {
    intro:function(t,v){chimes(t,v,[523,659,784,880,784,659,587,784,1047],.32);},
    countdown_tick:function(t,v){bell(t,880,v*.4);},
    go:function(t,v){sleigh(t,v);chimes(t+.55,v,[523,659,784,1047],.16);},
    end:function(t,v){chimes(t,v,[784,659,523,392,523],.27);},
    end_win:function(t,v){sleigh(t,v);chimes(t+.7,v,[659,784,988,1047],.2);},
    end_lose:function(t,v){chimes(t,v,[523,440,349,262],.35);},
    ambient:function(t,v){pick([function(){sleigh(t,v*.65);},function(){chimes(t,v*.6,[698,880,1175],.28);},function(){noise(t,1.4,v*.12,'lowpass',700,180);chimes(t+.2,v*.55,[784,659,587],.3);}])();},
    hunter_near:function(t,v){chimes(t,v,[392,392,523],.26);},
    hunter_close:function(t,v){chimes(t,v,[523,523,659,523],.13);},
    zone_out:function(t,v){for(var i=0;i<4;i++){tick(t+i*.22,i%2?392:784,v*.35);}bell(t,196,v*.22);},
    zone_back:function(t,v){chimes(t,v,[523,784,1047],.14);},
    zone_shrink:function(t,v){chimes(t,v,[1047,784,523,392],.25);},
    caught:function(t,v){chimes(t,v,[659,523,330,262],.21);},
    life_hit:function(t,v){chimes(t,v,[349,262,196],.15);},
    snowball_hit:function(t,v){sleigh(t,v);chimes(t+.3,v,[784,1047],.12);},
    snowball_miss:function(t,v){noise(t,.25,v*.24,'highpass',2500,1000);chimes(t,v,[659,440],.15);},
    gps_lost:function(t,v){tick(t,880,v*.4);tick(t+.25,440,v*.4);bell(t+.5,262,v*.25);},
    mission_new:function(t,v){chimes(t,v,[440,659,880],.22);},
    mission_done:function(t,v){chimes(t,v,[523,659,784,1047],.15);},
    lootbox_open:function(t,v){sleigh(t,v);chimes(t+.3,v,[587,740,880],.18);},
    location_reveal:function(t,v){chimes(t,v,[880,659,880],.18);},
    badge:function(t,v){chimes(t,v,[523,659,784,1047],.14);},
    freeze:function(t,v){chimes(t,v,[1319,1047,880],.12);},
    target_start:function(t,v){chimes(t,v,[392,523,392,523],.17);},
    target_end:function(t,v){chimes(t,v,[523,659],.2);},
    chat:function(t,v){chimes(t,v*.7,[784,988],.12);}
  };
  function synthFor(ev) {
    var set = SYNTH[(theme && theme.skin) || 'classic'] || SYNTH.classic;
    return set[ev] || (SYNTH.classic[ev]);
  }

  // ---------- public API ----------
  function play(ev, opts) {
    if(ambientMuted&&(ev==='ambient'||ev==='site_music'))return;
    opts = opts || {};
    var cooldown = opts.cooldown || 0;
    if (cooldown && lastPlayed[ev] && now() - lastPlayed[ev] < cooldown) return;
    lastPlayed[ev] = now();
    if (testHook) testHook(ev);
    // Visual hook (red pulse etc.) fires even when muted or still locked.
    try { document.dispatchEvent(new CustomEvent('vx:play', {detail: ev})); } catch (e) {}
    if (!theme || !unlocked) { later(function () { doPlay(ev, opts); }); return; }
    doPlay(ev, opts);
  }
  function doPlay(ev, opts) {
    if(ambientMuted&&(ev==='ambient'||ev==='site_music'))return;
    var c = ensureCtx(); if (!c || muted) return;
    if (c.state !== 'running') { try { c.resume(); } catch (e) {} }          // phones suspend audio when the screen locks
    var clips = theme.events[ev];
    var epoch=themeEpoch, eventId=(eventEpoch[ev]||0)+1; eventEpoch[ev]=eventId;
    if (clips && clips.length) {
      var clip = pick(clips);
      loadBuffer(clip.url).then(function (buf) {
        if(epoch!==themeEpoch||eventId!==eventEpoch[ev]||muted||(ambientMuted&&OPTIONAL[ev]))return;
        if (!buf) { fallback(ev); return; }
        var offset = opts.offset || 0;
        if (offset >= buf.duration - 0.3) return;   // that part of the clip is already over
        stop(ev);
        var src = c.createBufferSource(); src.buffer = buf;
        var g = c.createGain(); g.gain.value = (clip.volume == null ? 100 : clip.volume) / 100;
        src.connect(g); g.connect(master);
        src.start(0, Math.max(0, offset));
        playing[ev] = src;
        src.onended = function () { if (playing[ev] === src) delete playing[ev]; };
      });
      return;
    }
    fallback(ev);
  }
  var OPTIONAL = {site_music: 1, ambient: 1};          // only these follow the "built-in sounds" switch
  function fallback(ev) {
    if (!theme || (!theme.synth && OPTIONAL[ev])) return;
    var fn = synthFor(ev); if (!fn) return;
    try { fn(ctx.currentTime + 0.02, 0.7); } catch (e) {}
  }
  function stop(ev) {
    eventEpoch[ev]=(eventEpoch[ev]||0)+1;
    var s = playing[ev];
    if (s) { try { s.stop(); } catch (e) {} delete playing[ev]; }
  }
  function stopAll() { Object.keys(eventEpoch).forEach(stop);Object.keys(playing).forEach(stop); }
  function isPlaying(ev) { return !!playing[ev]; }
  function has(ev) { return !!(theme && ((theme.events[ev] && theme.events[ev].length) || (theme.skin === 'christmas' && SYNTH.christmas[ev]))); }

  // Runner: distance (m) to the nearest hunter.
  // Rule: the near/close sound plays ONCE when a hunter comes inside the radius. It plays again only after the
  // runner has been outside that radius for REARM_MS (1 minute). Coming back within that minute stays silent.
  var REARM_MS = 60000, HYSTERESIS_M = 10;
  var zones = {near: {armed: true, outsideSince: 0}, close: {armed: true, outsideSince: 0}};
  function track(z, d, radius) {
    if (d <= radius) { z.outsideSince = 0; if (z.armed) { z.armed = false; return true; } return false; }
    if (d > radius + HYSTERESIS_M) {            // clearly outside (a few metres of GPS jitter do not count)
      if (!z.outsideSince) z.outsideSince = now();
      if (now() - z.outsideSince >= REARM_MS) z.armed = true;
    }
    return false;
  }
  function nearby(distM) {
    if (!theme || distM === null || distM === undefined) return;
    var close = track(zones.close, distM, theme.close_m);
    var near = track(zones.near, distM, theme.near_m);
    if (close) { zones.near.armed = false; play('hunter_close'); }
    else if (near) play('hunter_near');
  }

  // Background music on the site (not in the lobby / game). A theme clip loops; without one a soft built-in drone plays.
  var musicWanted = false;
  function synthPad(c) {
    var spooky = theme && theme.skin === 'halloween';
    var notes = spooky ? [55, 65.4, 82.4, 110.4] : (theme && theme.skin === 'christmas' ? [130.81,196,261.63,329.63] : [110,164.8,220,277.2]);
    var out = c.createGain(); out.gain.value = 0;
    var filter = c.createBiquadFilter(); filter.type = 'lowpass'; filter.frequency.value = spooky ? 380 : 900;
    filter.connect(out); out.connect(master);
    var nodes = [];
    notes.forEach(function (f, i) {
      var o = c.createOscillator(); o.type = spooky ? 'sawtooth' : 'triangle'; o.frequency.value = f * (1 + (i % 2 ? 0.003 : -0.003));
      var g = c.createGain(); g.gain.value = spooky ? 0.05 : 0.06;
      o.connect(g); g.connect(filter); o.start(); nodes.push(o);
    });
    var lfo = c.createOscillator(); lfo.frequency.value = spooky ? 0.07 : 0.1;
    var lg = c.createGain(); lg.gain.value = spooky ? 180 : 300; lfo.connect(lg); lg.connect(filter.frequency); lfo.start(); nodes.push(lfo);
    out.gain.linearRampToValueAtTime(0.55, c.currentTime + 4);      // fade in
    return {stop: function () {
      try { out.gain.cancelScheduledValues(c.currentTime); out.gain.setValueAtTime(out.gain.value, c.currentTime); out.gain.linearRampToValueAtTime(0, c.currentTime + 0.4); } catch (e) {}
      setTimeout(function () { nodes.forEach(function (o) { try { o.stop(); } catch (e) {} }); }, 600);
    }};
  }
  function startMusicNow() {
    if(ambientMuted)return;
    var c = ensureCtx(); if (!c || muted || !theme || playing.site_music) return;
    var clips = theme.events.site_music;
    if (clips && clips.length) {
      var clip = pick(clips);
      var reservation = {stop: function () {}};
      playing.site_music = reservation;                 // reserve (the clip loads asynchronously)
      var currentTheme=theme;
      loadBuffer(clip.url).then(function (buf) {
        if(playing.site_music!==reservation||theme.id!==currentTheme.id||theme.version!==currentTheme.version)return;
        if (!musicWanted || muted || ambientMuted) { delete playing.site_music; return; }
        if(!buf){delete playing.site_music;if(theme.synth)playing.site_music=synthPad(c);return;}
        var src = c.createBufferSource(); src.buffer = buf; src.loop = true;
        var g = c.createGain(); g.gain.value = (clip.volume == null ? 100 : clip.volume) / 100 * 0.6;
        src.connect(g); g.connect(master); src.start(0);
        playing.site_music = src;
      });
    } else if (theme.synth) {
      playing.site_music = synthPad(c);
    }
  }
  function startMusic() { musicWanted = true; if (unlocked && theme) startMusicNow(); else if (!unlocked) showTapHint(); }
  function stopMusic() { musicWanted = false; stop('site_music'); }

  // Random spooky sounds while a game runs.
  var ambientTimer = null;
  function startAmbient() {
    stopAmbient();
    if (!theme || ambientMuted) return;
    var run = function () {
      var lo = theme.ambient_min * 1000, hi = Math.max(lo + 1000, theme.ambient_max * 1000);
      ambientTimer = setTimeout(function () {
        if (document.visibilityState === 'visible') play('ambient');
        run();
      }, lo + Math.random() * (hi - lo));
    };
    if ((theme.synth && (theme.skin === 'halloween' || theme.skin === 'christmas')) || (theme.events.ambient||[]).length) run();
  }
  function stopAmbient() { if (ambientTimer) { clearTimeout(ambientTimer); ambientTimer = null; } stop('ambient'); }
  function setAmbientMuted(value){
    ambientMuted=!!value;
    try{localStorage.setItem('vx_ambient_muted',ambientMuted?'1':'0');}catch(e){}
    if(ambientMuted){stopAmbient();stop('site_music');}else if(musicWanted&&unlocked)startMusicNow();
    document.dispatchEvent(new CustomEvent('vx:ambient-mute',{detail:ambientMuted}));
  }

  function setMuted(m) {
    muted = !!m;
    try { localStorage.setItem('vx_muted', muted ? '1' : '0'); } catch (e) {}
    applyVolume();
    if (muted) stopAll(); else if (musicWanted) startMusicNow();
    document.dispatchEvent(new CustomEvent('vx:mute', {detail: muted}));
  }

  // After a refresh a browser may still allow sound (it remembers you used the site); if not, say so right away.
  function tryAutoUnlock() {
    var c = ensureCtx();
    if (c && c.state === 'running') { unlocked = true; hideTapHint(); flush(); if (musicWanted) startMusicNow(); return; }
    if (c && !unlocked) {
      c.resume().then(function () { if (c.state === 'running') { unlocked = true; hideTapHint(); flush(); if (musicWanted) startMusicNow(); } }, function () {});
    }
    // Chrome blocks vibration until the page has been tapped once, even when sound already works
    if (unlocked && navigator.vibrate && navigator.userActivation && !navigator.userActivation.hasBeenActive && !muted) showTapHint();
    if (!unlocked && !muted) {
      if (document.body) showTapHint(); else document.addEventListener('DOMContentLoaded', function () { if (!unlocked) showTapHint(); });
    }
  }

  function init(opts) {
    opts = opts || {};
    compactHint=!!opts.compactHint;if(compactHint)hideTapHint();
    var requestId=++initEpoch;
    var url = opts.theme ? null : (opts.code ? '/api/sound_theme/' + encodeURIComponent(opts.code) : '/api/sound_theme');
    var done = function (t) {
      if(requestId!==initEpoch)return;
      if(theme && (theme.id!==t.id || theme.version!==t.version)){
        themeEpoch++;stopAmbient();stopAll();pending=[];lastPlayed={};
      }
      theme = t; applyVolume(); preload();
      if (opts.hint !== false) tryAutoUnlock();
      document.dispatchEvent(new CustomEvent('vx:theme', {detail: theme}));
      flush();  // theme is known now: release anything queued before it loaded
      if (musicWanted && unlocked) startMusicNow();
    };
    if (opts.theme) { done(opts.theme); return Promise.resolve(opts.theme); }
    return fetch(url, {credentials: 'same-origin'}).then(function (r) { return r.json(); })
      .then(function (t) { done(t); return t; })
      .catch(function () { done({id: 0, skin: 'classic', synth: true, volume: 80, near_m: 120, close_m: 40, ambient_min: 45, ambient_max: 150, events: {}}); });
  }

  window.VXSound = {
    init: init, play: play, stop: stop, stopAll: stopAll, isPlaying: isPlaying, has: has,
    nearby: nearby, startMusic: startMusic, stopMusic: stopMusic, startAmbient: startAmbient, stopAmbient: stopAmbient,
    setAmbientMuted:setAmbientMuted,isAmbientMuted:function(){return ambientMuted;},
    setMuted: setMuted, isMuted: function () { return muted; }, isUnlocked: function () { return unlocked && (!ctx || ctx.state==='running'); },
    unlock: unlock, theme: function () { return theme; }, __test_hook: function (fn) { testHook = fn; },
    skin: function () { return (theme && theme.skin) || 'classic'; }
  };
})();
