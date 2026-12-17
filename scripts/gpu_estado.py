#!/usr/bin/env python3
"""gpu_estado · Endpoint JSON con las métricas y los procesos de la GPU (servidor g2-gpu).

Dos rutas, las dos sacadas de nvidia-smi:

GET /gpu  -> un objeto con el estado de la GPU. Metricbeat (módulo http, namespace
gpu_metricas) lo recoge cada 10 s como http.gpu_metricas.*:

    uso_pct          uso de la GPU (%)
    vram_usada_mb    VRAM usada (MiB)        vram_libre_mb / vram_total_mb
    vram_pct         VRAM usada sobre el total (%)
    vram_usada_gb    VRAM usada en GB        vram_total_gb: total en GB
    temperatura_c    temperatura (°C)
    consumo_w        consumo (W)             limite_w: tope de consumo
    reloj_sm_mhz     reloj SM (MHz)          reloj_mem_mhz: reloj de memoria
    nombre           modelo de la GPU

(Antes se usaba dcgm-exporter, pero DCGM no arranca dentro del LXC de g2-gpu:
"Host engine is running as non-root", también como root.)

GET /     -> los procesos que usan la GPU. Metricbeat (módulo http, json.is_array) guarda
un documento por proceso en el índice metricbeat-*, con los campos:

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
Metricbeat, que corre en este mismo servidor). La RAM y el disco del host vienen del
módulo system de Metricbeat, ver docs/monitorizacion_gpu.md.

Uso:
    python3 scripts/gpu_estado.py                 # escucha en 127.0.0.1:9401
    python3 scripts/gpu_estado.py --probar        # imprime las dos respuestas y sale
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
    "--query-compute-apps=pid,used_memory,process_name",
    "--format=csv,noheader,nounits",
]

# Métricas de la GPU: (campo de nvidia-smi, nombre en el JSON)
CAMPOS_GPU = [
    ("utilization.gpu", "uso_pct"),
    ("memory.used", "vram_usada_mb"),
    ("memory.free", "vram_libre_mb"),
    ("memory.total", "vram_total_mb"),
    ("temperature.gpu", "temperatura_c"),
    ("power.draw", "consumo_w"),
    ("power.limit", "limite_w"),
    ("clocks.sm", "reloj_sm_mhz"),
    ("clocks.mem", "reloj_mem_mhz"),
]


def _nvidia_smi(argumentos):
    """Ejecuta nvidia-smi y devuelve su salida; RuntimeError si falla."""
    try:
        r = subprocess.run(["nvidia-smi", *argumentos], capture_output=True, text=True,
                           timeout=15)
    except FileNotFoundError:
        raise RuntimeError("no se encontró nvidia-smi: ¿está instalado el driver NVIDIA?")
    except subprocess.TimeoutExpired:
        raise RuntimeError("nvidia-smi no contestó en 15 s")
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "").strip() or f"nvidia-smi devolvió {r.returncode}")
    return r.stdout


def _numero(texto):
    """'54' -> 54.0; '[N/A]' u otra cosa -> None (null no rompe el mapeo numérico)."""
    try:
        return float(texto)
    except ValueError:
        return None


def metricas_gpu():
    """Un diccionario con el estado de la primera (y única) GPU del servidor."""
    consulta = ",".join(c for c, _ in CAMPOS_GPU) + ",name"
    salida = _nvidia_smi([f"--query-gpu={consulta}", "--format=csv,noheader,nounits"])
    lineas = [l for l in salida.splitlines() if l.strip()]
    if not lineas:
        raise RuntimeError("nvidia-smi no devolvió ninguna GPU")
    partes = [p.strip() for p in lineas[0].split(",", len(CAMPOS_GPU))]
    if len(partes) != len(CAMPOS_GPU) + 1:
        raise RuntimeError(f"salida inesperada de nvidia-smi: {lineas[0]!r}")
    datos = {nombre: _numero(v) for (_, nombre), v in zip(CAMPOS_GPU, partes)}
    datos["nombre"] = partes[-1]
    usada, total = datos["vram_usada_mb"], datos["vram_total_mb"]
    datos["vram_pct"] = round(usada / total * 100, 2) if usada is not None and total else None
    # en GB para las tarjetas del dashboard (Lens no necesita fórmulas así)
    datos["vram_usada_gb"] = round(usada / 1024, 2) if usada is not None else None
    datos["vram_total_gb"] = round(total / 1024, 2) if total is not None else None
    return datos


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
    docs = []
    for linea in _nvidia_smi(COMANDO).splitlines():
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
        rutas = {"/": procesos_gpu, "/procesos": procesos_gpu, "/gpu": metricas_gpu}
        if self.path not in rutas:
            self.send_error(404)
            return
        try:
            cuerpo = json.dumps(rutas[self.path]()).encode("utf-8")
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
            print(json.dumps({"gpu": metricas_gpu(), "procesos": procesos_gpu()},
                             indent=2, ensure_ascii=False))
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
