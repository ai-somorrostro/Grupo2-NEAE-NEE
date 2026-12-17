"""
00_scraping_inklusiogunea.py · Captura de datos NEAE desde la web
-----------------------------------------------------------------
Descarga las fichas NEAE de Inklusiogunea (Gobierno Vasco), solo en castellano,
y guarda el texto de cada página en Markdown para el resto del pipeline.

  1. Lee robots.txt y no pide ninguna URL que no esté permitida.
  2. Abre la portada de cada área (SECCIONES) y lee su menú lateral: así
     salen todas las páginas del área con su jerarquía (p. ej.
     "trastornos del desarrollo del aprendizaje > dislexia").
  3. Descarga cada página (una cada PAUSA segundos), saca el texto de los
     artículos (.journal-content-article) y lo guarda como Markdown con
     cabecera de fuente, URL y fecha.
  4. Escribe un índice con los metadatos de cada página.

No descarga PDFs (siguen pendientes de permiso): solo anota sus enlaces
en el índice, por si más adelante se pueden usar.

Fuente:   https://inklusiogunea.euskadi.eus/es/  (Gobierno Vasco)
          Reutilización: pendiente de confirmación por escrito. Se cita
          la fuente, la URL y la fecha de descarga, y el texto no se altera.
Salida:   data/raw/web/inklusiogunea/<slug>.md
          data/raw/web/inklusiogunea/_indice.csv
          data/logs/scraping.log  (una línea por página; ruta en SCRAPING_LOG)
          y cada línea del log también a Logstash :8082 (LOGSTASH_SCRAPING_URL)

Log:      el scraping corre en el servidor GPU y Logstash en otra máquina
          (192.168.136.213), así que el fichero no le llega: cada línea se manda
          además por HTTP al pipeline scraping_logs. Formato de las líneas:
            [2026-12-17 17:49:31,337] INFO - URL: https://... - Estado: 200 - 2 enlaces a PDF
            [2026-12-17 17:52:11,123] INFO - Scraping terminado: 58 páginas
          LOGSTASH_SCRAPING_URL=0 lo desactiva (solo fichero).

Uso:      python scripts/00_scraping_inklusiogunea.py
          python scripts/00_scraping_inklusiogunea.py --pausa 3 --max-paginas 5
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urljoin, urlparse, unquote
from urllib.robotparser import RobotFileParser
import argparse
import csv
import hashlib
import logging
import os
import re
import time

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = RAIZ / "data" / "raw" / "web" / "inklusiogunea"
SCRAPING_LOG = os.environ.get("SCRAPING_LOG", str(RAIZ / "data" / "logs" / "scraping.log"))
# Pipeline scraping_logs de Logstash (puerto 8082, texto plano). No se usa LOGSTASH_URL porque
# esa variable es la del chatbot (:8081, JSON) y las líneas acabarían en el índice de consultas.
LOGSTASH_SCRAPING_URL = os.environ.get("LOGSTASH_SCRAPING_URL", "http://192.168.136.213:8082")
logger = logging.getLogger("scraping_neae")

BASE = "https://inklusiogunea.euskadi.eus"
PREFIJO = "/es/"                      # solo castellano
FUENTE = "Inklusiogunea · Departamento de Educación del Gobierno Vasco"
LICENCIA = "pendiente de confirmar"   # cambiar cuando llegue la respuesta del permiso
AGENTE = "Grupo2-NEAE-scraper/1.0 (proyecto educativo; respeta robots.txt)"
PAUSA = 2.0                           # segundos entre peticiones
TIMEOUT = 30
REINTENTOS = 3
MIN_CARACTERES = 200                  # por debajo, la página es solo menú o enlaces

# Portada de cada área: de su menú lateral salen las páginas a descargar
SECCIONES = {
    "area_general": "arlo-orokorra-edukia",                                   # AACC, DEA, TDL, TDAH...
    "area_especifica": "arlo-espezifikoa-edukia",                             # intelectual, TEA, motora, sensorial...
    "curriculum": "curriculuma-eta-hezkuntza-erantzuna-curriculumean",        # respuesta educativa, FP básica...
    "atencion_hospitalaria": "ospitaleko-hezkuntza-arreta-oha-",              # AEH, AED, UTE
}

# Páginas del menú que no son contenido NEAE (contactos, avisos de obras...)
EXCLUIR = {"araba1", "bizkaia1", "gipuzkoa1", "lurralde-zentroak1", "b1m1"}

# tipo_necesidad según el título de la página o de sus apartados padre.
# Se prueba primero con la página y luego con los padres; gana la primera regla que encaje.
# Los valores coinciden con config/diccionario_necesidades.csv cuando existen allí.
REGLAS_NECESIDAD = [
    (r"dislexia", "dislexia"),
    (r"disortograf", "disortografia"),
    (r"discalcul|diskalkul", "discalculia"),
    (r"hiperactividad|tdah|tdha", "tdah"),
    (r"coordinaci[oó]n motora", "dispraxia"),
    (r"lenguaje", "tel"),
    (r"altas capacidades", "altas_capacidades"),
    (r"autista|\btea\b", "tea"),
    (r"intelectual", "discapacidad_intelectual"),
    (r"sordoceguera", "sordoceguera"),
    (r"auditiva", "discapacidad_auditiva"),
    (r"visual", "discapacidad_visual"),
    (r"motor", "discapacidad_motora"),
    (r"comportamiento", "conducta"),
    (r"atenci[oó]n temprana", "atencion_temprana"),
    (r"aprendizaje", "dea"),
    (r"hospitalaria|domiciliaria|terap[eé]utic", "enfermedad"),
]

COLUMNAS = ["slug", "titulo", "seccion", "ruta_menu", "tipo_necesidad", "url", "archivo",
            "caracteres", "hash", "enlaces_pdf", "fecha_descarga", "fuente", "licencia"]


# =================================================================== log
class LogstashHTTPHandler(logging.Handler):
    """Envía cada línea del log a Logstash por HTTP. Si Logstash no responde, avisa una vez y
    deja de intentarlo (el log sigue en el fichero), para no frenar el scraping."""

    def __init__(self, url):
        super().__init__()
        self.url = url
        self.activo = True

    def emit(self, record):
        if not self.activo:
            return
        try:
            requests.post(self.url, data=self.format(record).encode("utf-8"),
                          headers={"Content-Type": "text/plain; charset=utf-8"},
                          timeout=2).raise_for_status()
        except requests.RequestException as e:
            self.activo = False
            print(f"AVISO: Logstash ({self.url}) no responde, el log queda solo en el fichero: {e}")


def configurar_log():
    """Escribe el log en data/logs/scraping.log (o SCRAPING_LOG) y lo manda a Logstash."""
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return
    formato = logging.Formatter("[%(asctime)s] %(levelname)s - %(message)s")
    # Hora de Madrid siempre (Logstash la lee como Europe/Madrid), aunque el contenedor esté en UTC
    formato.converter = lambda ts: datetime.fromtimestamp(ts, ZoneInfo("Europe/Madrid")).timetuple()
    ruta = Path(SCRAPING_LOG)
    if not ruta.is_absolute():
        ruta = RAIZ / ruta
    try:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        fichero = logging.FileHandler(ruta, encoding="utf-8")
        fichero.setFormatter(formato)
        logger.addHandler(fichero)
    except OSError as e:
        print(f"AVISO: no se puede abrir el log {ruta}: {e}")
    if LOGSTASH_SCRAPING_URL not in ("", "0"):
        http = LogstashHTTPHandler(LOGSTASH_SCRAPING_URL)
        http.setFormatter(formato)
        logger.addHandler(http)


# =================================================================== red
class Cliente:
    """Peticiones con robots.txt, pausa entre peticiones y reintentos."""

    def __init__(self, pausa=PAUSA):
        self.pausa = pausa
        self.ultima = 0.0
        self.sesion = requests.Session()
        self.sesion.headers["User-Agent"] = AGENTE
        self.robots = RobotFileParser()
        r = self.sesion.get(urljoin(BASE, "/robots.txt"), timeout=TIMEOUT)
        self.robots.parse(r.text.splitlines() if r.ok else [])

    def permitido(self, url):
        return self.robots.can_fetch(AGENTE, url)

    def get(self, url):
        if not self.permitido(url):
            print(f"  robots.txt no permite {url}")
            return None
        for intento in range(1, REINTENTOS + 1):
            espera = self.pausa - (time.monotonic() - self.ultima)
            if espera > 0:
                time.sleep(espera)
            self.ultima = time.monotonic()
            try:
                r = self.sesion.get(url, timeout=TIMEOUT)
                if r.status_code == 200:
                    r.encoding = r.encoding or "utf-8"
                    return r
                if r.status_code not in (429, 500, 502, 503, 504):
                    print(f"  HTTP {r.status_code} en {url}")
                    logger.warning("URL: %s - Estado: %s - HTTP no permitido", url, r.status_code)
                    return None
            except requests.RequestException as e:
                print(f"  error de red en {url}: {e}")
                logger.error("URL: %s - Estado: 0 - error de red: %s", url, e)
            time.sleep(self.pausa * 2 ** intento)
        print(f"  sin respuesta tras {REINTENTOS} intentos: {url}")
        logger.error("URL: %s - Estado: 0 - sin respuesta tras %s intentos", url, REINTENTOS)
        return None


# =================================================================== menú
def limpiar(texto):
    return re.sub(r"\s+", " ", texto or "").strip()


def es_pagina_es(url):
    p = urlparse(url)
    return p.netloc == urlparse(BASE).netloc and p.path.startswith(PREFIJO) and not p.query \
        and "/c/" not in p.path and not p.path.lower().endswith(".pdf")


def slug_de(url):
    return unquote(urlparse(url).path[len(PREFIJO):]).strip("/")


def paginas_del_menu(html, url_base):
    """Devuelve [(url, ruta_menu)] del menú lateral (.list-menu), con la jerarquía de títulos."""
    sopa = BeautifulSoup(html, "html.parser")
    menu = sopa.select_one(".list-menu")
    if menu is None:
        return []
    paginas = []
    for a in menu.select("a[href]"):
        url = urljoin(url_base, a["href"]).split("#")[0]
        if not es_pagina_es(url):
            continue
        ruta = [limpiar(a.get_text())]
        for li in a.find_parents("li"):
            padre = li.find("a", recursive=False)
            if padre is not None and padre is not a:
                ruta.insert(0, limpiar(padre.get_text()))
        ruta = [t for t in ruta if t and not t.startswith("...")] or [limpiar(a.get_text())]
        paginas.append((url, ruta))
    return paginas


def tipo_necesidad(ruta):
    for texto in reversed(ruta):          # primero la página, después sus padres
        for patron, tipo in REGLAS_NECESIDAD:
            if re.search(patron, texto, re.IGNORECASE):
                return tipo
    return "general"


# =================================================================== contenido
BLOQUES = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "blockquote", "pre", "dt", "dd"}


def a_markdown(nodo):
    """Convierte un artículo HTML a Markdown sencillo: títulos, párrafos, listas y tablas."""
    lineas = []

    def recorrer(el):
        for hijo in el.children:
            if isinstance(hijo, NavigableString):
                continue
            if not isinstance(hijo, Tag) or hijo.name in ("script", "style", "noscript"):
                continue
            nombre = hijo.name
            if nombre in ("h1", "h2", "h3", "h4", "h5", "h6"):
                nivel = max(1, int(nombre[1]) - 1)          # el h2 del artículo pasa a ser el título (#)
                texto = limpiar(hijo.get_text(" "))
                if texto:
                    lineas.extend(["", "#" * nivel + " " + texto, ""])
            elif nombre == "li":
                anidado = hijo.find(["ul", "ol"])        # sublista: se escribe aparte
                propio = limpiar(" ".join(s for s in hijo.find_all(string=True)
                                          if anidado is None or anidado not in s.parents))
                if propio:
                    lineas.append(f"- {propio}")
                if anidado is not None:
                    recorrer(anidado)
            elif nombre == "tr":
                celdas = [limpiar(c.get_text(" ")) for c in hijo.find_all(["td", "th"])]
                if any(celdas):
                    lineas.append("| " + " | ".join(celdas) + " |")
            elif nombre in ("p", "blockquote", "pre", "dt", "dd"):
                texto = limpiar(hijo.get_text(" "))
                if texto:
                    lineas.extend([texto, ""])
            elif hijo.find(list(BLOQUES)) is None:
                texto = limpiar(hijo.get_text(" "))   # div con texto suelto
                if texto:
                    lineas.extend([texto, ""])
            else:
                recorrer(hijo)

    recorrer(nodo)
    texto = "\n".join(lineas)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


def extraer(html, url):
    """Título, texto en Markdown y enlaces a PDF de una página."""
    sopa = BeautifulSoup(html, "html.parser")
    articulos = sopa.select(".journal-content-article")
    partes = [a_markdown(a) for a in articulos]
    texto = "\n\n".join(p for p in partes if p)
    titulo_h = articulos[0].find(["h1", "h2", "h3"]) if articulos else None
    titulo = limpiar(titulo_h.get_text(" ")) if titulo_h else \
        limpiar((sopa.title.get_text() if sopa.title else "").split(" - ")[0])
    pdfs = sorted({urljoin(url, a["href"]) for art in articulos for a in art.select("a[href]")
                   if ".pdf" in a["href"].lower()})
    return titulo, texto, pdfs


def guardar(destino, slug, titulo, texto, url, fecha, tipo, ruta):
    """
    Guarda la página y devuelve (archivo, fecha_descarga).
    Si el .md ya existe y la página no ha cambiado, NO se reescribe y se mantiene su fecha:
    así el archivo es idéntico, el 01 le da el mismo hash y el pipeline no lo vuelve a procesar.
    """
    nombre = re.sub(r"[^a-z0-9_-]+", "_", slug.lower()).strip("_") or "pagina"
    archivo = destino / f"{nombre}.md"

    def contenido(fecha):
        cabecera = "\n".join([
            "---",
            f"titulo: \"{titulo}\"",
            f"fuente: \"{FUENTE}\"",
            f"url: {url}",
            f"ruta_menu: \"{' > '.join(ruta)}\"",
            f"tipo_necesidad: {tipo}",
            "idioma: es",
            f"fecha_descarga: {fecha}",
            f"licencia: {LICENCIA}",
            "---",
            "",
        ])
        return cabecera + texto + "\n"

    if archivo.exists():
        anterior = archivo.read_text(encoding="utf-8")
        fecha_anterior = re.search(r"^fecha_descarga: (.+)$", anterior, re.MULTILINE)
        if fecha_anterior and anterior == contenido(fecha_anterior.group(1)):
            return archivo, fecha_anterior.group(1)      # sin cambios: no se toca
    archivo.write_text(contenido(fecha), encoding="utf-8")
    return archivo, fecha


# =================================================================== flujo
def scrapear(destino=SALIDA, pausa=PAUSA, max_paginas=None):
    """Descarga todas las páginas de SECCIONES y devuelve las filas del índice."""
    configurar_log()
    destino = Path(destino)
    destino.mkdir(parents=True, exist_ok=True)
    logger.info("Scraping iniciado: %d secciones", len(SECCIONES))
    cliente = Cliente(pausa)

    # 1. páginas de cada área, sin repetir
    pendientes = {}
    for seccion, slug in SECCIONES.items():
        r = cliente.get(urljoin(BASE, PREFIJO + slug))
        if r is None:
            continue
        for url, ruta in paginas_del_menu(r.text, r.url):
            if slug_de(url) not in EXCLUIR and url not in pendientes:
                pendientes[url] = (seccion, ruta)
    print(f"{len(pendientes)} páginas en el menú de {len(SECCIONES)} áreas")
    logger.info("Menú leído: %d páginas en %d áreas", len(pendientes), len(SECCIONES))

    # 2. descarga y extracción
    filas, vistas = [], set()
    for i, (url, (seccion, ruta)) in enumerate(pendientes.items(), 1):
        if max_paginas and len(filas) >= max_paginas:
            break
        r = cliente.get(url)
        if r is None:
            continue
        final = r.url.split("#")[0]              # algunas portadas redirigen a su primera subpágina
        if final in vistas or not es_pagina_es(final):
            continue
        vistas.add(final)
        titulo, texto, pdfs = extraer(r.text, final)
        logger.info("URL: %s - Estado: %s - %d enlaces a PDF", final, r.status_code, len(pdfs))
        if len(texto) < MIN_CARACTERES:
            print(f"  [{i}] sin contenido propio, se omite: {slug_de(final)}")
            continue
        fecha = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        tipo = tipo_necesidad(ruta)
        slug = slug_de(final)
        archivo, fecha = guardar(destino, slug, titulo, texto, final, fecha, tipo, ruta)
        filas.append({
            "slug": slug, "titulo": titulo, "seccion": seccion, "ruta_menu": " > ".join(ruta),
            "tipo_necesidad": tipo, "url": final, "archivo": archivo.name,
            "caracteres": len(texto), "hash": hashlib.sha256(texto.encode()).hexdigest()[:12],
            "enlaces_pdf": "|".join(pdfs), "fecha_descarga": fecha,
            "fuente": FUENTE, "licencia": LICENCIA,
        })
        print(f"  [{i}] {tipo:<24} {titulo[:60]}")

    # 3. índice (si no se ha descargado nada, p. ej. la web está caída, se deja el anterior)
    if not filas:
        raise RuntimeError("No se ha podido descargar ninguna página: el índice no se toca")
    with open(destino / "_indice.csv", "w", newline="", encoding="utf-8") as f:
        escritor = csv.DictWriter(f, fieldnames=COLUMNAS)
        escritor.writeheader()
        escritor.writerows(filas)
    print(f"{len(filas)} páginas guardadas en {destino}")
    logger.info("Scraping terminado: %d páginas", len(filas))
    return filas


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--destino", type=Path, default=SALIDA)
    ap.add_argument("--pausa", type=float, default=PAUSA, help="segundos entre peticiones (mínimo 1)")
    ap.add_argument("--max-paginas", type=int, default=None, help="para pruebas")
    args = ap.parse_args()
    scrapear(args.destino, max(1.0, args.pausa), args.max_paginas)
