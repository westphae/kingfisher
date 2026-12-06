// Live-value display registry: labels, formatters, and sort order.
// Loaded before app.js; exposes KFDisplay.
// Hub/DB column names are unchanged — display layer only.

const KFDisplay = (function () {
  const M_TO_FT = 3.28084;
  const MPS_TO_KT = 1.94384;
  const MPS_TO_FPM = 196.8503937;
  const RAD_TO_DEG = 180 / Math.PI;

  const GPS_ACCURACY = new Set(['h_acc', 'v_acc', 'gs_acc', 'vs_acc', 'track_acc']);

  const GPS_SORT = [
    'fix_time_unix_s',
    'lat', 'lon', 'h_acc',
    'alt_msl', 'v_acc',
    'gs', 'gs_acc',
    'track', 'track_acc',
    'vs', 'vs_acc',
    'fix', 'sats',
  ];

  const GEO_SORT = [
    'declination', 'inclination',
    'field_x_nt', 'field_y_nt', 'field_z_nt',
    'field_h_nt', 'field_f_nt',
  ];

  const IMU_ACCEL = ['accel_x', 'accel_y', 'accel_z'];
  const ACCEL_TOTAL = 'accel_total';
  const MAG_TOTAL = 'mag_total';
  const IMU_GYRO = ['anglvel_x', 'anglvel_y', 'anglvel_z'];
  const IMU_MAG = ['magn_x', 'magn_y', 'magn_z'];
  const IMU_SORT = [
    ...IMU_ACCEL,
    ACCEL_TOTAL,
    ...IMU_GYRO,
    ...IMU_MAG,
    'temp_c', 'temp',
  ];
  const G0_MS2 = 9.80665;

  const AHRS_SORT = ['roll', 'pitch', 'yaw', 'g_load', 'turn_rate_deg_s', 'slip_skid'];

  const COMPASS_SORT = [
    'heading_mag_deg', 'heading_true_deg', 'heading_sensor_deg',
    'field_x_nt', 'field_y_nt', 'field_z_nt', 'field_h_nt', 'field_f_nt',
    'declination', 'inclination',
    'filter_mode', 'nis', 'converged', 'align_active',
  ];

  const PRESS_ALT_SORT = [
    'pressure_alt_m', 'pressure_alt_ft',
    'indicated_alt_m', 'indicated_alt_ft',
    'cabin_alt_ft',
    'density_alt_ft', 'vs_ms',
    'pressure_pa', 'pressure_source',
  ];

  const SYSTEM_SORT = [
    'supply_v', 'core_v', 'core_a', 'rtc_batt_v',
    'undervolt_now', 'throttled_now', 'freq_capped_now', 'soft_temp_now',
    'undervolt_since_boot', 'throttled_since_boot', 'freq_capped_since_boot', 'soft_temp_since_boot',
    'throttled_bits',
    'cpu_temp_c', 'nvme_temp_c', 'fan_rpm',
    'cpu_pct', 'cpu_freq_mhz', 'load_1m', 'load_5m', 'load_15m',
    'mem_used_pct', 'mem_avail_mb', 'swap_used_mb', 'swap_used_pct',
    'disk_used_pct', 'disk_free_gb',
    'uptime_s', 'proc_rss_mb', 'goroutines',
  ];

  const POD_DEVICE_SORT = {
    bmp581: ['static_pressure_pa', 'static_temp_c'],
    bmp280: ['pressure_pa', 'temp_c'],
    mmc5983: ['mag_x_ut', 'mag_y_ut', 'mag_z_ut', MAG_TOTAL],
    ms4525: ['airspeed_dp_pa', 'airspeed_temp_c'],
    bq27441: [
      'battery_voltage_v',
      'battery_soc_pct',
      'battery_current_a',
      'battery_power_w',
      'battery_capacity_remain_mah',
      'battery_capacity_full_mah',
      'battery_design_capacity_mah',
      'battery_time_remain_s',
    ],
  };

  const BQ27441_HIDDEN = new Set(['battery_gauge_learned']);

  const UPS_SORT = [
    'voltage_v', 'soc_pct', 'ac_ok', 'on_battery_s', 'time_remaining_s',
    'gauge_ok', 'pld_ok',
  ];

  const NO_SMOOTH_CHANNELS = new Set([
    'fix_time_unix_s',
    'fix',
    'sats',
    'align_active',
    'converged',
    'filter_mode',
    'battery_gauge_learned',
    'pressure_source',
    // system status/latch channels: discrete, must not be smoothed to fractions
    'undervolt_now', 'throttled_now', 'freq_capped_now', 'soft_temp_now',
    'undervolt_since_boot', 'throttled_since_boot', 'freq_capped_since_boot', 'soft_temp_since_boot',
    'throttled_bits', 'goroutines', 'uptime_s',
    // UPS discrete / duration flags
    'gauge_ok', 'pld_ok', 'ac_ok', 'on_battery_s', 'time_remaining_s',
  ]);

  const SMOOTH_GROUP_LABELS = {
    default: 'All channels',
    accel: 'Accel',
    gyro: 'Gyro',
    mag: 'Mag',
    pos: 'Position',
    acc: 'Accuracy',
    fix: 'Fix',
    vel: 'Velocity',
    field: 'Field',
    heading: 'Heading',
  };

  /** Smoothing group templates for devices that have not published values
   *  yet (so listSmoothGroups can find no channels). Keyed by device id. */
  const STATIC_SMOOTH_GROUPS = {
    gps: [
      { id: 'pos', channels: ['lat', 'lon', 'alt_msl'] },
      { id: 'acc', channels: ['h_acc', 'v_acc', 'gs_acc'] },
      { id: 'fix', channels: ['fix_time_unix_s', 'fix', 'sats'] },
      { id: 'vel', channels: ['gs', 'track', 'vs'] },
    ],
    ahrs: [{ id: 'default', channels: ['roll', 'pitch', 'yaw'] }],
    compass: [{ id: 'default', channels: ['heading_mag_deg', 'align_active'] }],
    airspeed: [{ id: 'default', channels: ['ias_kt', 'tas_kt'] }],
    press_alt: [{ id: 'default', channels: ['indicated_alt_ft', 'pressure_alt_ft', 'cabin_alt_ft', 'density_alt_ft'] }],
    geo: [{ id: 'default', channels: ['field_f_nt', 'declination', 'inclination'] }],
    bmp581: [{ id: 'default', channels: ['static_pressure_pa', 'static_temp_c'] }],
    ms4525: [{ id: 'default', channels: ['airspeed_dp_pa', 'airspeed_temp_c'] }],
    bq27441: [{ id: 'default', channels: ['battery_voltage_v', 'battery_soc_pct', 'battery_time_remain_s'] }],
    mmc5983: [{ id: 'default', channels: ['mag_x_ut', 'mag_y_ut', 'mag_z_ut'] }], // mag_total is derived
  };

  /** Overview block title overrides (device id unchanged in routes/WS). */
  const OVERVIEW_DEVICE_NAMES = {
    press_alt: 'altitude',
    geo: 'geomagnetic',
  };

  function chipName(device) {
    const i = String(device).lastIndexOf('@');
    if (i > 0) {
      const loc = device.slice(i + 1).toLowerCase();
      if (loc === 'hub' || loc === 'pod' || loc === 'calc' || loc === 'system') {
        return device.slice(0, i);
      }
    }
    return device;
  }

  function overviewDeviceName(device) {
    const chip = chipName(device);
    return OVERVIEW_DEVICE_NAMES[chip] || OVERVIEW_DEVICE_NAMES[device] || chip;
  }

  // Aviation (0, 360]: north is 360, never 0. Matches Go units.Heading360.
  // Apply at display (and after circular EWMA) — published values are already
  // normalized, but atan2-based smoothers reintroduce (-180, 180].
  function heading360(deg) {
    const n = Number(deg);
    if (!Number.isFinite(n)) return n;
    const m = ((n % 360) + 360) % 360;
    return m === 0 ? 360 : m;
  }

  function isHeadingChannel(channel) {
    return channel === 'track' || channel === 'yaw' || /^heading_/.test(channel);
  }

  const PRESSURE_SOURCE_LABEL = {
    1: 'POD',
    2: 'HUB',
  };

  function fmtNum(v, decimals) {
    const n = Number(v);
    if (!Number.isFinite(n)) return String(v);
    const abs = Math.abs(n);
    const opts = { maximumFractionDigits: decimals, minimumFractionDigits: 0 };
    if (abs >= 1000) {
      return n.toLocaleString(undefined, { ...opts, minimumFractionDigits: decimals });
    }
    return n.toFixed(decimals);
  }

  /** Overview cells: plain fixed decimal, no thousands separators. */
  function fmtOverviewNum(v, decimals) {
    const n = Number(v);
    if (!Number.isFinite(n)) return String(v);
    return n.toFixed(decimals);
  }

  function fmtOverviewTimeRemain(sec) {
    if (!Number.isFinite(sec) || sec < 0) return '—';
    if (sec >= 3600) return fmtOverviewNum(sec / 3600, 1) + ' h';
    if (sec >= 60) return Math.round(sec / 60) + ' m';
    return Math.round(sec) + ' s';
  }

  /** Fixed-width numeric field (character count includes sign). */
  function fmtPadded(v, decimals, width, signed) {
    const n = Number(v);
    if (!Number.isFinite(n)) return String(v);
    let s;
    if (signed) {
      const sign = n >= 0 ? '+' : '-';
      s = sign + Math.abs(n).toFixed(decimals);
    } else {
      s = n.toFixed(decimals);
    }
    if (s.length > width) return s;
    return s.padStart(width, '\u2007'); // figure space — same width as digits
  }

  /** Dual metric/imperial row with fixed ch-width number columns. */
  function fmtDualHTML(mVal, mDec, mW, mUnit, iVal, iDec, iW, iUnit, signed) {
    const m = fmtPadded(mVal, mDec, mW, signed);
    const i = fmtPadded(iVal, iDec, iW, signed);
    return `<span class="du" style="--du-a:${mW}ch;--du-b:${iW}ch">` +
      `<span class="du-n">${m}</span><span class="du-u">${mUnit}</span>` +
      `<span class="du-sep">·</span>` +
      `<span class="du-n">${i}</span><span class="du-u">${iUnit}</span></span>`;
  }

  function fmtDualAccHTML(mVal, mDec, mW, mUnit, iVal, iDec, iW, iUnit) {
    const m = fmtPadded(mVal, mDec, mW, false);
    const i = fmtPadded(iVal, iDec, iW, false);
    return `<span class="du du-acc" style="--du-a:${mW}ch;--du-b:${iW}ch">` +
      `<span class="du-n">±${m}</span><span class="du-u">${mUnit}</span>` +
      `<span class="du-sep">·</span>` +
      `<span class="du-n">±${i}</span><span class="du-u">${iUnit}</span></span>`;
  }

  function fmtLengthAcc(m) {
    const ft = m * M_TO_FT;
    return fmtDualAccHTML(m, 1, 6, 'm', ft, 0, 5, 'ft');
  }

  function fmtPressurePa(v) {
    const abs = Math.abs(v);
    if (abs >= 1000) return fmtNum(v, 0);
    if (abs >= 1) return fmtNum(v, 1);
    return fmtNum(v, 2);
  }

  function fmtTempC(v) {
    return fmtNum(v, 2);
  }

  function fmtMicroT(v) {
    return fmtNum(v, 2);
  }

  /** IIO anglvel_* is rad/s in the hub; show °/s in the UI. */
  function fmtAnglvelDegS(v) {
    return fmtNum(v * RAD_TO_DEG, 2);
  }

  function fmtAccelMS2(v) {
    const abs = Math.abs(v);
    if (abs >= 10) return fmtNum(v, 2);
    if (abs >= 1) return fmtNum(v, 3);
    return fmtNum(v, 4);
  }

  function axisName(a) {
    return { x: 'X', y: 'Y', z: 'Z' }[a] || a.toUpperCase();
  }

  function fmtGpsTimeUTC(unixS) {
    const d = new Date(unixS * 1000);
    if (!Number.isFinite(unixS) || Number.isNaN(d.getTime())) return '—';
    const y = d.getUTCFullYear();
    const mo = String(d.getUTCMonth() + 1).padStart(2, '0');
    const day = String(d.getUTCDate()).padStart(2, '0');
    const h = String(d.getUTCHours()).padStart(2, '0');
    const m = String(d.getUTCMinutes()).padStart(2, '0');
    const s = String(d.getUTCSeconds()).padStart(2, '0');
    return `${y}-${mo}-${day} ${h}:${m}:${s} UTC`;
  }

  const GPS_SPECS = {
    fix_time_unix_s: {
      label: 'GPS time',
      fmt(v) { return fmtGpsTimeUTC(v); },
    },
    lat: {
      label: 'Latitude',
      fmt(v) { return `${v.toFixed(6)}°`; },
    },
    lon: {
      label: 'Longitude',
      fmt(v) { return `${v.toFixed(6)}°`; },
    },
    alt_msl: {
      label: 'Altitude MSL',
      fmt(v) {
        const ft = v * M_TO_FT;
        return { html: fmtDualHTML(v, 1, 7, 'm', ft, 0, 6, 'ft', false) };
      },
    },
    gs: {
      label: 'Ground speed',
      fmt(v) {
        const kt = v * MPS_TO_KT;
        return { html: fmtDualHTML(v, 2, 7, 'm/s', kt, 1, 6, 'kt', false) };
      },
    },
    track: {
      label: 'Track (true)',
      fmt(v) { return `${fmtNum(v, 1)}°`; },
    },
    vs: {
      label: 'Vertical speed',
      fmt(v) {
        const fpm = v * MPS_TO_FPM;
        return { html: fmtDualHTML(v, 2, 7, 'm/s', fpm, 0, 7, 'fpm', true) };
      },
    },
    fix: {
      label: 'Fix mode',
      fmt(v) {
        const m = Math.round(v);
        if (m >= 3) return '3D';
        if (m === 2) return '2D';
        return 'No fix';
      },
    },
    sats: {
      label: 'Satellites in use',
      fmt(v) { return String(Math.round(v)); },
    },
    h_acc: {
      label: 'Horizontal accuracy (est.)',
      accuracy: true,
      fmt(m) { return { html: fmtLengthAcc(m) }; },
    },
    v_acc: {
      label: 'Vertical accuracy (est.)',
      accuracy: true,
      fmt(m) { return { html: fmtLengthAcc(m) }; },
    },
    gs_acc: {
      label: 'Ground speed accuracy (est.)',
      accuracy: true,
      fmt(v) {
        const kt = v * MPS_TO_KT;
        return { html: fmtDualAccHTML(v, 2, 6, 'm/s', kt, 1, 5, 'kt') };
      },
    },
    vs_acc: {
      label: 'Vertical speed accuracy (est.)',
      accuracy: true,
      fmt(v) {
        const fpm = v * MPS_TO_FPM;
        return { html: fmtDualAccHTML(v, 2, 6, 'm/s', fpm, 0, 6, 'fpm') };
      },
    },
    track_acc: {
      label: 'Track accuracy (est.)',
      accuracy: true,
      fmt(v) { return `±${fmtNum(v, 1)}°`; },
    },
  };

  /** Shared channel specs (hub column name → label + formatter). */
  const CHANNEL_SPECS = {
    // Baro (cabin IIO / derived)
    pressure_pa: {
      label: 'Pressure',
      fmt(v) { return `${fmtPressurePa(v)} Pa`; },
    },
    temp_c: {
      label: 'Temperature',
      fmt(v) { return `${fmtTempC(v)} °C`; },
    },
    temp: {
      label: 'Temperature',
      fmt(v) { return `${fmtTempC(v)} °C`; },
    },
    // Wing pod static (BMP581)
    static_pressure_pa: {
      label: 'Static pressure',
      fmt(v) { return `${fmtPressurePa(v)} Pa`; },
    },
    static_temp_c: {
      label: 'Static temperature',
      fmt(v) { return `${fmtTempC(v)} °C`; },
    },
    // Wing pod airspeed (MS4525)
    airspeed_dp_pa: {
      label: 'Differential pressure',
      fmt(v) { return `${fmtPressurePa(v)} Pa`; },
    },
    airspeed_temp_c: {
      label: 'Airspeed sensor temperature',
      fmt(v) { return `${fmtTempC(v)} °C`; },
    },
    // Wing pod mag (MMC5983) — already µT in hub
    mag_x_ut: {
      label: 'Magnetic field X',
      fmt(v) { return `${fmtMicroT(v)} µT`; },
    },
    mag_y_ut: {
      label: 'Magnetic field Y',
      fmt(v) { return `${fmtMicroT(v)} µT`; },
    },
    mag_z_ut: {
      label: 'Magnetic field Z',
      fmt(v) { return `${fmtMicroT(v)} µT`; },
    },
    mag_total: {
      label: 'Magnetic field Total',
      fmt(v) { return `${fmtMicroT(v)} µT`; },
    },
    // Derived pressure altitude
    pressure_alt_m: {
      label: 'Pressure altitude',
      fmt(v) {
        const ft = v * M_TO_FT;
        return `${fmtNum(v, 0)} m · ${fmtNum(ft, 0)} ft`;
      },
    },
    pressure_alt_ft: {
      label: 'Pressure altitude',
      fmt(v) { return `${fmtNum(v, 0)} ft`; },
    },
    cabin_alt_ft: {
      label: 'Cabin altitude',
      fmt(v) { return `${fmtNum(v, 0)} ft`; },
    },
    indicated_alt_m: {
      label: 'Indicated altitude',
      fmt(v) {
        const ft = v * M_TO_FT;
        return `${fmtNum(v, 0)} m · ${fmtNum(ft, 0)} ft`;
      },
    },
    indicated_alt_ft: {
      label: 'Indicated altitude',
      fmt(v) { return `${fmtNum(v, 0)} ft`; },
    },
    density_alt_ft: {
      label: 'Density altitude',
      fmt(v) { return `${fmtNum(v, 0)} ft`; },
    },
    vs_ms: {
      label: 'Vertical speed',
      // Stored in m/s; displayed in ft/min (aviation VSI convention).
      fmt(v) { return `${fmtNum(v * MPS_TO_FPM, 0)} ft/min`; },
    },
    pressure_source: {
      label: 'Pressure source',
      fmt(v) {
        const n = Math.round(v);
        return PRESSURE_SOURCE_LABEL[n] || `Unknown (${n})`;
      },
    },
    // AHRS extras (angles already in DEVICE_SPECS.ahrs)
    slip_skid: {
      label: 'Slip / skid',
      fmt(v) { return `${fmtNum(v, 1)}°`; },
    },
    turn_rate_deg_s: {
      label: 'Turn rate',
      fmt(v) { return `${fmtNum(v, 2)}°/s`; },
    },
    g_load: {
      label: 'G load',
      fmt(v) { return `${fmtNum(v, 2)} G`; },
    },
    ias_kt: {
      label: 'Indicated airspeed',
      fmt(v) { return `${fmtNum(v, 1)} kt`; },
    },
    tas_kt: {
      label: 'True airspeed',
      fmt(v) { return `${fmtNum(v, 1)} kt`; },
    },
  };

  const DEVICE_SPECS = {
    press_alt: {
      pressure_alt_m: CHANNEL_SPECS.pressure_alt_m,
      pressure_alt_ft: CHANNEL_SPECS.pressure_alt_ft,
      indicated_alt_m: CHANNEL_SPECS.indicated_alt_m,
      indicated_alt_ft: CHANNEL_SPECS.indicated_alt_ft,
      density_alt_ft: CHANNEL_SPECS.density_alt_ft,
      cabin_alt_ft: CHANNEL_SPECS.cabin_alt_ft,
      pressure_pa: CHANNEL_SPECS.pressure_pa,
      pressure_source: CHANNEL_SPECS.pressure_source,
    },
    ahrs: {
      roll:  { label: 'Roll',  fmt(v) { return `${fmtNum(v, 1)}°`; }},
      pitch: { label: 'Pitch', fmt(v) { return `${fmtNum(v, 1)}°`; }},
      yaw:   { label: 'Yaw',   fmt(v) { return `${fmtNum(v, 1)}°`; }},
      slip_skid: CHANNEL_SPECS.slip_skid,
      turn_rate_deg_s: CHANNEL_SPECS.turn_rate_deg_s,
      g_load: CHANNEL_SPECS.g_load,
    },
    compass: {
      heading_mag_deg: {
        label: 'Heading (magnetic)',
        fmt(v) { return `${fmtNum(v, 1)}°`; },
      },
      heading_true_deg: {
        label: 'Heading (true)',
        fmt(v) { return `${fmtNum(v, 1)}°`; },
      },
      heading_sensor_deg: {
        label: 'Heading (sensor)',
        fmt(v) { return `${fmtNum(v, 1)}°`; },
      },
      field_x_nt: {
        label: 'Field X (north)',
        fmt(v) { return `${fmtNum(v / 1000, 2)} µT`; },
      },
      field_y_nt: {
        label: 'Field Y (east)',
        fmt(v) { return `${fmtNum(v / 1000, 2)} µT`; },
      },
      field_z_nt: {
        label: 'Field Z (down)',
        fmt(v) { return `${fmtNum(v / 1000, 2)} µT`; },
      },
      field_h_nt: {
        label: 'Horizontal field',
        fmt(v) { return `${fmtNum(v / 1000, 2)} µT`; },
      },
      field_f_nt: {
        label: 'Total field',
        fmt(v) { return `${fmtNum(v / 1000, 2)} µT`; },
      },
      inclination: {
        label: 'Inclination (measured)',
        fmt(v) { return `${fmtNum(v, 2)}°`; },
      },
      filter_mode: {
        label: 'Filter mode',
        fmt(v) { return Number(v) === 1 ? 'Locked' : 'Calibrating'; },
      },
      nis: {
        label: 'NIS',
        fmt(v) { return fmtNum(v, 3); },
      },
      converged: {
        label: 'Converged',
        fmt(v) { return Number(v) >= 1 ? 'yes' : 'no'; },
      },
      align_active: {
        label: 'Aligned',
        fmt(v) { return Number(v) >= 1 ? 'yes' : 'no'; },
      },
    },
    geo: {
      declination: {
        label: 'Magnetic declination',
        fmt(v) { return `${fmtNum(v, 2)}°`; },
      },
      inclination: {
        label: 'Magnetic inclination',
        fmt(v) { return `${fmtNum(v, 2)}°`; },
      },
      field_x_nt: {
        label: 'Field X (north)',
        fmt(v) { return `${fmtNum(v / 1000, 2)} µT`; },
      },
      field_y_nt: {
        label: 'Field Y (east)',
        fmt(v) { return `${fmtNum(v / 1000, 2)} µT`; },
      },
      field_z_nt: {
        label: 'Field Z (down)',
        fmt(v) { return `${fmtNum(v / 1000, 2)} µT`; },
      },
      field_h_nt: {
        label: 'Horizontal field',
        fmt(v) { return `${fmtNum(v / 1000, 2)} µT`; },
      },
      field_f_nt: {
        label: 'Total field',
        fmt(v) { return `${fmtNum(v / 1000, 2)} µT`; },
      },
    },
    // Cabin / pod baro tabs (channel names match CHANNEL_SPECS)
    bmp280: {
      pressure_pa: CHANNEL_SPECS.pressure_pa,
      temp_c: CHANNEL_SPECS.temp_c,
    },
    bmp581: {
      static_pressure_pa: CHANNEL_SPECS.static_pressure_pa,
      static_temp_c: CHANNEL_SPECS.static_temp_c,
    },
    mmc5983: {
      mag_x_ut: CHANNEL_SPECS.mag_x_ut,
      mag_y_ut: CHANNEL_SPECS.mag_y_ut,
      mag_z_ut: CHANNEL_SPECS.mag_z_ut,
    },
    ms4525: {
      airspeed_dp_pa: CHANNEL_SPECS.airspeed_dp_pa,
      airspeed_temp_c: CHANNEL_SPECS.airspeed_temp_c,
    },
    bq27441: {
      battery_voltage_v: {
        label: 'Voltage',
        fmt(v) { return `${fmtNum(v, 2)} V`; },
      },
      battery_soc_pct: {
        label: 'State of charge',
        fmt(v) { return `${fmtNum(v, 0)}%`; },
      },
      battery_current_a: {
        label: 'Current',
        fmt(v) {
          const ma = Number(v) * 1000;
          if (!Number.isFinite(ma)) return String(v);
          const sign = ma >= 0 ? '+' : '−';
          return `${sign}${fmtNum(Math.abs(ma), 0)} mA`;
        },
      },
      battery_power_w: {
        label: 'Power',
        fmt(v) { return `${fmtNum(v, 2)} W`; },
      },
      battery_capacity_remain_mah: {
        label: 'Remaining capacity',
        fmt(v) { return `${fmtNum(v, 0)} mAh`; },
      },
      battery_capacity_full_mah: {
        label: 'Full capacity',
        fmt(v) { return `${fmtNum(v, 0)} mAh`; },
      },
      battery_design_capacity_mah: {
        label: 'Design capacity',
        fmt(v) { return `${fmtNum(v, 0)} mAh`; },
      },
      battery_time_remain_s: {
        label: 'Time remaining',
        fmt(v) {
          const sec = Number(v);
          if (!Number.isFinite(sec) || sec < 0) return '—';
          if (sec >= 3600) return `${fmtNum(sec / 3600, 1)} h`;
          if (sec >= 60) return `${fmtNum(sec / 60, 0)} min`;
          return `${fmtNum(sec, 0)} s`;
        },
      },
    },
    airspeed: {
      ias_kt: CHANNEL_SPECS.ias_kt,
      tas_kt: CHANNEL_SPECS.tas_kt,
      airspeed_dp_pa: CHANNEL_SPECS.airspeed_dp_pa,
      airspeed_dp_cal_pa: CHANNEL_SPECS.airspeed_dp_pa,
      airspeed_temp_c: CHANNEL_SPECS.airspeed_temp_c,
      static_pressure_pa: CHANNEL_SPECS.static_pressure_pa,
      static_temp_c: CHANNEL_SPECS.static_temp_c,
    },
    // IMU device tabs use pattern rules; explicit entries for temp only
    icm20948: { temp_c: CHANNEL_SPECS.temp_c, temp: CHANNEL_SPECS.temp },
    icm45686: { temp_c: CHANNEL_SPECS.temp_c, temp: CHANNEL_SPECS.temp },
    ups: {
      voltage_v: { label: 'Voltage', fmt(v) { return `${fmtNum(v, 3)} V`; } },
      soc_pct: { label: 'State of charge', fmt(v) { return `${fmtNum(v, 1)}%`; } },
      ac_ok: { label: 'AC', fmt(v) { return Number(v) >= 1 ? 'external' : 'battery'; } },
      gauge_ok: { label: 'Gauge', fmt: fmtOkFlag },
      pld_ok: { label: 'PLD', fmt: fmtOkFlag },
      on_battery_s: { label: 'On battery', fmt(v) { return fmtUptime(v); } },
      time_remaining_s: {
        label: 'Time remaining',
        fmt(v) {
          const sec = Number(v);
          if (!Number.isFinite(sec) || sec < 0) return '—';
          if (sec >= 3600) return `${fmtNum(sec / 3600, 1)} h`;
          if (sec >= 60) return `${fmtNum(sec / 60, 0)} min`;
          return `${fmtNum(sec, 0)} s`;
        },
      },
    },
    system: {
      supply_v: { label: 'Supply (5V rail)', fmt(v) { return `${fmtNum(v, 2)} V`; } },
      core_v: { label: 'Core voltage', fmt(v) { return `${fmtNum(v, 3)} V`; } },
      core_a: { label: 'Core current', fmt(v) { return `${fmtNum(v, 3)} A`; } },
      rtc_batt_v: { label: 'RTC battery', fmt(v) { return `${fmtNum(v, 2)} V`; } },
      undervolt_now: { label: 'Undervoltage (now)', fmt: fmtFlagNow },
      throttled_now: { label: 'Throttled (now)', fmt: fmtFlagNow },
      freq_capped_now: { label: 'Freq capped (now)', fmt: fmtFlagNow },
      soft_temp_now: { label: 'Soft temp limit (now)', fmt: fmtFlagNow },
      undervolt_since_boot: { label: 'Undervoltage (since boot)', fmt: fmtFlagSticky },
      throttled_since_boot: { label: 'Throttled (since boot)', fmt: fmtFlagSticky },
      freq_capped_since_boot: { label: 'Freq capped (since boot)', fmt: fmtFlagSticky },
      soft_temp_since_boot: { label: 'Soft temp limit (since boot)', fmt: fmtFlagSticky },
      throttled_bits: { label: 'Throttle bits', fmt(v) { return '0x' + Math.round(Number(v)).toString(16); } },
      cpu_temp_c: { label: 'CPU temperature', fmt(v) { return `${fmtNum(v, 1)} °C`; } },
      nvme_temp_c: { label: 'NVMe temperature', fmt(v) { return `${fmtNum(v, 1)} °C`; } },
      fan_rpm: { label: 'Fan speed', fmt(v) { return `${fmtNum(v, 0)} rpm`; } },
      cpu_pct: { label: 'CPU utilisation', fmt(v) { return `${fmtNum(v, 0)}%`; } },
      cpu_freq_mhz: { label: 'CPU frequency', fmt(v) { return `${fmtNum(v / 1000, 2)} GHz`; } },
      load_1m: { label: 'Load (1 min)', fmt(v) { return fmtNum(v, 2); } },
      load_5m: { label: 'Load (5 min)', fmt(v) { return fmtNum(v, 2); } },
      load_15m: { label: 'Load (15 min)', fmt(v) { return fmtNum(v, 2); } },
      mem_used_pct: { label: 'Memory used', fmt(v) { return `${fmtNum(v, 0)}%`; } },
      mem_avail_mb: { label: 'Memory available', fmt: fmtMB },
      swap_used_mb: { label: 'Swap used', fmt: fmtMB },
      swap_used_pct: { label: 'Swap used', fmt(v) { return `${fmtNum(v, 0)}%`; } },
      disk_used_pct: { label: 'Disk used', fmt(v) { return `${fmtNum(v, 1)}%`; } },
      disk_free_gb: { label: 'Disk free', fmt(v) { return `${fmtNum(v, 1)} GB`; } },
      uptime_s: { label: 'Uptime', fmt(v) { return fmtUptime(v); } },
      proc_rss_mb: { label: 'App memory (RSS)', fmt: fmtMB },
      goroutines: { label: 'Goroutines', fmt(v) { return `${Math.round(Number(v))}`; } },
    },
  };

  function fmtFlagNow(v) { return Number(v) >= 1 ? '⚠ active' : 'OK'; }
  function fmtFlagSticky(v) { return Number(v) >= 1 ? '⚠ occurred' : 'clear'; }
  function fmtOkFlag(v) { return Number(v) >= 1 ? 'OK' : '—'; }
  function fmtMB(v) {
    const n = Number(v);
    if (!Number.isFinite(n)) return String(v);
    return n >= 1024 ? `${fmtNum(n / 1024, 2)} GB` : `${fmtNum(n, 0)} MB`;
  }
  function fmtUptime(sec) {
    sec = Number(sec);
    if (!Number.isFinite(sec)) return String(sec);
    const d = Math.floor(sec / 86400);
    const h = Math.floor((sec % 86400) / 3600);
    const m = Math.floor((sec % 3600) / 60);
    if (d > 0) return `${d}d ${h}h`;
    if (h > 0) return `${h}h ${m}m`;
    return `${m}m`;
  }

  function accelMagnitude(values) {
    const ax = Number(values?.accel_x);
    const ay = Number(values?.accel_y);
    const az = Number(values?.accel_z);
    if (![ax, ay, az].every(Number.isFinite)) return null;
    return Math.hypot(ax, ay, az);
  }

  function magMagnitudeUT(values) {
    const mx = Number(values?.mag_x_ut ?? values?.magn_x);
    const my = Number(values?.mag_y_ut ?? values?.magn_y);
    const mz = Number(values?.mag_z_ut ?? values?.magn_z);
    if (![mx, my, mz].every(Number.isFinite)) return null;
    return Math.hypot(mx, my, mz);
  }

  /** Adds display-only derived channels (e.g. ‖a‖, ‖B‖). Does not mutate hub samples. */
  function withDerived(device, values) {
    const out = { ...(values || {}) };
    const hasAccel =
      device === 'icm45686-accel' ||
      device.endsWith('-accel') ||
      (out.accel_x != null && out.accel_y != null && out.accel_z != null);
    if (hasAccel) {
      const m = accelMagnitude(out);
      if (m != null) out[ACCEL_TOTAL] = m;
    }
    const hasMag =
      device === 'mmc5983' ||
      (out.mag_x_ut != null && out.mag_y_ut != null && out.mag_z_ut != null) ||
      (out.magn_x != null && out.magn_y != null && out.magn_z != null);
    if (hasMag) {
      const m = magMagnitudeUT(out);
      if (m != null) out[MAG_TOTAL] = m;
    }
    return out;
  }

  function imuPatternSpec(channel) {
    if (channel === ACCEL_TOTAL) {
      return {
        label: 'Acceleration Total',
        fmt(v) {
          const n = Number(v);
          const g = n / G0_MS2;
          return `${fmtAccelMS2(n)} m/s² (${g.toFixed(4)} g₀)`;
        },
      };
    }
    let m = channel.match(/^accel_([xyz])$/);
    if (m) {
      return {
        label: `Acceleration ${axisName(m[1])}`,
        fmt(v) { return `${fmtAccelMS2(v)} m/s²`; },
      };
    }
    m = channel.match(/^anglvel_([xyz])$/);
    if (m) {
      return {
        label: `Angular rate ${axisName(m[1])}`,
        fmt(v) { return `${fmtAnglvelDegS(v)} °/s`; },
      };
    }
    m = channel.match(/^magn_([xyz])$/);
    if (m) {
      return {
        label: `Magnetic field ${axisName(m[1])}`,
        fmt(v) { return `${fmtMicroT(v)} µT`; },
      };
    }
    return null;
  }

  function legacySuffixSpec(channel) {
    if (channel.endsWith('_dp_pa')) {
      const base = channel.replace(/_dp_pa$/, '').replace(/_/g, ' ');
      return {
        label: `${base} ΔP`,
        fmt(v) { return `${fmtPressurePa(v)} Pa`; },
      };
    }
    if (channel.endsWith('_pa') && !channel.endsWith('_dp_pa')) {
      const base = channel.replace(/_pa$/, '').replace(/_/g, ' ');
      return {
        label: base,
        fmt(v) { return `${fmtPressurePa(v)} Pa`; },
      };
    }
    if (channel.endsWith('_c')) {
      const base = channel.replace(/_c$/, '').replace(/_/g, ' ');
      return {
        label: base,
        fmt(v) { return `${fmtTempC(v)} °C`; },
      };
    }
    if (channel.endsWith('_ut')) {
      const base = channel.replace(/_ut$/, '').replace(/_/g, ' ');
      return {
        label: base,
        fmt(v) { return `${fmtMicroT(v)} µT`; },
      };
    }
    if (channel.endsWith('_deg_s')) {
      const base = channel.replace(/_deg_s$/, '').replace(/_/g, ' ');
      return {
        label: base,
        fmt(v) { return `${fmtNum(v, 2)} °/s`; },
      };
    }
    return null;
  }

  function channelSpec(device, channel) {
    if (device === 'gps' && GPS_SPECS[channel]) return GPS_SPECS[channel];
    const dev = DEVICE_SPECS[chipName(device)];
    if (dev && dev[channel]) return dev[channel];
    if (CHANNEL_SPECS[channel]) return CHANNEL_SPECS[channel];
    const imu = imuPatternSpec(channel);
    if (imu) return imu;
    const legacy = legacySuffixSpec(channel);
    if (legacy) return legacy;
    return null;
  }

  /** Omit redundant ft-only row when dual m·ft is present (display only). */
  function filterDisplayKeys(device, keys) {
    if (device === 'press_alt' && keys.includes('pressure_alt_m') && keys.includes('pressure_alt_ft')) {
      keys = keys.filter((k) => k !== 'pressure_alt_ft');
    }
    if (device === 'press_alt' && keys.includes('indicated_alt_m') && keys.includes('indicated_alt_ft')) {
      keys = keys.filter((k) => k !== 'indicated_alt_ft');
    }
    if (device === 'press_alt') {
      keys = keys.filter((k) => k !== 'kollsman_inhg');
    }
    if (device === 'bq27441') {
      keys = keys.filter((k) => !BQ27441_HIDDEN.has(k));
    }
    return keys;
  }

  function fmtDefault(v) {
    if (typeof v !== 'number' || !Number.isFinite(v)) return v;
    if (Number.isInteger(v) || (Math.abs(v - Math.round(v)) < 1e-9 && Math.abs(v) < 1e7)) {
      return String(Math.round(v));
    }
    const abs = Math.abs(v);
    if (abs >= 1000) return v.toFixed(1);
    if (abs >= 1) return v.toFixed(3);
    if (abs >= 0.01) return v.toFixed(4);
    return v.toExponential(2);
  }

  function channelLabel(device, channel) {
    const spec = channelSpec(device, channel);
    if (spec && spec.label) return spec.label;
    return channel;
  }

  function bq27441UnlearnedField(channel, values) {
    if (!values || values.battery_gauge_learned !== 0) return false;
    return channel === 'battery_soc_pct'
      || channel === 'battery_capacity_remain_mah'
      || channel === 'battery_time_remain_s';
  }

  function formatValue(device, channel, value, allValues) {
    if (device === 'bq27441' && bq27441UnlearnedField(channel, allValues)) {
      return { text: '—' };
    }
    if (typeof value !== 'number' || !Number.isFinite(value)) return { text: value };
    if (isHeadingChannel(channel)) value = heading360(value);
    const spec = channelSpec(device, channel);
    if (spec && spec.fmt) {
      const out = spec.fmt(value);
      if (out && typeof out === 'object' && (out.html || out.text)) return out;
      return { text: String(out) };
    }
    if (channel.match(/^anglvel_[xyz]$/)) return { text: `${fmtAnglvelDegS(value)} °/s` };
    if (channel.endsWith('_pa') || channel.endsWith('_dp_pa')) return { text: `${fmtPressurePa(value)} Pa` };
    if (channel.endsWith('_c') || channel === 'temp') return { text: `${fmtTempC(value)} °C` };
    if (channel.endsWith('_ut') || channel.startsWith('magn_')) return { text: `${fmtMicroT(value)} µT` };
    if (channel.endsWith('_deg_s')) return { text: `${fmtNum(value, 2)} °/s` };
    return { text: String(fmtDefault(value)) };
  }

  function sortWithOrder(keys, orderList) {
    const order = new Map(orderList.map((k, i) => [k, i]));
    return [...keys].sort((a, b) => {
      const ia = order.has(a) ? order.get(a) : 999;
      const ib = order.has(b) ? order.get(b) : 999;
      if (ia !== ib) return ia - ib;
      return a.localeCompare(b);
    });
  }

  function isIMUDevice(device) {
    const d = device.toLowerCase();
    return d.includes('icm') || d.includes('mpu') || d.includes('bmi');
  }

  function hasIMUChannels(keys) {
    return keys.some((k) => /^(accel_|anglvel_|magn_)/.test(k));
  }

  function sortKeys(device, keys) {
    keys = filterDisplayKeys(device, keys);
    const chip = chipName(device);
    if (chip === 'gps') return sortWithOrder(keys, GPS_SORT);
    if (chip === 'geo') return sortWithOrder(keys, GEO_SORT);
    if (chip === 'ahrs') return sortWithOrder(keys, AHRS_SORT);
    if (chip === 'compass') return sortWithOrder(keys, COMPASS_SORT);
    if (chip === 'press_alt') return sortWithOrder(keys, PRESS_ALT_SORT);
    if (chip === 'system') return sortWithOrder(keys, SYSTEM_SORT);
    if (chip === 'ups') return sortWithOrder(keys, UPS_SORT);
    const podOrder = POD_DEVICE_SORT[chip];
    if (podOrder) return sortWithOrder(keys, podOrder);
    if (isIMUDevice(device) || hasIMUChannels(keys)) {
      return sortWithOrder(keys, IMU_SORT);
    }
    return [...keys].sort();
  }

  function rowClass(device, channel) {
    if (device === 'gps' && GPS_ACCURACY.has(channel)) return ' kv-accuracy';
    return '';
  }

  function gpsFootnote(device) {
    if (device !== 'gps') return '';
    return '<div class="gpsFootnote dim">Error estimates from gpsd; ~95% confidence, receiver-dependent.</div>';
  }

  function bq27441Footnote(values) {
    if (!values || values.battery_gauge_learned !== 0) return '';
    return '<div class="gaugeFootnote dim">Fuel gauge not learned — SOC and remaining capacity are hidden until chip FullChargeCapacity is 70–120% of this pack. Full is the BQ27441 FullChargeCapacity register (factory leftover is ~1340 mAh), not a Pi substitute.</div>';
  }

  function cell(_keys, _values, key, header) {
    return { key, header };
  }

  function row(rowLabel, cells) {
    const c = cells.filter(Boolean);
    if (c.length === 0) return null;
    return { rowLabel, cells: c };
  }

  function overviewLayout(device, values) {
    values = values || {};
    const keys = Object.keys(values);
    const chip = chipName(device);
    const subRows = [];

    if (chip === 'gps') {
      subRows.push(
        row('pos', [
          cell(keys, values, 'lat', 'Lat'),
          cell(keys, values, 'lon', 'Lon'),
          cell(keys, values, 'alt_msl', 'Alt'),
        ]),
        row('acc', [
          cell(keys, values, 'h_acc', 'H'),
          cell(keys, values, 'v_acc', 'V'),
          cell(keys, values, 'gs_acc', 'GS'),
        ]),
        row('fix', [
          cell(keys, values, 'fix_time_unix_s', 'Time'),
          cell(keys, values, 'fix', 'Fix'),
          cell(keys, values, 'sats', 'Sats'),
        ]),
        row('vel', [
          cell(keys, values, 'gs', 'GS'),
          cell(keys, values, 'track', 'Trk'),
          cell(keys, values, 'vs', 'VS'),
        ]),
      );
    } else if (chip === 'ahrs') {
      subRows.push(row('', [
        cell(keys, values, 'roll', 'Roll'),
        cell(keys, values, 'pitch', 'Pitch'),
        cell(keys, values, 'yaw', 'Yaw'),
      ]));
    } else if (chip === 'compass') {
      subRows.push(row('', [
        cell(keys, values, 'heading_mag_deg', 'Hdg'),
        cell(keys, values, 'align_active', 'Align'),
      ]));
    } else if (chip === 'airspeed') {
      subRows.push(row('', [
        cell(keys, values, 'ias_kt', 'IAS'),
        cell(keys, values, 'tas_kt', 'TAS'),
      ]));
    } else if (chip === 'press_alt') {
      const altCells = [
        cell(keys, values, 'indicated_alt_ft', 'IALT'),
        cell(keys, values, 'pressure_alt_ft', 'PALT'),
      ];
      if (keys.includes('cabin_alt_ft')) {
        altCells.push(cell(keys, values, 'cabin_alt_ft', 'CALT'));
      }
      altCells.push(cell(keys, values, 'density_alt_ft', 'DALT'));
      subRows.push(row('', altCells));
    } else if (chip === 'geo') {
      subRows.push(row('', [
        cell(keys, values, 'field_f_nt', 'F'),
        cell(keys, values, 'declination', 'Dec'),
        cell(keys, values, 'inclination', 'Incl'),
      ]));
    } else if (chip === 'mmc5983') {
      subRows.push(row('', [
        cell(keys, values, 'mag_x_ut', 'X'),
        cell(keys, values, 'mag_y_ut', 'Y'),
        cell(keys, values, 'mag_z_ut', 'Z'),
        cell(keys, values, MAG_TOTAL, '|B|'),
      ]));
    } else if (chip === 'bmp581') {
      subRows.push(row('', [
        cell(keys, values, 'static_pressure_pa', 'P'),
        cell(keys, values, 'static_temp_c', 'T'),
      ]));
    } else if (chip === 'ms4525') {
      subRows.push(row('', [
        cell(keys, values, 'airspeed_dp_pa', 'ΔP'),
        cell(keys, values, 'airspeed_temp_c', 'T'),
      ]));
    } else if (chip === 'bq27441') {
      subRows.push(row('', [
        cell(keys, values, 'battery_voltage_v', 'V'),
        cell(keys, values, 'battery_soc_pct', 'SOC'),
        cell(keys, values, 'battery_time_remain_s', 'Rem'),
      ]));
    } else if (chip === 'ups') {
      subRows.push(row('', [
        cell(keys, values, 'voltage_v', 'V'),
        cell(keys, values, 'soc_pct', 'SOC'),
        cell(keys, values, 'ac_ok', 'AC'),
      ]));
      subRows.push(row('', [
        cell(keys, values, 'gauge_ok', 'Gauge'),
        cell(keys, values, 'pld_ok', 'PLD'),
        cell(keys, values, 'time_remaining_s', 'Rem'),
      ]));
    } else if (chip === 'system') {
      subRows.push(row('power', [
        cell(keys, values, 'supply_v', 'Supply'),
        cell(keys, values, 'cpu_temp_c', 'CPU°'),
        cell(keys, values, 'undervolt_now', 'Power'),
      ]));
      subRows.push(row('load', [
        cell(keys, values, 'cpu_pct', 'CPU'),
        cell(keys, values, 'mem_used_pct', 'Mem'),
        cell(keys, values, 'disk_used_pct', 'Disk'),
      ]));
      subRows.push(row('therm', [
        cell(keys, values, 'fan_rpm', 'Fan'),
        cell(keys, values, 'nvme_temp_c', 'NVMe°'),
        cell(keys, values, 'uptime_s', 'Up'),
      ]));
    } else if (chip.endsWith('-accel')) {
      subRows.push(row('accel', [
        cell(keys, values, 'accel_x', 'Ax'),
        cell(keys, values, 'accel_y', 'Ay'),
        cell(keys, values, 'accel_z', 'Az'),
        cell(keys, values, ACCEL_TOTAL, '|a|'),
      ]));
    } else if (chip.endsWith('-gyro')) {
      subRows.push(row('gyro', [
        cell(keys, values, 'anglvel_x', 'Gx'),
        cell(keys, values, 'anglvel_y', 'Gy'),
        cell(keys, values, 'anglvel_z', 'Gz'),
      ]));
    } else if (isIMUDevice(device) || hasIMUChannels(keys)) {
      subRows.push(row('accel', [
        cell(keys, values, 'accel_x', 'Ax'),
        cell(keys, values, 'accel_y', 'Ay'),
        cell(keys, values, 'accel_z', 'Az'),
        cell(keys, values, ACCEL_TOTAL, '|a|'),
      ]));
      subRows.push(row('gyro', [
        cell(keys, values, 'anglvel_x', 'Gx'),
        cell(keys, values, 'anglvel_y', 'Gy'),
        cell(keys, values, 'anglvel_z', 'Gz'),
      ]));
      if (keys.some((k) => /^magn_/.test(k))) {
        subRows.push(row('mag', [
          cell(keys, values, 'magn_x', 'Mx'),
          cell(keys, values, 'magn_y', 'My'),
          cell(keys, values, 'magn_z', 'Mz'),
        ]));
      }
    } else {
      const ordered = sortKeys(device, keys).slice(0, 3);
      if (ordered.length) {
        subRows.push(row('', ordered.map((k) => ({ key: k, header: k.replace(/_/g, ' ') }))));
      }
    }

    return { subRows: subRows.filter(Boolean) };
  }

  function noSmoothChannel(channel) {
    return NO_SMOOTH_CHANNELS.has(channel);
  }

  function smoothGroupLabel(device, groupId, channels) {
    if (SMOOTH_GROUP_LABELS[groupId]) {
      const base = SMOOTH_GROUP_LABELS[groupId];
      if (groupId === 'accel' || groupId === 'gyro' || groupId === 'mag') {
        const axes = (channels || []).map((ch) => {
          const m = ch.match(/(?:accel_|anglvel_|magn_|mag_)(.)/);
          if (m) return m[1].toUpperCase();
          const parts = ch.split('_');
          return parts[parts.length - 1].slice(0, 1).toUpperCase();
        });
        if (axes.length) return `${base} (${axes.join(' ')})`;
      }
      return base;
    }
    if (groupId === 'default' && device === 'ahrs') return 'Attitude (roll pitch yaw)';
    if (groupId === 'default' && device === 'compass') return 'Heading';
    if (groupId === 'default' && device === 'airspeed') return 'IAS / TAS';
    if (groupId === 'default' && device === 'press_alt') return 'Altitude';
    if (groupId === 'default' && device === 'geo') return 'Geomagnetic';
    if (channels && channels.length === 1) {
      return channelLabel(device, channels[0]);
    }
    return groupId.replace(/_/g, ' ');
  }

  function staticSmoothGroups(device) {
    if (device.endsWith('-accel')) {
      return [{ id: 'accel', label: smoothGroupLabel(device, 'accel', IMU_ACCEL), channels: [...IMU_ACCEL] }];
    }
    if (device.endsWith('-gyro')) {
      return [{ id: 'gyro', label: smoothGroupLabel(device, 'gyro', IMU_GYRO), channels: [...IMU_GYRO] }];
    }
    const tpl = STATIC_SMOOTH_GROUPS[chipName(device)];
    if (!tpl) return [];
    return tpl.map((g) => ({
      id: g.id,
      label: smoothGroupLabel(device, g.id, g.channels),
      channels: g.channels.filter((ch) => !noSmoothChannel(ch)),
    })).filter((g) => g.channels.length > 0);
  }

  function listSmoothGroups(device, values) {
    values = values || {};
    const keys = Object.keys(values);
    const layout = overviewLayout(device, values);
    const groups = [];
    const assigned = new Set();

    for (const sr of layout.subRows) {
      const groupId = sr.rowLabel || 'default';
      const channels = sr.cells
        .map((c) => c.key)
        .filter((ch) => !noSmoothChannel(ch));
      if (channels.length === 0) continue;
      groups.push({
        id: groupId,
        label: smoothGroupLabel(device, groupId, channels),
        channels,
      });
      for (const ch of channels) assigned.add(ch);
    }

    const prefixGroups = [
      ['field_', 'field'],
      ['heading_', 'heading'],
    ];
    const extra = {};
    for (const k of keys) {
      if (assigned.has(k) || noSmoothChannel(k)) continue;
      if (typeof values[k] !== 'number' || !Number.isFinite(values[k])) continue;
      let gid = k;
      for (const [prefix, g] of prefixGroups) {
        if (k.startsWith(prefix)) {
          gid = g;
          break;
        }
      }
      if (device === 'press_alt' && k === 'vs_ms') gid = 'default';
      const existing = groups.find((g) => g.id === gid);
      if (existing) {
        if (!existing.channels.includes(k)) existing.channels.push(k);
      } else {
        if (!extra[gid]) extra[gid] = [];
        extra[gid].push(k);
      }
      assigned.add(k);
    }
    for (const [gid, chs] of Object.entries(extra)) {
      const sorted = sortKeys(device, chs);
      groups.push({
        id: gid,
        label: smoothGroupLabel(device, gid, sorted),
        channels: sorted,
      });
    }
    if (groups.length === 0) {
      return staticSmoothGroups(device);
    }
    return groups;
  }

  function formatSystemOverviewCell(channel, value) {
    const n = Number(value);
    switch (channel) {
      case 'supply_v': case 'core_v': case 'rtc_batt_v': return fmtOverviewNum(n, 2) + ' V';
      case 'core_a': return fmtOverviewNum(n, 2) + ' A';
      case 'cpu_temp_c': case 'nvme_temp_c': return fmtOverviewNum(n, 0) + '°C';
      case 'fan_rpm': return fmtOverviewNum(n, 0);
      case 'cpu_freq_mhz': return fmtOverviewNum(n / 1000, 1) + ' GHz';
      case 'cpu_pct': case 'mem_used_pct': case 'disk_used_pct': case 'swap_used_pct':
        return fmtOverviewNum(n, 0) + '%';
      case 'disk_free_gb': return fmtOverviewNum(n, 0) + ' GB';
      case 'mem_avail_mb': case 'swap_used_mb': case 'proc_rss_mb': return fmtOverviewNum(n, 0) + ' MB';
      case 'uptime_s': return fmtUptime(n);
      case 'goroutines': return String(Math.round(n));
      case 'throttled_bits': return '0x' + Math.round(n).toString(16);
      case 'undervolt_now': case 'throttled_now': case 'freq_capped_now': case 'soft_temp_now':
      case 'undervolt_since_boot': case 'throttled_since_boot':
      case 'freq_capped_since_boot': case 'soft_temp_since_boot':
        return n >= 1 ? '⚠' : '✓';
    }
    return null;
  }

  /** True when the X1200 is not answering: no gauge and no AC-detect. */
  function upsAbsent(values) {
    const v = values || {};
    return !(Number(v.gauge_ok) >= 1) && !(Number(v.pld_ok) >= 1);
  }

  // True when a hub sample is older than the publish window on the Pi clock
  // (server_ts_ns and ts_ns from the same snapshot). A missing timestamp is
  // not stale — the link-age check covers "never arrived".
  function publishingStale(serverTsNs, sampleTsNs, windowMs) {
    if (!serverTsNs || !sampleTsNs || !(windowMs > 0)) return false;
    return (serverTsNs - sampleTsNs) / 1e6 > windowMs;
  }

  function overviewBlockClass(device, values) {
    if (device === 'ups' && upsAbsent(values)) return 'kf-absent';
    return '';
  }

  // Gauge / PLD labels are bold only when the flag is actually OK, so a
  // missing X1200 does not show a bright "GAUGE OK" / "PLD OK".
  function overviewCellClass(device, channel, value) {
    if (device === 'ups' && (channel === 'gauge_ok' || channel === 'pld_ok')) {
      return Number(value) >= 1 ? 'ovCellOk' : 'ovCellOff';
    }
    return '';
  }

  function formatUpsOverviewCell(channel, value, allValues) {
    const n = Number(value);
    switch (channel) {
      case 'voltage_v':
        return Number.isFinite(n) ? fmtOverviewNum(n, 3) + ' V' : '—';
      case 'soc_pct':
        return Number.isFinite(n) ? fmtOverviewNum(n, 1) + '%' : '—';
      case 'gauge_ok':
      case 'pld_ok':
        return n >= 1 ? 'OK' : '—';
      case 'ac_ok':
        if (!allValues || !(Number(allValues.pld_ok) >= 1) || !Number.isFinite(n)) return '—';
        return n >= 1 ? 'ext' : 'batt';
      case 'on_battery_s':
        return fmtOverviewTimeRemain(n);
      case 'time_remaining_s':
        if (!Number.isFinite(n) || n < 0) return '—';
        return fmtOverviewTimeRemain(n);
    }
    return null;
  }

  // Bench tumble cal (config.calibration) — display-only; hub samples stay raw.
  const CAL_ACCEL_CH = ['accel_x', 'accel_y', 'accel_z'];
  const CAL_GYRO_CH = ['anglvel_x', 'anglvel_y', 'anglvel_z'];
  const CAL_MAG_CH = ['mag_x_ut', 'mag_y_ut', 'mag_z_ut'];

  function tumbleCal() {
    try {
      return (typeof state !== 'undefined' && state.config && state.config.calibration) || null;
    } catch (_) {
      return null;
    }
  }

  const DEG_TO_RAD = Math.PI / 180;

  function gyroTCOTable(cal) {
    const tco = cal && cal.gyro_tco;
    if (!tco || !Array.isArray(tco.knees_c) || tco.knees_c.length < 2) return null;
    const d = tco.delta_dps;
    if (!d || !d.x || d.x.length !== tco.knees_c.length) return null;
    return tco;
  }

  /** Δb(T) in rad/s from calibration.gyro_tco (delta_dps knees). */
  function gyroTCODeltaRad(tco, tempC) {
    if (!tco) return [0, 0, 0];
    const knees = tco.knees_c;
    const axes = [tco.delta_dps.x, tco.delta_dps.y, tco.delta_dps.z];
    const t = Number(tempC);
    const at = (ys) => {
      if (!Number.isFinite(t)) return 0;
      if (t <= knees[0]) return ys[0];
      if (t >= knees[knees.length - 1]) return ys[ys.length - 1];
      let i = 1;
      while (i < knees.length && knees[i] < t) i++;
      const t0 = knees[i - 1];
      const t1 = knees[i];
      const w = (t - t0) / (t1 - t0);
      return ys[i - 1] + w * (ys[i] - ys[i - 1]);
    };
    return axes.map((ys) => at(ys) * DEG_TO_RAD);
  }

  function isCabinGyroDevice(device) {
    return device === 'icm45686-gyro' || (device.startsWith('icm45686') && device.endsWith('-gyro'));
  }

  function channelHasTumbleCal(device, channel) {
    const cal = tumbleCal();
    if (!cal) return false;
    if (
      device === 'icm45686-accel' &&
      (CAL_ACCEL_CH.includes(channel) || channel === ACCEL_TOTAL) &&
      cal.cabin_imu
    ) {
      return true;
    }
    if (CAL_GYRO_CH.includes(channel) && isCabinGyroDevice(device)) {
      // Boldface gyro whenever IMU cal and/or TCO table is present (table is
      // shipped by default). Constant OFFUSER bias is not soft-subtracted again;
      // Δb(T) still is.
      return !!(cal.cabin_imu || gyroTCOTable(cal));
    }
    if (
      device === 'mmc5983' &&
      (CAL_MAG_CH.includes(channel) || channel === MAG_TOTAL) &&
      cal.pod_mag
    ) {
      return true;
    }
    if (
      (device.endsWith('-accel') || isIMUDevice(device)) &&
      (CAL_ACCEL_CH.includes(channel) || channel === ACCEL_TOTAL) &&
      cal.cabin_imu &&
      device.startsWith('icm45686')
    ) {
      return true;
    }
    return false;
  }

  function applyTumbleCal(device, values) {
    const cal = tumbleCal();
    const out = { ...(values || {}) };
    if (!cal) return out;
    const imu = cal.cabin_imu;
    if (imu && (device === 'icm45686-accel' || (device.startsWith('icm45686') && !device.endsWith('-gyro')))) {
      const S = imu.accel_scale;
      const b = imu.accel_bias;
      const onChip =
        imu.accel_offuser_applied != null ? !!imu.accel_offuser_applied : !!imu.offuser_applied;
      if (S && S.length >= 3) {
        for (let i = 0; i < 3; i++) {
          const k = CAL_ACCEL_CH[i];
          if (out[k] != null && Number.isFinite(Number(out[k]))) {
            let v = Number(out[k]);
            // Bias is programmed into OFFUSER when applied; only scale stays soft.
            if (!onChip && b && b.length >= 3) v = v - b[i];
            out[k] = S[i] * v;
          }
        }
      }
      const mag = accelMagnitude(out);
      if (mag != null) out[ACCEL_TOTAL] = mag;
    }
    if (isCabinGyroDevice(device) && CAL_GYRO_CH.some((k) => out[k] != null)) {
      const tco = gyroTCOTable(cal);
      const tempC = out.temp_c;
      const deltaT = gyroTCODeltaRad(tco, tempC);
      const tCal =
        imu && Number.isFinite(Number(imu.temp_cal_c))
          ? Number(imu.temp_cal_c)
          : tco
            ? Number(tco.t_ref_c)
            : tempC;
      const deltaCal = gyroTCODeltaRad(tco, tCal);
      const onChip =
        imu &&
        (imu.gyro_offuser_applied != null ? !!imu.gyro_offuser_applied : !!imu.offuser_applied);
      const gb = imu && imu.gyro_bias;
      for (let i = 0; i < 3; i++) {
        const k = CAL_GYRO_CH[i];
        if (out[k] == null || !Number.isFinite(Number(out[k]))) continue;
        let v = Number(out[k]);
        if (onChip) {
          // Chip zeros bias at T_ref; soft peel Δb(T) only.
          v -= deltaT[i];
        } else if (gb && gb.length >= 3) {
          // Soft constant at T_cal plus shape to current T.
          v -= gb[i] + (deltaT[i] - deltaCal[i]);
        } else if (tco) {
          v -= deltaT[i];
        }
        out[k] = v;
      }
    }
    if (cal.pod_mag && device === 'mmc5983') {
      const L = cal.pod_mag.soft_iron_diag;
      const H = cal.pod_mag.hard_iron_ut;
      if (L && H && L.length >= 3 && H.length >= 3) {
        for (let i = 0; i < 3; i++) {
          const k = CAL_MAG_CH[i];
          if (out[k] != null && Number.isFinite(Number(out[k]))) {
            out[k] = L[i] * (Number(out[k]) - H[i]);
          }
        }
      }
      const m = magMagnitudeUT(out);
      if (m != null) out[MAG_TOTAL] = m;
    }
    return out;
  }

  function formatOverviewCell(device, channel, value, allValues) {
    if (value == null || (typeof value === 'number' && !Number.isFinite(value))) {
      if (device === 'bq27441' && bq27441UnlearnedField(channel, allValues)) return '—';
      return '—';
    }
    if (device === 'system') {
      const s = formatSystemOverviewCell(channel, value);
      if (s !== null) return s;
    }
    if (device === 'ups') {
      const s = formatUpsOverviewCell(channel, value, allValues);
      if (s !== null) return s;
    }
    if (device === 'compass' && channel === 'align_active') {
      return Number(value) ? '✓' : '—';
    }
    if (channel === 'fix_time_unix_s') {
      const d = new Date(value * 1000);
      if (!Number.isFinite(value) || Number.isNaN(d.getTime())) return '—';
      const h = String(d.getUTCHours()).padStart(2, '0');
      const m = String(d.getUTCMinutes()).padStart(2, '0');
      const s = String(d.getUTCSeconds()).padStart(2, '0');
      return `${h}:${m}:${s}`;
    }
    if (channel === 'lat' || channel === 'lon') return fmtOverviewNum(value, 2) + '°';
    if (channel === 'alt_msl') return fmtOverviewNum(value * M_TO_FT, 0) + ' ft';
    if (channel === 'h_acc' || channel === 'v_acc') {
      const ft = value * M_TO_FT;
      return '±' + fmtOverviewNum(ft, ft < 10 ? 1 : 0) + ' ft';
    }
    if (channel === 'gs_acc') {
      const kt = value * MPS_TO_KT;
      return '±' + fmtOverviewNum(kt, 1) + ' kt';
    }
    if (channel === 'gs') return fmtOverviewNum(value * MPS_TO_KT, 0) + ' kt';
    if (channel === 'track') return fmtOverviewNum(heading360(value), 0) + '°';
    if (channel === 'vs') {
      const fpm = value * MPS_TO_FPM;
      const sign = fpm >= 0 ? '+' : '';
      return sign + fmtOverviewNum(fpm, 0) + ' fpm';
    }
    if (channel === 'fix') return String(Math.round(value));
    if (channel === 'sats') return String(Math.round(value));
    if (channel === 'yaw') return fmtOverviewNum(heading360(value), 0) + '°';
    if (channel === 'roll' || channel === 'pitch') {
      return fmtOverviewNum(value, 0) + '°';
    }
    if (isHeadingChannel(channel)) return fmtOverviewNum(heading360(value), 0) + '°';
    if (channel === 'ias_kt' || channel === 'tas_kt') return fmtOverviewNum(value, 0) + ' kt';
    if (channel.endsWith('_ft')) return fmtOverviewNum(value, 0) + ' ft';
    if (channel === 'field_f_nt' || channel === 'field_h_nt' ||
        channel === 'field_x_nt' || channel === 'field_y_nt' || channel === 'field_z_nt') {
      // Stored as nT; show µT to match the dedicated geo / compass tabs.
      return fmtOverviewNum(Number(value) / 1000, 2) + ' µT';
    }
    if (channel === 'declination' || channel === 'inclination') {
      return fmtOverviewNum(value, 1) + '°';
    }
    if (channel === MAG_TOTAL) {
      return fmtOverviewNum(value, 2) + ' µT';
    }
    if (channel.endsWith('_ut') || channel.startsWith('magn_')) {
      return fmtOverviewNum(value, 2);
    }
    if (channel.match(/^anglvel_[xyz]$/)) {
      return fmtOverviewNum(value * RAD_TO_DEG, 2) + '°/s';
    }
    if (channel === ACCEL_TOTAL || channel.match(/^accel_[xyz]$/)) {
      return fmtOverviewNum(value, Math.abs(value) >= 10 ? 2 : Math.abs(value) >= 1 ? 3 : 4);
    }
    if (channel === 'static_pressure_pa') {
      return fmtOverviewNum(value / 100, 3) + ' hPa';
    }
    if (channel.endsWith('_pa')) {
      return fmtOverviewNum(value, Math.abs(value) >= 1000 ? 0 : 1) + ' Pa';
    }
    if (channel.endsWith('_c') || channel === 'temp') {
      return fmtOverviewNum(value, 2) + '°';
    }
    if (channel === 'battery_voltage_v') return fmtOverviewNum(value, 2) + ' V';
    if (channel === 'battery_soc_pct') return fmtOverviewNum(value, 0) + '%';
    if (channel === 'battery_time_remain_s') return fmtOverviewTimeRemain(value);
    if (channel.endsWith('_dp_pa')) return fmtOverviewNum(value, 0) + ' Pa';
    if (typeof value === 'number' && Number.isFinite(value)) {
      const abs = Math.abs(value);
      if (abs >= 1000) return fmtOverviewNum(value, 1);
      if (abs >= 1) return fmtOverviewNum(value, 3);
      if (abs >= 0.01) return fmtOverviewNum(value, 4);
      return value.toExponential(2);
    }
    return String(value);
  }

  // fmtCell renders a single value to display HTML, or an em dash when absent.
  function fmtCell(device, channel, value) {
    if (value == null || !Number.isFinite(Number(value))) {
      return '—';
    }
    const out = formatValue(device, channel, Number(value));
    return out.html ?? String(out.text ?? '');
  }

  return {
    channelLabel,
    formatValue,
    fmtCell,
    sortKeys,
    rowClass,
    gpsFootnote,
    bq27441Footnote,
    fmtDefault,
    overviewLayout,
    formatOverviewCell,
    overviewBlockClass,
    publishingStale,
    overviewCellClass,
    upsAbsent,
    overviewDeviceName,
    chipName,
    noSmoothChannel,
    listSmoothGroups,
    smoothGroupLabel,
    heading360,
    isHeadingChannel,
    channelHasTumbleCal,
    applyTumbleCal,
    withDerived,
  };
})();
