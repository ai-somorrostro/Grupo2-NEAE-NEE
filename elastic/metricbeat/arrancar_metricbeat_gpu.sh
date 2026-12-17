#!/usr/bin/env bash
# Arranca el Metricbeat del servidor GPU si no está corriendo (sin sudo).
#
# Sirve para cuando no se puede instalar metricbeat-gpu.service. Se llama desde el
# crontab del usuario g2, al arrancar el servidor y cada 5 minutos por si se cae:
#     @reboot      ~/Grupo2-NEAE-NEE/elastic/metricbeat/arrancar_metricbeat_gpu.sh
#     */5 * * * *  ~/Grupo2-NEAE-NEE/elastic/metricbeat/arrancar_metricbeat_gpu.sh
# Si ya corre (a mano o con systemd), no hace nada. Log en ~/metricbeat-gpu.log
set -u
DIR="${METRICBEAT_DIR:-$HOME/metricbeat-9.6.0-linux-x86_64}"
LOG="$HOME/metricbeat-gpu.log"

for pid in $(pgrep -x metricbeat); do
    if [ "$(readlink "/proc/$pid/cwd")" = "$DIR" ] || \
       tr '\0' ' ' < "/proc/$pid/cmdline" | grep -q "$DIR"; then
        exit 0                                  # ya está corriendo
    fi
done

cd "$DIR" || { echo "$(date -Is) no existe $DIR" >> "$LOG"; exit 1; }
echo "$(date -Is) arrancando metricbeat" >> "$LOG"
setsid nohup ./metricbeat -e -c metricbeat.yml --path.data ./data >> "$LOG" 2>&1 < /dev/null &
