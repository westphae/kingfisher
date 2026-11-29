# X1200 battery and voltage logger

Record-only logger for the Geekworm X1200 on kf-pi. It writes one CSV row
per second and fsyncs that line so the last samples before a hard 5 V cut
survive on disk.

This service never shuts down, reboots, or writes any GPIO. It is not a
watchdog.

## Hardware

I²C is already enabled on kf-pi (`dtparam=i2c_arm=on` in
`/boot/firmware/config.txt`). Do not change `config.txt` or reboot to use
this logger.

`i2cdetect -y 1` shows `UU` at `0x36`. That is the X1200 MAX17040 fuel
gauge, bound to the `x120x` kernel driver. The logger reads voltage and
SOC from sysfs (`/sys/class/power_supply/x120x-battery/`), not from raw
I²C, so it does not fight the driver.

| Signal | Hardware | How this logger reads it |
| --- | --- | --- |
| Cell voltage, SOC | MAX17040 at I²C `0x36` | `x120x-battery/voltage_now`, `capacity` |
| AC present | GPIO6 input: high = adapter OK, low = power lost | `x120x-ac/online` (same GPIO, via the driver) |
| Charge control | GPIO16: high disables charging | **never written** |

GPIO16 may already be an output owned by the `x120x` driver. This logger
does not request or drive that line. `gpioget` is also avoided: the
driver already holds GPIO6, and a userspace request can fail or change
the line.

## Log files

Directory: `/var/log/x1200/`

Daily files named `x1200-YYYY-MM-DD.csv` (UTC date). Files older than 14
days are deleted. A 32 MiB size cap is a backstop; at 1 Hz a day is
about 10 MiB.

Columns:

```
utc,epoch,vbat_v,soc_pct,ac_present,ext5v_v,vdd_core_a,throttled,temp_c,load1,load5,load15
```

- `vbat_v`, `soc_pct`, `ac_present` — X1200 pack (AC `1` = adapter present)
- `ext5v_v`, `vdd_core_a`, `throttled` — Pi 5 PMIC (`vcgencmd`)
- `temp_c` — SoC temperature
- `load1/5/15` — `/proc/loadavg`

A healthy row on adapter power looks like a pack near 4.15 V and 95 %
SOC, `ac_present=1`, `ext5v_v` around 5.0–5.1 V, and `throttled=0x0`.

## After a power cut

The last fsynced row is the last known state before the Pi went dark.
Compare pack health (`vbat_v`, `soc_pct`, `ac_present`) with the Pi's
5 V rail (`ext5v_v`). A full pack and a still-good `ext5v_v` right up to
a sudden stop points at a lost connection or the X1200 dropping its
output, not a drained battery.

```sh
ls -lt /var/log/x1200/
# Use the UTC date of the cut (CST/CDT is UTC-6 / UTC-5).
tail -n 30 /var/log/x1200/x1200-YYYY-MM-DD.csv
```

If the cut landed near UTC midnight, also check the previous day's file.

Higher-rate traces already run on kf-pi and can be correlated by `epoch`:

- `/var/log/ups-trace.log` — `ups-watch.service`, ~10 Hz battery/AC
- `/var/log/psu-trace.log` — `psu-logger.service`, ~5 Hz EXT5V / core / throttle

Those two are not combined, and they do not record temperature or load.

## Install

From the kingfisher repo root on kf-pi:

```sh
sudo install -m 755 deploy/x1200log/x1200log.sh /usr/local/bin/x1200log.sh
sudo install -m 644 deploy/x1200log/kingfisher-x1200log.service /etc/systemd/system/kingfisher-x1200log.service
sudo mkdir -p /var/log/x1200
sudo systemctl daemon-reload
sudo systemctl enable --now kingfisher-x1200log.service
```

Check that it is running and the CSV is growing:

```sh
systemctl status kingfisher-x1200log.service
tail -f /var/log/x1200/x1200-$(date -u +%F).csv
```
