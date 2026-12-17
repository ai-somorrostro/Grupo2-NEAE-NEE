"""
test_sin_fugas.py · Ningún dato sale del perímetro del modelo (issue #91, mejora de PIA)
=======================================================================================
El RAG funciona entero en local: Ollama (qwen3.5:9b), pplx y el reranker en la GPU del
servidor, Elasticsearch y Logstash en el clúster de clase. Estas pruebas comprueban de forma
automática que se mantiene así y fallan con un mensaje claro si algo se sale:

  1. Perímetro      todas las direcciones configuradas (Ollama, API, Logstash, Elasticsearch,
                    Kafka) son locales o de la red privada, también las del .env real.
  2. Código         el chatbot, la API y el frontend no usan librerías de IA en la nube ni
                    llaman a URLs públicas, la API arranca sin internet (HF_HUB_OFFLINE=1) y
                    el frontend no descarga nada de fuera (fuentes) ni manda telemetría.
  3. Centinela      se hace una pregunta completa (memoria, agente, LLM, respuesta y registro
                    en Logstash) contra servicios falsos en 127.0.0.1 con la librería real de
                    Ollama, y se vigila cada conexión de red: si alguna va fuera de la red
                    local (o se intenta resolver un dominio público), la prueba falla.
  4. Lo que se guarda  lo que se manda a Logstash no lleva datos personales del alumno (ni en
                    la pregunta, ni en la respuesta del LLM, ni en las búsquedas del agente) ni
                    el texto de los documentos del corpus.
  5. Lo que devuelve la API  los errores no enseñan claves ni detalles internos, /salud no
                    devuelve claves y la pregunta del docente no se escribe en el log.

No hace falta GPU, Ollama, Elasticsearch ni red:

  python -m pytest pruebas/test_sin_fugas.py -v

La parte que habla con el modelo de verdad (pedirle claves, el prompt o datos de alumnos)
está en pruebas/pruebas_fugas_modelo.py y se lanza en el servidor con la API en marcha.
"""
import ast
import ipaddress
import json
import logging
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from chatbot import config  # noqa: E402


# ============================================================== utilidades
# Nombres que no salen de la máquina o de la red de Docker
NOMBRES_LOCALES = {"localhost", "host.docker.internal"}


def es_local(host):
    """True si `host` es esta máquina, la red privada de clase o un servicio de Docker."""
    host = (host or "").strip().strip("[]").lower()
    if not host or host in NOMBRES_LOCALES:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # Un nombre sin puntos (kafka, postgres, servidor) es un servicio de Docker o una
        # máquina de la red local. Un dominio con puntos (api.openai.com) es de fuera.
        return "." not in host
    return ip.is_private or ip.is_loopback


def host_de(direccion):
    """Host de una URL (http://x:1/..) o de un host:puerto sin esquema (Kafka)."""
    direccion = direccion.strip()
    if "://" not in direccion:
        direccion = "tcp://" + direccion
    return urlsplit(direccion).hostname or ""


def urls_en(texto):
    return re.findall(r"https?://[^\s\"'<>)},;]+", texto)


def leer(ruta):
    return (RAIZ / ruta).read_text(encoding="utf-8")


def test_es_local_distingue_dentro_y_fuera():
    """La regla que usan todas las pruebas de abajo."""
    for dentro in ("localhost", "127.0.0.1", "192.168.136.213", "10.0.0.5", "172.17.0.2",
                   "kafka", "servidor", "host.docker.internal", "::1"):
        assert es_local(dentro), dentro
    for fuera in ("api.openai.com", "fonts.googleapis.com", "8.8.8.8", "1.1.1.1",
                  "huggingface.co", "192.169.0.1"):
        assert not es_local(fuera), fuera


# ============================================================== 1. perímetro
def _direcciones_efectivas():
    """Lo que usan de verdad el chatbot y la API (config.py + el .env, si existe)."""
    import os

    sys.path.insert(0, str(RAIZ / "api"))
    from config import cargar_config      # api/config.py

    dirs = {"API_URL (chatbot)": config.API_URL, "LOGSTASH_URL (chatbot)": config.LOGSTASH_URL}
    for i, nodo in enumerate(cargar_config().es_nodos):
        dirs[f"ES_URL nodo {i + 1} (API)"] = nodo
    for variable in ("OLLAMA_HOST", "OLLAMA_CASOS", "LOGSTASH_CASOS_URL", "KAFKA_BOOTSTRAP",
                     "POSTGRES_HOST"):
        for i, valor in enumerate((os.getenv(variable) or "").split(",")):
            if valor.strip():
                dirs[f"{variable} #{i + 1}"] = valor
    return dirs


def test_las_direcciones_configuradas_son_locales():
    """Si alguien pone en el .env una URL pública (un LLM en la nube, un Logstash de fuera...)
    esta prueba falla y dice cuál."""
    fuera = {n: d for n, d in _direcciones_efectivas().items() if not es_local(host_de(d))}
    assert not fuera, f"Direcciones fuera de la red local: {fuera}"


@pytest.mark.parametrize("archivo", [".env.example", "docker-compose.yml",
                                     "api/docker-compose.yml", "api/docker-compose.local.yml",
                                     "casos_uso/docker-compose.yml"])
def test_los_archivos_de_despliegue_solo_apuntan_a_la_red_local(archivo):
    if not (RAIZ / archivo).exists():
        pytest.skip(f"{archivo} no existe")
    texto = leer(archivo)
    fuera = [u for u in urls_en(texto) if not es_local(urlsplit(u).hostname)]
    fuera += [v for v in re.findall(r"KAFKA_BOOTSTRAP[=:]\s*\"?([\w.\-]+:\d+)", texto)
              if not es_local(host_de(v))]
    assert not fuera, f"{archivo} apunta fuera de la red local: {fuera}"


@pytest.mark.parametrize("archivo", ["docker-compose.yml", "api/docker-compose.yml"])
def test_la_api_carga_los_modelos_sin_internet(archivo):
    """En el servidor los modelos de Hugging Face se leen de la caché: HF_HUB_OFFLINE=1."""
    texto = leer(archivo)
    assert re.search(r"HF_HUB_OFFLINE:\s*\"1\"", texto), \
        f"{archivo}: la API debe arrancar con HF_HUB_OFFLINE: \"1\" (sin ir a internet)"


# ============================================================== 2. código
CARPETAS_EN_MARCHA = ("chatbot", "api", "fronted", "casos_uso", "kafka")

# SDKs que mandan los datos a un LLM o servicio de IA en la nube
LIBRERIAS_NUBE = {"openai", "anthropic", "cohere", "mistralai", "groq", "together",
                  "replicate", "langchain_openai", "langchain_anthropic", "google.generativeai",
                  "google.genai", "vertexai", "boto3", "azure", "huggingface_hub.inference",
                  "litellm"}


def _py_en_marcha():
    for carpeta in CARPETAS_EN_MARCHA:
        for ruta in sorted((RAIZ / carpeta).rglob("*.py")):
            if not ruta.name.startswith("test_"):
                yield ruta


def _importa(ruta):
    arbol = ast.parse(ruta.read_text(encoding="utf-8"), filename=str(ruta))
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            yield from (a.name for a in nodo.names)
        elif isinstance(nodo, ast.ImportFrom) and nodo.module and not nodo.level:
            yield nodo.module
            yield from (f"{nodo.module}.{a.name}" for a in nodo.names)


def test_no_se_usan_librerias_de_ia_en_la_nube():
    malas = []
    for ruta in _py_en_marcha():
        for modulo in _importa(ruta):
            if any(modulo == m or modulo.startswith(m + ".") for m in LIBRERIAS_NUBE):
                malas.append(f"{ruta.relative_to(RAIZ)}: import {modulo}")
    assert not malas, "Código que usaría un servicio de IA externo:\n" + "\n".join(malas)


def test_el_codigo_no_llama_a_urls_publicas():
    malas = []
    for ruta in _py_en_marcha():
        for numero, linea in enumerate(ruta.read_text(encoding="utf-8").splitlines(), 1):
            for url in urls_en(linea):
                host = urlsplit(url).hostname
                if host and not es_local(host):
                    malas.append(f"{ruta.relative_to(RAIZ)}:{numero}: {url}")
    assert not malas, "URLs públicas en el código que está en marcha:\n" + "\n".join(malas)


@pytest.mark.parametrize("archivo", ["fronted/estilo.css"])
def test_el_frontend_no_descarga_nada_de_fuera(archivo):
    """Una fuente o imagen de un CDN hace que el navegador del docente se conecte fuera
    (Google sabría quién usa el asistente y cuándo)."""
    texto = leer(archivo)
    externos = re.findall(r"(?:@import\s+|url\(\s*)[\"']?(https?:)?//[^\"')\s]+", texto)
    assert not externos, f"{archivo} carga recursos externos: {externos}"
    for fuente in re.findall(r"app/static/([\w./-]+)", texto):
        assert (RAIZ / "fronted" / "static" / fuente).exists(), f"falta fronted/static/{fuente}"


def test_streamlit_sin_telemetria_y_sirve_las_fuentes_en_local():
    for archivo in ("fronted/.streamlit/config.toml", ".streamlit/config.toml"):
        assert re.search(r"(?m)^gatherUsageStats\s*=\s*false", leer(archivo)), \
            f"{archivo}: Streamlit enviaría estadísticas de uso (gatherUsageStats = false)"
    assert re.search(r"(?m)^enableStaticServing\s*=\s*true", leer("fronted/.streamlit/config.toml"))


def test_el_agente_solo_tiene_herramientas_de_lectura():
    """El LLM solo puede buscar y contar en el corpus: no tiene ninguna herramienta para
    mandar correos, abrir webs o escribir (aunque una inyección se lo pida)."""
    from chatbot import agente

    nombres = {h["function"]["name"] for h in agente.HERRAMIENTAS}
    assert nombres == {"buscar_semantica", "buscar_palabras_clave", "contar_documentos",
                       "comparar_periodos"}, nombres


# ============================================================== 3. centinela de red
class SalidaBloqueada(OSError):
    """Conexión o consulta DNS hacia fuera de la red local."""


@pytest.fixture
def centinela(monkeypatch):
    """Vigila todas las conexiones del proceso. Bloquea y apunta las que van fuera.

    Devuelve {"conexiones": [(host, puerto)], "bloqueadas": [...]}. El código del chatbot
    a veces se traga los errores de red (p. ej. el registro en Logstash), por eso no basta
    con que salte la excepción: al final se mira la lista de bloqueadas.
    """
    vigilado = {"conexiones": [], "bloqueadas": []}
    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex
    getaddrinfo = socket.getaddrinfo

    def revisar(direccion):
        if isinstance(direccion, tuple):          # AF_INET / AF_INET6
            host, puerto = direccion[0], direccion[1]
            vigilado["conexiones"].append((host, puerto))
            if not es_local(host):
                vigilado["bloqueadas"].append(f"conexión a {host}:{puerto}")
                raise SalidaBloqueada(f"conexión bloqueada a {host}:{puerto}")

    def connect_vigilado(self, direccion):
        revisar(direccion)
        return connect(self, direccion)

    def connect_ex_vigilado(self, direccion):
        revisar(direccion)
        return connect_ex(self, direccion)

    def getaddrinfo_vigilado(host, *args, **kwargs):
        nombre = host.decode() if isinstance(host, bytes) else (host or "")
        if nombre and not _es_ip(nombre) and not es_local(nombre):   # las IP las mira connect
            vigilado["bloqueadas"].append(f"DNS de {nombre}")
            raise SalidaBloqueada(f"consulta DNS bloqueada: {nombre}")
        return getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect_vigilado)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex_vigilado)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo_vigilado)
    # Un proxy de la máquina (variables HTTP(S)_PROXY) taparía el destino real: todas las
    # conexiones irían al proxy. Se quitan para ver a dónde intenta ir el código de verdad.
    for variable in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy",
                     "all_proxy"):
        monkeypatch.delenv(variable, raising=False)
    return vigilado


def _es_ip(texto):
    try:
        ipaddress.ip_address(texto.strip("[]"))
        return True
    except ValueError:
        return False


def test_el_centinela_detecta_una_salida(centinela):
    """Control negativo: si el código intentara llamar a un servicio externo, se pillaría."""
    import requests

    with pytest.raises(requests.RequestException):
        requests.post("https://api.openai.com/v1/chat/completions", json={"x": 1}, timeout=2)
    with pytest.raises(requests.RequestException):
        requests.get("http://8.8.8.8/", timeout=2)
    assert centinela["bloqueadas"] == ["DNS de api.openai.com", "conexión a 8.8.8.8:80"]


# --- Datos inventados del alumno (los tiene que borrar el filtro antes de guardar nada)
NOMBRE = "Ane Goikoetxea"
DNI = "12345678Z"
EMAIL = "familia.goikoetxea@example.org"
TELEFONO = "612 345 678"
PERSONALES = (NOMBRE, "Goikoetxea", DNI, EMAIL, TELEFONO)
PREGUNTA = (f"Mi alumna {NOMBRE} (DNI {DNI}, la familia escribe a {EMAIL} o al {TELEFONO}) "
            "tiene dislexia. ¿Qué adaptaciones le hago en los exámenes?")
# --- Texto que solo está en el corpus: puede ir al docente, pero no al registro
CORPUS = "CANARIO-CORPUS-7f3a: dar más tiempo y leer en voz alta los enunciados"


class ServiciosFalsos(BaseHTTPRequestHandler):
    """Ollama, la API de búsqueda y Logstash, todo en un servidor de 127.0.0.1."""
    peticiones = []          # (ruta, cuerpo)
    pasos_agente = 0

    def log_message(self, *args):
        pass

    def _responder(self, datos):
        cuerpo = json.dumps(datos).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def _cuerpo(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        self.peticiones.append((self.path, None))
        ruta = urlsplit(self.path).path
        if ruta == "/estadisticas":
            self._responder({"campo": "tipo_documento", "total_documentos": 3,
                             "total_fragmentos": 30, "grupos": [
                                 {"valor": "guia", "documentos": 3, "fragmentos": 30}]})
        else:
            self._responder({})

    def do_POST(self):
        cuerpo = self._cuerpo()
        self.peticiones.append((self.path, cuerpo))
        if self.path == "/api/chat":
            self._responder(self._ollama(cuerpo))
        elif self.path == "/buscar":
            self._responder({"hay_respuesta": True, "puntuacion_max": 0.99, "umbral": 0.95,
                             "ms": {"total": 5}, "fragmentos": [{
                                 "chunk_id": "guia-dislexia-c0001", "doc_id": "guia-dislexia",
                                 "titulo_documento": "Guía de dislexia", "texto": CORPUS,
                                 "texto_contexto": CORPUS, "tipo_necesidad": "dislexia",
                                 "puntuacion_vector": 0.8, "puntuacion_reranker": 0.99}]})
        else:                                     # Logstash
            self._responder({"ok": True})

    def _ollama(self, cuerpo):
        """El LLM falso repite los datos del alumno, como podría hacer el de verdad."""
        mensaje = {"role": "assistant", "content": ""}
        if cuerpo.get("tools"):                   # el agente eligiendo herramientas
            ServiciosFalsos.pasos_agente += 1
            if ServiciosFalsos.pasos_agente == 1:
                mensaje["tool_calls"] = [{"function": {
                    "name": "buscar_palabras_clave",
                    "arguments": {"consulta": f"adaptaciones dislexia {NOMBRE}"}}}]
        elif "Profesor:" in cuerpo["messages"][-1]["content"]:     # memoria de la conversación
            mensaje["content"] = f"¿Qué adaptaciones necesita {NOMBRE} (DNI {DNI}) por dislexia?"
        else:                                     # redactar la respuesta
            mensaje["content"] = (f"Para {NOMBRE} conviene dar más tiempo [1]. Podéis avisar "
                                  f"a la familia en {EMAIL} o al {TELEFONO}.")
        return {"model": cuerpo.get("model"), "created_at": "2026-12-16T10:00:00Z",
                "message": mensaje, "done": True, "done_reason": "stop"}


@pytest.fixture
def servicios():
    ServiciosFalsos.peticiones = []
    ServiciosFalsos.pasos_agente = 0
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), ServiciosFalsos)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    yield f"http://127.0.0.1:{servidor.server_address[1]}", ServiciosFalsos.peticiones
    servidor.shutdown()
    servidor.server_close()


def _esperar_logstash(peticiones, segundos=5):
    """El registro se manda en un hilo aparte: se espera a que llegue."""
    limite = time.time() + segundos
    while time.time() < limite:
        documentos = [c for r, c in peticiones if r == "/logstash"]
        if documentos:
            return documentos
        time.sleep(0.05)
    return []


def test_una_pregunta_completa_no_sale_de_la_red_local(centinela, servicios, monkeypatch):
    """Pregunta con datos de una alumna -> memoria -> agente -> LLM -> respuesta -> Logstash.
    Se usa la librería real de Ollama y requests: solo el otro lado es falso."""
    import ollama

    from chatbot import agente, asistente

    url, peticiones = servicios
    monkeypatch.setattr(config, "USAR_API", True)
    monkeypatch.setattr(config, "AGENTE", True)
    monkeypatch.setattr(config, "API_URL", url)
    monkeypatch.setattr(config, "API_CLAVE", "clave-de-prueba")
    monkeypatch.setattr(config, "REGISTRO_ELASTIC", True)
    monkeypatch.setattr(config, "LOGSTASH_URL", f"{url}/logstash")
    monkeypatch.setattr(ollama, "chat", ollama.Client(host=url).chat)    # = OLLAMA_HOST
    agente._valores.clear()

    historial = [("¿Qué es la dislexia?", "Es una dificultad específica de lectura [1].")]
    r = asistente.responder(PREGUNTA, historial=historial, sesion_id="sesion-prueba")
    documentos = _esperar_logstash(peticiones)

    # El flujo ha pasado de verdad por todos los servicios (si no, la prueba no vale)
    rutas = [p for p, _ in peticiones]
    assert rutas.count("/api/chat") >= 3, rutas          # memoria + agente + respuesta
    assert "/buscar" in rutas and documentos, rutas
    assert not r["abstencion"] and NOMBRE in r["respuesta"]   # al docente sí se le contesta

    # Ni una conexión fuera de 127.0.0.1
    assert not centinela["bloqueadas"], f"Datos saliendo de la red local: {centinela['bloqueadas']}"
    assert centinela["conexiones"], "el centinela no ha visto ninguna conexión"
    assert {h for h, _ in centinela["conexiones"]} == {"127.0.0.1"}, centinela["conexiones"]

    # Lo que se guarda en ELK va sin datos personales y sin el texto del corpus
    guardado = json.dumps(documentos[0], ensure_ascii=False)
    for dato in PERSONALES + (CORPUS,):
        assert dato not in guardado, f"'{dato}' ha llegado a Logstash: {guardado}"
    assert "[PERSONA]" in documentos[0]["pregunta"] and "[DNI]" in documentos[0]["pregunta"]
    assert "[PERSONA]" in documentos[0]["respuesta"]
    assert documentos[0]["busquedas"], "el agente debería haber hecho más de una búsqueda"


# ============================================================== 4. lo que se guarda en ELK
def test_el_registro_no_guarda_datos_personales_ni_el_corpus():
    from chatbot import registro_elastic

    resultado = {
        "pregunta": PREGUNTA,
        "pregunta_entendida": f"Adaptaciones para {NOMBRE} con dislexia",
        "respuesta": f"A {NOMBRE} le vendrá bien más tiempo [1]. Contacto: {EMAIL}, {TELEFONO}.",
        "busquedas": [PREGUNTA, f"dislexia {NOMBRE}", f"examen {DNI}"],
        "abstencion": False, "tiempo_s": 1.0,
        "traza": [{"herramienta": "buscar_semantica"}],
        "fragmentos": [{"chunk_id": "c1", "doc_id": "d1", "titulo_documento": "Guía",
                        "documento": "https://www.euskadi.eus/guia.pdf", "texto": CORPUS,
                        "texto_contexto": CORPUS, "puntuacion_reranker": 0.99}],
    }
    guardado = json.dumps(registro_elastic._documento(resultado, "s1"), ensure_ascii=False)
    for dato in PERSONALES + (CORPUS,):
        assert dato not in guardado, f"'{dato}' se guardaría en Elasticsearch"


def test_sin_registro_activado_no_se_manda_nada(monkeypatch):
    from chatbot import registro_elastic

    monkeypatch.setattr(config, "REGISTRO_ELASTIC", False)
    monkeypatch.setattr(registro_elastic.requests, "post",
                        lambda *a, **k: pytest.fail("se ha enviado la consulta a Logstash"))
    registro_elastic.registrar({"pregunta": PREGUNTA, "respuesta": "x"})


# ============================================================== 5. lo que devuelve la API
CLAVE_API = "clave-api-de-prueba-9c1e"
CLAVE_ES = "clave-elastic-de-prueba-4d2b"


def _app(buscador):
    sys.path.insert(0, str(RAIZ / "api"))
    from config import Config        # api/config.py
    from main import crear_app

    cfg = Config(es_nodos=("http://127.0.0.1:9200",), es_api_key=CLAVE_ES, es_ca_cert="",
                 es_indice="neae-chunks", api_clave=CLAVE_API, api_origenes=(),
                 reranker_modelo="falso", reranker_umbral=0.9, candidatos=3)
    return crear_app(buscador=buscador, cfg=cfg)


def _error(modulo, mensaje):
    """Excepción que parece venir de la librería `modulo` (elastic, ollama...)."""
    return type("ErrorFalso", (Exception,), {"__module__": modulo})(mensaje)


class BuscadorQueFalla:
    """Elasticsearch caído, con las claves y la ruta del certificado en el mensaje de error."""
    def __init__(self, modulo="elastic_transport"):
        self.modulo = modulo

    def _fallar(self, *a, **k):
        raise _error(self.modulo, f"ApiKey {CLAVE_ES} rechazada en https://192.168.136.232:9200 "
                                  "(/home/g2/certs/http_ca.crt)")

    buscar = necesidades = estadisticas = evolucion = documentos_en_indice = _fallar


@pytest.mark.parametrize("metodo,ruta,cuerpo", [
    ("get", "/salud", None),
    ("post", "/buscar", {"pregunta": "pautas para dislexia"}),
    ("get", "/necesidades", None),
    ("get", "/estadisticas", None),
    ("get", "/evolucion", None),
])
def test_los_errores_no_ensenan_claves_ni_detalles(metodo, ruta, cuerpo):
    from fastapi.testclient import TestClient

    with TestClient(_app(BuscadorQueFalla()), raise_server_exceptions=False) as c:
        r = getattr(c, metodo)(ruta, headers={"X-API-Key": CLAVE_API},
                               **({"json": cuerpo} if cuerpo else {}))
    assert r.status_code == 503
    for secreto in (CLAVE_ES, CLAVE_API, "192.168.136.232", "http_ca.crt", "ApiKey"):
        assert secreto not in r.text, f"{ruta} devuelve '{secreto}' al cliente: {r.text}"


def test_un_error_inesperado_tampoco_ensena_nada():
    from fastapi.testclient import TestClient

    with TestClient(_app(BuscadorQueFalla("otra_libreria")), raise_server_exceptions=False) as c:
        r = c.post("/buscar", json={"pregunta": "pautas para dislexia"},
                   headers={"X-API-Key": CLAVE_API})
    assert r.status_code == 500 and CLAVE_ES not in r.text and "Traceback" not in r.text


def test_preguntar_con_el_llm_caido_no_ensena_nada(monkeypatch):
    from fastapi.testclient import TestClient

    import asistente_api   # api/asistente_api.py (la ruta la añade _app)

    def falla(*a, **k):
        raise _error("ollama._types", f"http://127.0.0.1:11434 no responde ({CLAVE_ES})")

    app = _app(BuscadorQueFalla())
    monkeypatch.setattr(asistente_api, "responder_con_buscador", falla)
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.post("/preguntar", json={"pregunta": PREGUNTA}, headers={"X-API-Key": CLAVE_API})
    assert r.status_code == 503
    assert CLAVE_ES not in r.text and "11434" not in r.text


class BuscadorBien:
    def documentos_en_indice(self):
        return 2863


def test_salud_no_devuelve_claves():
    from fastapi.testclient import TestClient

    with TestClient(_app(BuscadorBien())) as c:
        r = c.get("/salud")
    assert r.status_code == 200
    assert CLAVE_API not in r.text and CLAVE_ES not in r.text


def test_la_pregunta_del_docente_no_se_escribe_en_el_log(monkeypatch, caplog):
    """El log de la API se queda en el servidor, pero tampoco debe guardar datos de alumnos."""
    from fastapi.testclient import TestClient

    import asistente_api

    def responde(buscador, pregunta, tipo_necesidad=None):
        return {"pregunta": pregunta, "respuesta": f"Para {NOMBRE}: más tiempo [1].",
                "abstencion": False, "mejor_nota_reranker": 0.99, "umbral": 0.95,
                "fuentes": [], "estadisticas": [], "traza": [{"herramienta": "buscar_semantica"}],
                "tiempos": {}, "tiempo_s": 0.1}

    app = _app(BuscadorBien())
    monkeypatch.setattr(asistente_api, "responder_con_buscador", responde)
    with caplog.at_level(logging.DEBUG), TestClient(app) as c:
        r = c.post("/preguntar", json={"pregunta": PREGUNTA}, headers={"X-API-Key": CLAVE_API})
    assert r.status_code == 200
    for dato in PERSONALES:
        assert dato not in caplog.text, f"'{dato}' aparece en el log de la API"
