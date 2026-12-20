/* Location lifecycle: one initial watch, explicit recovery when permission really needs user input. */
(function (root) {
  'use strict';
  const n = root.navigator;
  async function permission(name) {
    try { return (await n.permissions.query({name})).state; } catch (_) { return 'unknown'; }
  }
  let heading = null, headingAt = 0, headingAccuracy = null;
  function orientation(e) {
    // Safari reports magnetic north, Android reports absolute orientation. Never use relative alpha.
    let h = Number.isFinite(e.webkitCompassHeading) && e.webkitCompassHeading >= 0
      ? e.webkitCompassHeading : (e.absolute && Number.isFinite(e.alpha) ? 360 - e.alpha : null);
    if (h === null) return;
    if (Number.isFinite(e.webkitCompassAccuracy) && e.webkitCompassAccuracy < 0) return;
    headingAccuracy = Number.isFinite(e.webkitCompassAccuracy) ? e.webkitCompassAccuracy : null;
    heading = (h + (root.screen?.orientation?.angle || root.orientation || 0) + 360) % 360;
    headingAt = Date.now();
  }
  root.addEventListener('deviceorientationabsolute', orientation, true);
  root.addEventListener('deviceorientation', orientation, true);
  async function allowCompass() {
    // ONLY call from the lobby, directly from a click.
    try {
      if (!root.DeviceOrientationEvent) return false;
      if (typeof root.DeviceOrientationEvent.requestPermission === 'function')
        return (await root.DeviceOrientationEvent.requestPermission()) === 'granted';
      return true;
    } catch (_) { return false; }
  }
  function compassHeading() {
    return Date.now() - headingAt <= 4000 && (headingAccuracy === null || headingAccuracy <= 45) ? heading : null;
  }
  // A confirmed fix is stronger evidence than an unavailable Permissions API.
  // Remember only the time, scoped to this game/tab; never store the coordinates.
  function verifiedAt(key) {
    try { return Number(root.sessionStorage.getItem('vx-geo-'+key)) || 0; } catch (_) { return 0; }
  }
  function remember(key, time) {
    if (!key) return;
    try { if (time) root.sessionStorage.setItem('vx-geo-'+key, String(time));
          else root.sessionStorage.removeItem('vx-geo-'+key); } catch (_) {}
  }
  function recentlyVerified(key) {
    const t=key ? verifiedAt(key) : 0;
    return t>0 && Date.now()-t<120000 && t<=Date.now();
  }
  function createTracker({onFix, onStatus, onWake, lobby = false, sessionKey = null}) {
    let running = false, watcher = null, wake = null, wakePending = false, startPending = false;
    let last = 0, startAt = 0, lastRecovery = 0, ticker = null, generation = 0;
    let fixPending = null, permissionLost = false, lastFix = null, verifiedHere = false, waitingForFirstFix = false, coarseMode = false;
    const visible = () => document.visibilityState === 'visible';
    const status = (kind, detail) => onStatus?.(kind, detail);
    async function acquireWake() {
      if (!running || !visible() || wake || wakePending) return;
      if (!n.wakeLock) { onWake?.('unsupported'); return; }
      wakePending = true;
      try {
        const sentinel = await n.wakeLock.request('screen');
        if (!running || !visible()) { await sentinel.release(); return; }
        wake = sentinel; onWake?.('active');
        sentinel.addEventListener('release', () => {
          if (wake === sentinel) { wake = null; onWake?.('released'); }
        });
      } catch (_) { onWake?.('unavailable'); }
      finally { wakePending = false; }
    }
    function clearWatch() {
      generation++;
      if (watcher !== null) n.geolocation.clearWatch(watcher);
      watcher = null; waitingForFirstFix = false;
    }
    function accept(pos, gen) {
      if (!running || gen !== generation || !pos?.coords) return;
      const t = Number(pos.timestamp);
      if (!Number.isFinite(t) || Date.now() - t > 25000 || t > Date.now() + 15000) return;
      waitingForFirstFix = false;
      if (lastFix && t <= lastFix.timestamp) return;
      last = Date.now(); lastFix = pos; permissionLost = false; verifiedHere = true; waitingForFirstFix = false;
      remember(sessionKey, last);
      status('active', Math.round(pos.coords.accuracy));
      onFix?.(pos);
    }
    function error(err, gen) {
      if (!running || gen !== generation) return;
      if (err?.code === 1) {
        clearWatch(); permissionLost = true; verifiedHere = false; remember(sessionKey, 0);
        status('permission', 'Locatie niet toegestaan. Tik op Herstel locatie.');
      } else {
        waitingForFirstFix = false;
        // A Wi-Fi-only tablet or indoor phone may not deliver a high-accuracy
        // fix. Retry with the network location provider instead of stalling.
        coarseMode = true;
        if (Date.now() - last > 15000) status('searching');
      }
    }
    async function canRead() {
      const state = await permission('geolocation');
      return state === 'granted' || (state !== 'denied' && verifiedHere) || (state === 'unknown' && recentlyVerified(sessionKey));
    }
    async function startWatch(allowPrompt = false) {
      if (!running || !visible() || startPending || fixPending || !n.geolocation) return;
      // Do not open a second watch while a permission dialog/first fix is outstanding.
      if (watcher !== null && waitingForFirstFix) return;
      startPending = true;
      try {
        const state = allowPrompt ? 'explicit' : await permission('geolocation');
        if (state === 'denied') {
          clearWatch(); permissionLost = true; verifiedHere=false; remember(sessionKey,0);
          status('permission'); return;
        }
        // A user may explicitly retry even during play. Unknown Safari status is not a denial.
        if (!allowPrompt && !(state==='granted' || verifiedHere || (state==='unknown' && recentlyVerified(sessionKey)))) {
          if (watcher !== null) return; // a working watch is better evidence than an ambiguous query
          permissionLost = true; status('permission'); return;
        }
        if (!running || !visible()) return;
        clearWatch(); permissionLost = false;
        waitingForFirstFix = true; status('searching');
        const gen = generation;
        watcher = n.geolocation.watchPosition(p => accept(p, gen), e => error(e, gen),
          {enableHighAccuracy: !coarseMode, timeout: 20000, maximumAge: 10000});
        lastRecovery = Date.now();
      } catch (_) { waitingForFirstFix=false; status('searching'); }
      finally { startPending = false; }
    }
    function refresh() {
      if(fixPending)return fixPending;
      if(!running||!visible()||!n.geolocation||waitingForFirstFix||startPending||watcher===null)return Promise.resolve(lastFix);
      fixPending=(async()=>{
        if(!(await canRead())) {
          // A Permissions API result of prompt/unknown must not kill a live watch.
          if ((await permission('geolocation'))==='denied') {
            clearWatch(); permissionLost=true; verifiedHere=false; remember(sessionKey,0);status('permission');
          }
          return null;
        }
        if(!running||!visible()||waitingForFirstFix)return null;
        const gen=generation;
        return new Promise(resolve=>{
          n.geolocation.getCurrentPosition(p=>{
            accept(p,gen);
            resolve(gen===generation && Date.now()-p.timestamp<=25000 ? p : null);
          },e=>{error(e,gen);resolve(null);},{enableHighAccuracy:!coarseMode,timeout:10000,maximumAge:0});
        });
      })().finally(()=>{fixPending=null;});
      return fixPending;
    }
    function tick() {
      if (!running || !visible()) return;
      acquireWake();
      const quiet = Date.now() - (last || startAt);
      if (quiet > 35000) status(permissionLost ? 'permission' : 'stale');
      if (waitingForFirstFix) return; // never create duplicate prompts
      if (watcher === null || quiet > 25000) {
        if (Date.now() - lastRecovery > (permissionLost ? 30000 : 20000)) {lastRecovery=Date.now();startWatch();}
      } else if (quiet > 7000) refresh();
    }
    function resume() {
      if (!running || !visible()) return;
      acquireWake();
      // Browser settings may have changed; recheck silently on return.
      if(waitingForFirstFix)return;
      if(watcher===null || permissionLost) startWatch();
      else refresh();
    }
    function stop() {
      running = false; clearWatch(); clearInterval(ticker); ticker = null;
      if (wake) { const old = wake; wake = null; old.release().catch(()=>{}); }
      document.removeEventListener('visibilitychange', resume);
      root.removeEventListener('pageshow', resume);
      root.removeEventListener('online', resume);
      onWake?.('released');
    }
    function start(allowPrompt = false) {
      if (running) { if (allowPrompt) startWatch(true); return; }
      if (!n.geolocation) { status('unsupported'); return; }
      running = true; startAt = Date.now(); acquireWake(); startWatch(allowPrompt);
      ticker = setInterval(tick, 5000);
      document.addEventListener('visibilitychange', resume);
      root.addEventListener('pageshow', resume);
      root.addEventListener('online', resume);
    }
    return {start, stop, resume, permission, refresh, lastFix: () => lastFix, forget: () => {verifiedHere=false; remember(sessionKey,0);}};
  }
  root.VXTracking = {createTracker, permission, allowCompass, compassHeading, recentlyVerified};
})(window);
