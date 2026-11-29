#!/bin/bash
# Record-only X1200 battery and Pi 5 V / thermal logger.
#
# Once per second, append one CSV row and fsync it so the last samples
# before a hard 5 V cut survive on disk. This program never shuts down,
# reboots, or writes any GPIO.
#
# GPIO16 is the X1200 charge-control pin and must not be driven. AC-present
# is read from the x120x kernel driver's sysfs (GPIO6). The MAX17040 at
# I2C 0x36 is bound to that driver (UU in i2cdetect); this script reads
# voltage and SOC from sysfs, not raw I2C.
#
# Install:
#   sudo install -m 755 deploy/x1200log/x1200log.sh /usr/local/bin/x1200log.sh
#   sudo install -m 644 deploy/x1200log/kingfisher-x1200log.service /etc/systemd/system/kingfisher-x1200log.service
#   sudo mkdir -p /var/log/x1200
#   sudo systemctl daemon-reload && sudo systemctl enable --now kingfisher-x1200log.service

interval="${1:-1}"
LOGDIR="${X1200LOG_DIR:-/var/log/x1200}"
KEEP_DAYS="${X1200LOG_KEEP_DAYS:-14}"
MAX_BYTES="${X1200LOG_MAX_BYTES:-33554432}"
BAT=/sys/class/power_supply/x120x-battery
AC=/sys/class/power_supply/x120x-ac/online

HEADER="utc,epoch,vbat_v,soc_pct,ac_present,ext5v_v,vdd_core_a,throttled,temp_c,load1,load5,load15"

read_sys() {
  local v=""
  [ -r "$1" ] && read -r v < "$1"
  if [ -n "$v" ]; then
    printf '%s' "$v"
  else
    printf 'NA'
  fi
}

uv_to_v() {
  local uv="$1"
  case "$uv" in
    ''|NA|*[!0-9]*) printf 'NA' ;;
    *) printf '%d.%06d' "$((uv / 1000000))" "$((uv % 1000000))" ;;
  esac
}

vcgencmd_value() {
  # usage: vcgencmd_value STRIP cmd [args...]
  # "     EXT5V_V volt(24)=5.06922000V" -> "5.06922000"
  # "temp=59.3'C" -> "59.3"
  # "throttled=0x0" -> "0x0"
  local out strip="$1"
  shift
  out=$(vcgencmd "$@" 2>/dev/null) || { printf 'NA'; return; }
  out=${out#*=}
  out=${out%"$strip"}
  if [ -n "$out" ]; then
    printf '%s' "$out"
  else
    printf 'NA'
  fi
}

open_log() {
  local day="$1"
  LOG="$LOGDIR/x1200-${day}.csv"
  if [ ! -f "$LOG" ]; then
    printf '%s\n' "$HEADER" > "$LOG"
    chmod 0644 "$LOG" 2>/dev/null || true
  elif [ ! -s "$LOG" ]; then
    printf '%s\n' "$HEADER" > "$LOG"
  fi
}

prune() {
  find "$LOGDIR" -maxdepth 1 -type f -name 'x1200-*.csv' -mtime +"$KEEP_DAYS" -delete 2>/dev/null || true
  find "$LOGDIR" -maxdepth 1 -type f -name 'x1200-*.csv.[0-9]*' -mtime +"$KEEP_DAYS" -delete 2>/dev/null || true
}

rotate_if_huge() {
  local sz i
  sz=$(stat -c %s "$LOG" 2>/dev/null || echo 0)
  [ "$sz" -gt "$MAX_BYTES" ] || return 0
  for ((i=3; i>=1; i--)); do
    [ -f "$LOG.$i" ] && mv -f "$LOG.$i" "$LOG.$((i+1))"
  done
  mv -f "$LOG" "$LOG.1"
  printf '%s\n' "$HEADER" > "$LOG"
  chmod 0644 "$LOG" 2>/dev/null || true
}

mkdir -p "$LOGDIR"
day=$(date -u +%F)
open_log "$day"
prune
last_prune=$EPOCHSECONDS

while :; do
  now_day=$(date -u +%F)
  if [ "$now_day" != "$day" ]; then
    day="$now_day"
    open_log "$day"
  fi

  utc=$(date -u +%Y-%m-%dT%H:%M:%S.%3NZ)
  epoch="$EPOCHREALTIME"
  vbat=$(uv_to_v "$(read_sys "$BAT/voltage_now")")
  soc=$(read_sys "$BAT/capacity")
  ac=$(read_sys "$AC")
  ext5v=$(vcgencmd_value V pmic_read_adc EXT5V_V)
  corea=$(vcgencmd_value A pmic_read_adc VDD_CORE_A)
  throttled=$(vcgencmd_value "" get_throttled)
  temp=$(vcgencmd_value "'C" measure_temp)
  load1=NA; load5=NA; load15=NA
  read -r load1 load5 load15 _ < /proc/loadavg

  printf '%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s\n' \
    "$utc" "$epoch" "$vbat" "$soc" "$ac" \
    "$ext5v" "$corea" "$throttled" "$temp" \
    "$load1" "$load5" "$load15" >> "$LOG"
  sync -d "$LOG"

  if [ $((EPOCHSECONDS - last_prune)) -ge 3600 ]; then
    prune
    rotate_if_huge
    last_prune=$EPOCHSECONDS
  fi

  sleep "$interval"
done
