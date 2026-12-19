/* Location + screen lifecycle. Lobby may ask; active play only reads already-granted permissions. */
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
  function createTracker({onFix, onStatus, onWake, lobby = false}) {
    let running = false, watcher = null, wake = null, wakePending = false, startPending = false;
    let last = 0, startAt = 0, lastRecovery = 0, ticker = null, generation = 0;
    let fixPending = null, permissionLost = false, lastFix = null;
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
      watcher = null;
    }
    function accept(pos, gen) {
      if (!running || gen !== generation || !pos?.coords) return;
      const t = Number(pos.timestamp);
      if (!Number.isFinite(t) || Date.now() - t > 25000 || t > Date.now() + 15000) return;
      if (lastFix && t <= lastFix.timestamp) return;
      last = Date.now(); lastFix = pos; permissionLost = false;
      status('active', Math.round(pos.coords.accuracy));
      onFix?.(pos);
    }
    function error(err, gen) {
      if (!running || gen !== generation) return;
      if (err?.code === 1) {
        clearWatch(); permissionLost = true;
        status('permission', 'Sta locatie permanent toe in de browserinstellingen.');
      } else if (Date.now() - last > 15000) status('searching');
    }
    async function canRead() {
      return (await permission('geolocation')) === 'granted';
    }
    async function startWatch(allowPrompt = false) {
      if (!running || !visible() || startPending || !n.geolocation) return;
      startPending = true;
      try {
        if (!(lobby && allowPrompt) && !(await canRead())) {
          if (watcher !== null) clearWatch();
          permissionLost = true;
          status('permission', 'Sta locatie permanent toe in de browserinstellingen.');
          return;
        }
        if (!running || !visible()) return;
        clearWatch(); permissionLost = false;
        const gen = generation;
        watcher = n.geolocation.watchPosition(p => accept(p, gen), e => error(e, gen),
          {enableHighAccuracy: true, timeout: 18000, maximumAge: 0});
        lastRecovery = Date.now();
      } catch (_) { status('searching'); }
      finally { startPending = false; if(running && visible() && !permissionLost && watcher!==null) refresh(); }
    }
    function refresh() {
      if(fixPending)return fixPending;
      if(!running||!visible()||!n.geolocation)return Promise.resolve(null);
      fixPending=(async()=>{
        if(!(await canRead())){clearWatch();permissionLost=true;status('permission');return null;}
        if(!running||!visible())return null;
        const gen=generation;
        return new Promise(resolve=>{
          n.geolocation.getCurrentPosition(p=>{
            accept(p,gen);
            resolve(gen===generation && Date.now()-p.timestamp<=25000 ? p : null);
          },e=>{error(e,gen);resolve(null);},{enableHighAccuracy:true,timeout:8000,maximumAge:0});
        });
      })().finally(()=>{fixPending=null;});
      return fixPending;
    }
    function tick() {
      if (!running || !visible()) return;
      acquireWake();
      const quiet = Date.now() - (last || startAt);
      if (quiet > 35000) status(permissionLost ? 'permission' : 'stale');
      if (watcher === null || quiet > 25000) {
        if (Date.now() - lastRecovery > (permissionLost ? 30000 : 20000)) {lastRecovery=Date.now();startWatch();}
      } else if (quiet > 7000) refresh();
    }
    function resume() {
      if (!running || !visible()) return;
      acquireWake();
      // Browser settings may have changed; recheck silently on return.
      if(watcher===null || Date.now()-last>15000 || permissionLost) startWatch();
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
    return {start, stop, resume, permission, refresh, lastFix: () => lastFix};
  }
  root.VXTracking = {createTracker, permission, allowCompass, compassHeading};
})(window);
