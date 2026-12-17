"""Crea en Kibana las alertas del reto (licencia Basic: conectores Index y Server log).

Reglas:
  - Disco > 85 % por nodo (Metricbeat, máximo de 5 min)
  - Metricbeat sin datos en 5 min (se ha caído una VM o el beat)
  - Más de 5 consultas sin respuesta en la última hora (chatbot)
  - VRAM de la GPU > 90 % (36864 MiB de 40960, servidor g2-gpu, máx. 5 min)
  - Temperatura de la GPU > 85 °C (servidor g2-gpu, máx. 5 min)
Las de RAM > 85 % y CPU > 85 % ya existen en Kibana y este script no las toca.
Las de GPU leen metricbeat-* con los campos http.gpu_metricas.* (scripts/gpu_estado.py,
ruta /gpu); para que existan, Metricbeat debe correr en g2-gpu (docs/monitorizacion_gpu.md).

Cada regla escribe un documento en el índice `alertas-reto1` (conector Index que ya
existe) y una línea en el log de Kibana (conector Server log).
Se puede lanzar varias veces: si una regla ya existe, la actualiza.

Uso:
    python elastic/kibana/crear_alertas.py                 # pide usuario y contraseña
    KIBANA_URL=http://localhost:5601 python elastic/kibana/crear_alertas.py
Variables opcionales: KIBANA_URL, KIBANA_USER, KIBANA_PASSWORD o KIBANA_API_KEY.
"""
import getpass
import json
import os
import sys
import time

import requests

KIBANA = os.getenv("KIBANA_URL", "http://192.168.136.213:5601").rstrip("/")
CONECTOR_INDEX = "alertas-reto1"
CONECTOR_LOG = "log-servidor-reto1"


def sesion():
    s = requests.Session()
    s.headers.update({"kbn-xsrf": "true", "Content-Type": "application/json"})
    if os.getenv("KIBANA_API_KEY"):
        s.headers["Authorization"] = "ApiKey " + os.environ["KIBANA_API_KEY"]
    elif os.getenv("KIBANA_SIN_LOGIN") != "1":
        usuario = os.getenv("KIBANA_USER") or input("Usuario de Kibana: ")
        s.auth = (usuario, os.getenv("KIBANA_PASSWORD") or getpass.getpass("Contraseña: "))
    return s


def conector(s, ident, tipo, nombre, config):
    r = s.get(f"{KIBANA}/api/actions/connector/{ident}")
    if r.status_code == 200:
        print(f"  conector {nombre}: ya existe")
        return
    for intento in range(3):   # Kibana a veces responde 503 si va cargado: se reintenta
        r = s.post(f"{KIBANA}/api/actions/connector/{ident}",
                   json={"name": nombre, "connector_type_id": tipo, "config": config, "secrets": {}})
        if r.status_code != 503:
            break
        time.sleep(5)
    if not r.ok:
        sys.exit(f"  conector {nombre}: error {r.status_code} {r.text[:400]}")
    print(f"  conector {nombre}: creado")


def acciones(grupo, mensaje):
    """Las dos acciones de cada regla: documento en alertas-reto1 y línea en el log de Kibana."""
    frecuencia = {"summary": False, "notify_when": "onActionGroupChange", "throttle": None}
    return [
        {"id": CONECTOR_INDEX, "group": grupo, "frequency": frecuencia,
         "params": {"documents": [{"regla": "{{rule.name}}", "alerta": "{{alert.id}}",
                                   "mensaje": mensaje, "valor": "{{context.value}}",
                                   "fecha": "{{date}}"}]}},
        {"id": CONECTOR_LOG, "group": grupo, "frequency": frecuencia,
         "params": {"level": "warn", "message": "[NEAE] {{rule.name}}: " + mensaje + " ({{alert.id}})"}},
    ]


def umbral_metricbeat(nombre, agregacion, campo, umbral, mensaje):
    return {"name": nombre, "rule_type_id": "metrics.alert.threshold", "consumer": "infrastructure",
            "schedule": {"interval": "1m"}, "tags": ["reto1", "infraestructura"],
            "params": {"criteria": [{"aggType": agregacion, "comparator": ">", "metric": campo,
                                     "threshold": [umbral], "timeSize": 5, "timeUnit": "m"}],
                       "groupBy": ["host.name"], "noDataBehavior": "recover", "sourceId": "default"},
            "actions": acciones("metrics.threshold.fired", mensaje)}


def consulta_es(nombre, indice, consulta, comparador, umbral, tamano, unidad, mensaje, etiqueta):
    return {"name": nombre, "rule_type_id": ".es-query", "consumer": "stackAlerts",
            "schedule": {"interval": "1m"}, "tags": ["reto1", etiqueta],
            "params": {"searchType": "esQuery", "index": [indice], "timeField": "@timestamp",
                       "esQuery": json.dumps({"query": consulta}), "size": 0,
                       "thresholdComparator": comparador, "threshold": [umbral],
                       "timeWindowSize": tamano, "timeWindowUnit": unidad,
                       "aggType": "count", "groupBy": "all", "excludeHitsFromPreviousRun": False},
            "actions": acciones("query matched", mensaje)}


REGLAS = {
    "reto1-disco-lleno": umbral_metricbeat(
        "Alerta disco > 85%", "max", "system.filesystem.used.pct", 0.85,
        "Disco por encima del 85 % en {{context.group}}"),
    "reto1-metricbeat-sin-datos": consulta_es(
        "Metricbeat sin datos (5 min)", "metricbeat-*", {"match_all": {}}, "<", 1, 5, "m",
        "No llegan datos de Metricbeat: puede haberse caído una VM o el beat", "infraestructura"),
    "reto1-consultas-sin-respuesta": consulta_es(
        "Muchas consultas sin respuesta", "neae-consultas-activo", {"term": {"abstencion": True}},
        ">", 5, 1, "h",
        "Más de 5 consultas sin respuesta en la última hora: revisar el corpus o el umbral",
        "chatbot"),
    # --- GPU (g2-gpu): leen http.gpu_metricas.* (scripts/gpu_estado.py, ruta /gpu) ---
    # 36864 MiB = 90 % de los 40960 MiB de la A800; umbral_metricbeat usa el máximo
    # de 5 min, así que no salta por un pico de milisegundos.
    "reto1-vram-alta": umbral_metricbeat(
        "Alerta VRAM > 90%", "max", "http.gpu_metricas.vram_usada_mb", 36864,
        "VRAM de la GPU por encima del 90 % (36864 MiB) en {{context.group}}"),
    "reto1-gpu-caliente": umbral_metricbeat(
        "Alerta GPU > 85°C", "max", "http.gpu_metricas.temperatura_c", 85,
        "Temperatura de la GPU por encima de 85 °C en {{context.group}}"),
}


def regla(s, ident, cuerpo):
    for intento in range(5):   # si Kibana va cargado responde 503 (timeout): se espera y se reintenta
        existe = s.get(f"{KIBANA}/api/alerting/rule/{ident}").status_code == 200
        if existe:             # puede haberse creado aunque el intento anterior diera timeout
            datos = {k: cuerpo[k] for k in ("name", "schedule", "tags", "params", "actions")}
            r = s.put(f"{KIBANA}/api/alerting/rule/{ident}", json=datos)
            accion = "actualizada"
        else:
            r = s.post(f"{KIBANA}/api/alerting/rule/{ident}", json=cuerpo)
            accion = "creada"
        if r.status_code != 503:
            break
        print(f"  regla {cuerpo['name']}: Kibana no contesta a tiempo, reintento en 20 s...")
        time.sleep(20)
    if not r.ok:
        sys.exit(f"  regla {cuerpo['name']}: error {r.status_code} {r.text[:300]}")
    print(f"  regla {cuerpo['name']}: {accion}")


def main():
    s = sesion()
    r = s.get(f"{KIBANA}/api/status")
    if r.status_code == 401:
        sys.exit("Usuario o contraseña incorrectos")
    print(f"Kibana: {KIBANA}")
    conector(s, CONECTOR_INDEX, ".index", "alertas-reto1", {"index": "alertas-reto1", "refresh": False})
    conector(s, CONECTOR_LOG, ".server-log", "log-servidor-reto1", {})
    for ident, cuerpo in REGLAS.items():
        regla(s, ident, cuerpo)
    print("Listo. Se ven en Stack Management > Rules; lo que disparan, en el índice alertas-reto1.")


if __name__ == "__main__":
    main()
