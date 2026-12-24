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
  // Persist only the user's prior successful location activation, never coordinates.
  // This is a preference to start automatically, not proof of OS/browser consent.
  // Safari may report "prompt" or "unknown" although actual location reads work.
  const GEO_KEY = 'vx-geo-activated-v3';
  const DENIED_KEY = 'vx-geo-denied-v1';
  function deniedBefore(){try{return root.localStorage.getItem(DENIED_KEY)==='1';}catch(_){return false;}}
  function verifiedAt(key) {
    try { return Number(root.sessionStorage.getItem('vx-geo-'+key)) || 0; } catch (_) { return 0; }
  }
  function remember(key, time) {
    try {
      if (time) {root.localStorage.setItem(GEO_KEY, '1');root.localStorage.removeItem(DENIED_KEY);}
      else {root.localStorage.removeItem(GEO_KEY);root.localStorage.setItem(DENIED_KEY,'1');}
    } catch (_) {}
    if (!key) return;
    try {
      if (time) root.sessionStorage.setItem('vx-geo-'+key, String(time));
      else root.sessionStorage.removeItem('vx-geo-'+key);
    } catch (_) {}
  }
  function previouslyActivated(key) {
    try { if (root.localStorage.getItem(GEO_KEY)==='1') return true; } catch (_) {}
    // Upgrade prior versions' per-tab success marker, without their two-minute expiry.
    return !!(key && verifiedAt(key)>0);
  }
  function recentlyVerified(key) { return previouslyActivated(key); }
  async function shouldStartLobby(key) {
    return (await permission('geolocation'))==='granted' || (!deniedBefore() && previouslyActivated(key));
  }
  function createTracker({onFix, onStatus, onWake, lobby = false, sessionKey = null}) {
    let running = false, watcher = null, wake = null, wakePending = false, startPending = false;
    let last = 0, startAt = 0, lastRecovery = 0, ticker = null, generation = 0;
    let fixPending = null, permissionLost = false, lastFix = null, verifiedHere = false, waitingForFirstFix = false, coarseMode = false;
    let lastPermissionProbe=0;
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
      if (!Number.isFinite(t) || Date.now() - t > 25000 || t > Date.now() + 15000) {
        // Do not get stuck waiting indefinitely on an unusably old first fix.
        if(waitingForFirstFix){clearWatch();lastRecovery=Date.now()-4000;}
        return;
      }
      waitingForFirstFix = false;
      if (lastFix && t <= lastFix.timestamp) {
        if(t===lastFix.timestamp){permissionLost=false;verifiedHere=true;remember(sessionKey,Date.now());status('active',Math.round(pos.coords.accuracy));}
        return;
      }
      last = Date.now(); lastFix = pos; permissionLost = false; verifiedHere = true; waitingForFirstFix = false;
      remember(sessionKey, last);
      status('active', Math.round(pos.coords.accuracy));
      onFix?.(pos);
    }
    function error(err, gen) {
      if (!running || gen !== generation) return;
      if (err?.code === 1) {
        clearWatch(); permissionLost = true; verifiedHere = false; remember(sessionKey, 0);
        lastPermissionProbe=Date.now();status('permission', 'Locatie geweigerd door de browser. Tik op Herstel locatie.');
      } else {
        const first=waitingForFirstFix;
        waitingForFirstFix = false;
        // A Wi-Fi-only tablet may need the network provider. Do not mark a
        // location timeout as a permission failure or retry a high-accuracy watch forever.
        coarseMode = true;
        if(first){clearWatch();lastRecovery=Date.now()-4000;}
        if (!last || Date.now() - last > 15000) status('searching');
      }
    }
    async function startWatch(allowPrompt = false) {
      if (!running || !visible() || startPending || fixPending || !n.geolocation) return;
      if (watcher !== null && (waitingForFirstFix || !allowPrompt)) return;
      if(permissionLost&&!allowPrompt)return; // actual denial: no repeated dialogs
      startPending = true;
      try {
        // Joining the game is an explicit location-based activity; always try
        // the actual browser API on a fresh game document, even on refresh.
        // In the lobby, only auto-start with prior activation or real granted status.
        if(!allowPrompt&&!verifiedHere&&!(await shouldStartLobby(sessionKey))){
          status('consent');return;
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
    async function recoverAfterDenial(){
      if(!running||!visible()||!permissionLost||startPending||Date.now()-lastPermissionProbe<3000)return;
      lastPermissionProbe=Date.now();
      // A settings change reported as granted can recover silently; all other
      // states require the user's deliberate retry after a real PERMISSION_DENIED.
      if(await permission('geolocation')==='granted'&&running&&visible()&&permissionLost){
        permissionLost=false;startWatch(true);
      }
    }
    function refresh() {
      if(fixPending)return fixPending;
      if(!running||!visible()||!n.geolocation||waitingForFirstFix||startPending||watcher===null)return Promise.resolve(lastFix);
      fixPending=(async()=>{
        // A confirmed fix on this document is the evidence. Never let a
        // misleading Permissions API status stop an already working watch.
        if(permissionLost||!verifiedHere)return null;
        // A second geolocation API call can trigger another Safari permission prompt.
        // Reuse the live watch unless the browser explicitly promises silent access.
        if(await permission('geolocation')!=='granted')return lastFix;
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
      if(permissionLost)return; // don't repeatedly prompt after a real browser denial
      if (quiet > 35000) status('stale');
      if (waitingForFirstFix) return; // never create duplicate prompts
      if (watcher === null) {
        if (Date.now() - lastRecovery > 8000) {lastRecovery=Date.now();startWatch();}
      } else if (quiet > 7000) refresh();
    }
    function resume() {
      if (!running || !visible()) return;
      acquireWake();
      // Browser settings may have changed; recheck silently on return.
      if(waitingForFirstFix)return;
      if(permissionLost){recoverAfterDenial();return;}
      if(watcher===null) startWatch();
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
      if (running) { if (allowPrompt && (watcher===null || !lastFix || Date.now()-lastFix.timestamp>25000)) startWatch(true); return; }
      if (!n.geolocation) { status('unsupported'); return; }
      running = true; permissionLost=false; startAt = Date.now(); acquireWake(); startWatch(allowPrompt);
      ticker = setInterval(tick, 5000);
      document.addEventListener('visibilitychange', resume);
      root.addEventListener('pageshow', resume);
      root.addEventListener('online', resume);
    }
    // Change the consumer without releasing the browser watch or wake lock.
    function handoff(next) {
      if (!sessionKey || next.sessionKey !== sessionKey) throw Error('GPS session mismatch');
      ({onFix, onStatus, onWake} = next);
      if (wake) onWake?.('active');
      if (permissionLost) status('permission');
      else if (running && lastFix && Date.now()-lastFix.timestamp <= 25000) {
        status('active', Math.round(lastFix.coords.accuracy));
        onFix?.(lastFix);
      } else status('searching');
      return api;
    }
    const api = {start, stop, resume, permission, refresh, handoff, lastFix: () => lastFix, forget: () => {verifiedHere=false; remember(sessionKey,0);}};
    return api;
  }
  root.VXTracking = {createTracker, permission, allowCompass, compassHeading, recentlyVerified, previouslyActivated, shouldStartLobby};
})(window);
