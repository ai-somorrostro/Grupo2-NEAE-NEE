#!/usr/bin/env python3
"""gpu_estado · Endpoint JSON con los procesos que usan la GPU (servidor g2-gpu).

Metricbeat (módulo http, json.is_array) hace GET http://127.0.0.1:9401/ cada 10 s y
guarda un documento por proceso en el índice metricbeat-*, con los campos:

    http.gpu_estado.pid             PID del proceso
    http.gpu_estado.usuario         usuario dueño del proceso (de /proc/<pid>/status)
    http.gpu_estado.proceso         nombre del ejecutable (basename de la ruta)
    http.gpu_estado.ruta            ruta completa del ejecutable
    http.gpu_estado.memoria_mb      VRAM que ocupa en la GPU (MiB)
    http.gpu_estado.tiempo_activo_s segundos desde que arrancó el proceso

Si ningún proceso usa la GPU se devuelve un array vacío y Metricbeat no escribe nada:
es el comportamiento normal, no un fallo. Si un proceso muere entre la llamada a
nvidia-smi y la lectura de /proc, usuario sale como "?" y tiempo_activo_s como null
(null no mapea: si saliera "?", el mapeo dinámico convertiría el campo a keyword y
rechazaría todos los números posteriores).

Solo escucha en 127.0.0.1 (la red interna no necesita llegar aquí; el scrape lo hace
Metricbeat, que corre en este mismo servidor). La RAM del host y el resto de métricas de
la GPU (uso, temperatura, consumo) NO las da este script: vienen del módulo system y de
dcgm-exporter (docker-compose), ver docs/monitorizacion_gpu.md.

Uso:
    python3 scripts/gpu_estado.py                 # escucha en 127.0.0.1:9401
    python3 scripts/gpu_estado.py --probar        # imprime la respuesta y sale
"""
import json
import os
import pwd
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PUERTO = 9401

# pid y memoria en las dos primeras posiciones para poder partir por coma con maxsplit=2
# (la ruta del proceso puede contener comas)
COMANDO = [
    "nvidia-smi",
    "--query-compute-apps=pid,used_memory,process_name",
    "--format=csv,noheader,nounits",
]


def _ticks_por_segundo():
    try:
        return os.sysconf("SC_CLK_TCK")
    except (ValueError, OSError):
        return 100


def _uptime_segundos():
    """Segundos desde el arranque de la máquina (primer número de /proc/uptime)."""
    with open("/proc/uptime") as f:
        return float(f.read().split()[0])


def datos_proc(pid):
    """Usuario y segundos de vida del proceso, leyendo /proc como hace `ps` por debajo.

    - usuario: línea "Uid:" de /proc/<pid>/status → nombre de usuario.
    - tiempo_activo_s: uptime del sistema menos el momento de arranque del proceso
      (campo 22 de /proc/<pid>/stat, en ticks de reloj desde el arranque, dividido por
      SC_CLK_TCK). Si el proceso ya no existe, devuelve ("?", None).
    """
    try:
        with open(f"/proc/{pid}/status") as f:
            for linea in f:
                if linea.startswith("Uid:"):
                    uid = int(linea.split()[1])
                    break
            else:
                uid = None
        usuario = pwd.getpwuid(uid).pw_name if uid is not None else "?"
        with open(f"/proc/{pid}/stat") as f:
            # el campo 22 (1-indexed) es starttime; el nombre del proceso puede tener
            # espacios y paréntesis, así que se parte tras el último ')'
            campos = f.read().rsplit(")", 1)[1].split()
            starttime = int(campos[19])       # campo 22 contando el nombre como uno solo
        tiempo = round(_uptime_segundos() - starttime / _ticks_por_segundo())
        return usuario, max(tiempo, 0)
    except (FileNotFoundError, ProcessLookupError, PermissionError,
            ValueError, IndexError, OSError):
        return "?", None


def procesos_gpu():
    """Una lista con un diccionario por proceso usando la GPU."""
    try:
        r = subprocess.run(COMANDO, capture_output=True, text=True, timeout=15)
    except FileNotFoundError:
        raise RuntimeError("no se encontró nvidia-smi: ¿está instalado el driver NVIDIA?")
    except subprocess.TimeoutExpired:
        raise RuntimeError("nvidia-smi no contestó en 15 s")
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "").strip() or f"nvidia-smi devolvió {r.returncode}")

    docs = []
    for linea in r.stdout.splitlines():
        partes = [p.strip() for p in linea.split(",", 2)]
        if len(partes) != 3:
            continue                      # línea vacía o basura: se ignora
        pid, memoria, ruta = partes
        try:
            pid_n = int(pid)
            memoria_f = float(memoria)
        except ValueError:
            continue                      # formato inesperado: se ignora en vez de tumbar el servicio
        usuario, tiempo = datos_proc(pid_n)
        docs.append({
            "pid": pid_n,
            "usuario": usuario,
            "proceso": ruta.rsplit("/", 1)[-1],
            "ruta": ruta,
            "memoria_mb": memoria_f,
            "tiempo_activo_s": tiempo,
        })
    return docs


class Manejador(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ("/", "/procesos"):
            self.send_error(404)
            return
        try:
            cuerpo = json.dumps(procesos_gpu()).encode("utf-8")
        except RuntimeError as e:
            self.send_response(500)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)


def main():
    if "--probar" in sys.argv:
        try:
            print(json.dumps(procesos_gpu(), indent=2, ensure_ascii=False))
        except RuntimeError as e:
            print(json.dumps({"error": str(e)}, indent=2, ensure_ascii=False))
            sys.exit(1)
        return
    servidor = ThreadingHTTPServer(("127.0.0.1", PUERTO), Manejador)
    print(f"gpu_estado escuchando en http://127.0.0.1:{PUERTO}/", flush=True)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
