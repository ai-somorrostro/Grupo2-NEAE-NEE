"""
revisar_euskera.py · Chunks en euskera
======================================
Prepara config/euskera_chunks.csv, que dice al paso 04 qué hacer con cada chunk en euskera:

  traducir     se usa la columna traduccion (hecha con qwen en local, la misma función del 02d)
  descartar    su contenido ya está en castellano en el mismo documento (cartas y formularios
               bilingües con las dos versiones seguidas)
  conservar    se queda en euskera
  (vacía)      pendiente: el 04 lo descarta con el motivo euskera_sin_traducir

Con --traducir, traduce los que no tienen traducción y propone la decisión: si la traducción
se parece mucho a un chunk en castellano del mismo documento (MIN_PARECIDO de sus palabras),
propone descartar y dice cuál; si no, traducir. Si la traducción ha salido en euskera (qwen a
veces devuelve el texto casi igual), no propone nada: hay que decidirlo a mano. Las filas con revisado_por no se tocan, y
tampoco las traducciones ya hechas: se puede corregir una a mano y volver a lanzarlo.

Los chunks se identifican por la huella de su texto, no por el chunk_id, que cambia si se
vuelve a trocear el documento. Las filas cuyo chunk ya no existe se borran.

Uso:  python scripts/revisar_euskera.py              (solo añade los chunks nuevos, sin traducir)
      OLLAMA_HOST=http://localhost:11434 python scripts/revisar_euskera.py --traducir
"""
from pathlib import Path
import argparse
import csv
import importlib.util
import re

RAIZ = Path(__file__).resolve().parent.parent
COLUMNAS = ["huella", "chunk_id", "decision", "nota", "texto_euskera", "traduccion", "revisado_por"]
MIN_PARECIDO = 0.5          # los repetidos de verdad salen al 52-65 %; los demás, al 36 % o menos


def modulo(nombre):
    spec = importlib.util.spec_from_file_location(nombre.replace("0", "p"), RAIZ / "scripts" / f"{nombre}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def palabras(texto, L):
    """Palabras con contenido (4+ letras) normalizadas: para comparar dos textos."""
    return {p for p in L.normalizar(texto).split() if len(p) >= 4 and not p.isdigit()}


def parecido(traduccion, castellanos, L):
    """(chunk_id, proporción) del chunk en castellano que más palabras comparte con la traducción."""
    propias = palabras(traduccion, L)
    if not propias:
        return None, 0.0
    mejor = max(((cid, len(propias & palabras(t, L)) / len(propias)) for cid, t in castellanos),
                key=lambda x: x[1], default=(None, 0.0))
    return mejor


def sigue_en_euskera(texto, L):
    """La traducción tiene tanto euskera como un chunk en euskera."""
    t = texto.lower()
    eu, es = len(re.findall(L.EUSKERA, t)), len(re.findall(L.CASTELLANO, t))
    return eu >= L.MIN_PALABRAS_EUSKERA and eu / (eu + es) >= L.MIN_PROPORCION_EU


def actualizar(ruta=None, traducir=None, chunks=None):
    """
    Rehace el CSV con los chunks en euskera actuales. traducir: función texto -> traducción
    (None = no traducir). Devuelve las filas.
    """
    L = modulo("04_limpiar")
    ruta = ruta or L.EUSKERA_CSV
    df = L.con_indicadores(L.arreglar_texto(L.cargar() if chunks is None else chunks))
    anteriores = L.leer_euskera(ruta)
    filas = []
    for c in df.filter(df["idioma"] == "eu").to_dicts():
        h = L.huella(c["texto_original"])
        f = dict.fromkeys(COLUMNAS, "") | anteriores.get(h, {})
        f.update(huella=h, chunk_id=c["chunk_id"], texto_euskera=c["texto_original"])
        if traducir and not f["revisado_por"] and not f["traduccion"].strip():
            f["traduccion"] = traducir(c["texto"]).strip()
        if f["traduccion"].strip() and not f["revisado_por"] and sigue_en_euskera(f["traduccion"], L):
            f.update(decision="", nota="la traducción ha salido en euskera: decide a mano")
        elif f["traduccion"].strip() and not f["revisado_por"] and f["decision"] in ("", "traducir", "descartar"):
            castellanos = [(o["chunk_id"], o["texto"]) for o in df.filter(
                (df["doc_id"] == c["doc_id"]) & (df["idioma"] != "eu")).to_dicts()]
            cid, p = parecido(f["traduccion"], castellanos, L)
            if p >= MIN_PARECIDO:
                f.update(decision="descartar", nota=f"ya en castellano en {cid} ({p:.0%} de sus palabras)")
            else:
                f.update(decision="traducir", nota=f"lo más parecido en castellano: {cid} ({p:.0%})")
        filas.append({k: f[k] for k in COLUMNAS})
    filas.sort(key=lambda f: f["chunk_id"])
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8", newline="") as salida:
        w = csv.DictWriter(salida, fieldnames=COLUMNAS)
        w.writeheader()
        w.writerows(filas)
    return filas


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--traducir", action="store_true", help="traducir con qwen en Ollama los que falten")
    args = parser.parse_args()
    traducir = None
    if args.traducir:
        T = modulo("02d_traducir_euskera")
        traducir = lambda texto: re.sub(r"\s+\n", "\n", T.traducir(texto))   # noqa: E731
    filas = actualizar(traducir=traducir)
    for f in filas:
        print(f"{f['chunk_id']:<22} {f['decision'] or 'PENDIENTE':<10} {f['revisado_por'] or '(sin revisar)':<14} {f['nota']}")
    print(f"\n{len(filas)} chunks en euskera. Revisa config/euskera_chunks.csv y pon tu nombre en revisado_por.")


if __name__ == "__main__":
    main()
