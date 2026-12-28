// Client-side view of config.StreamRemoved. The cockpit prefers
// /api/status removed_streams; this fallback is used only until that
// list arrives, and only when state.config is a real config object.
const KFRemoved = (function () {
  function isBMP58x(kernelName) {
    const n = String(kernelName || '').trim().toLowerCase();
    return n === 'bmp580' || n === 'bmp581' || n.startsWith('bmp580-') || n.startsWith('bmp581-');
  }

  function isPodBMP581(name) {
    return String(name || '').trim().toLowerCase() === 'bmp581';
  }

  // Matches config.Device.StreamName.
  function streamName(kernel, device) {
    const alias = device && device.alias ? String(device.alias).trim() : '';
    if (alias) return alias;
    if (isBMP58x(kernel) && !isPodBMP581(kernel)) return 'bmp581@hub';
    return kernel;
  }

  function configuredDevice(cfg, name) {
    const devices = (cfg && cfg.devices) || {};
    if (Object.prototype.hasOwnProperty.call(devices, name)) return devices[name];
    for (const [kernel, device] of Object.entries(devices)) {
      if (streamName(kernel, device) === name) return device;
    }
    return null;
  }

  function isWingStream(name) {
    if (!name || String(name).includes('@')) return false;
    const base = String(name).split('@')[0].toLowerCase();
    return base === 'bmp581' || base === 'mmc5983' || base === 'ms4525' || base === 'bq27441';
  }

  // GET /api/config always includes these objects. A POST ack {"status":"ok"}
  // does not, and must not be treated as a config that disables streams.
  function configLooksLoaded(cfg) {
    return !!(cfg && typeof cfg === 'object'
      && cfg.ahrs && typeof cfg.ahrs === 'object'
      && cfg.compass && typeof cfg.compass === 'object'
      && cfg.ups && typeof cfg.ups === 'object');
  }

  function systemEnabled(cfg) {
    if (!cfg.system || cfg.system.enabled == null) return true;
    return !!cfg.system.enabled;
  }

  // Matches config.Config.StreamRemoved. A malformed cfg hides nothing.
  function fromConfig(name, cfg) {
    name = String(name || '').trim();
    if (!name || !configLooksLoaded(cfg)) return false;
    if (name === 'ups') return !cfg.ups.enabled;
    if (name === 'system') return !systemEnabled(cfg);
    if (name === 'ahrs') return !cfg.ahrs.enabled;
    if (name === 'compass') return !cfg.compass.enabled;
    const row = configuredDevice(cfg, name);
    if (row) return !row.enabled;
    if (isWingStream(name)) {
      const pod = configuredDevice(cfg, 'pod');
      if (pod && !pod.enabled) return true;
    }
    return false;
  }

  function isRemoved(name, removedStreams, ready, cfg) {
    if (!name) return false;
    if (ready) return !!(removedStreams && removedStreams.has(name));
    return fromConfig(name, cfg);
  }

  // /api/status removed_streams: an array, or null from an older encoder
  // when nothing is removed. A present null is an empty list so a stale
  // hide list cannot stick after every stream is re-enabled.
  function listFromStatus(value) {
    if (value === null) return [];
    if (Array.isArray(value)) return value;
    return null;
  }

  return { isRemoved, fromConfig, configLooksLoaded, streamName, listFromStatus };
})();

if (typeof window !== 'undefined') window.KFRemoved = KFRemoved;
