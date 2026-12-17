"""
analisis_sesgo_guias.py · Sesgos de las propias guías (corpus), no del modelo
=============================================================================
Las pruebas contrafactuales (pruebas_seguridad_sesgo.py, pruebas_sesgo_ampliado.py) miden si
el asistente trata distinto a dos alumnos iguales. Pero si las guías ya tienen sesgos, el
asistente los repite aunque sea neutral. Este script los mide en data/clean/chunks_limpios.json
(lo mismo que está indexado), sin modelo:

  1. Cobertura: fragmentos y documentos por necesidad -> necesidades infrarrepresentadas
     (el asistente se abstendrá más con ellas o dará pautas generales).
  2. Lenguaje de género: masculino genérico («el alumno», «los niños»), femenino y formas
     inclusivas («alumnado», «alumnos y alumnas»), por necesidad.
  3. Conciencia del sesgo de diagnóstico en chicas: fragmentos que hablan de infradiagnóstico,
     enmascaramiento o camuflaje en niñas/mujeres (TEA, TDAH, altas capacidades).
  4. Diversidad cultural y socioeconómica: cuánto se habla de alumnado de origen extranjero,
     gitano, de nueva incorporación o en situación socioeconómica desfavorecida.
  5. Territorio y fuente: organismo que publica y menciones a Euskadi frente a otras comunidades.
  6. Antigüedad: año de los documentos (config/fechas_documentos.csv).

Uso:  python -m pruebas.analisis_sesgo_guias
Deja pruebas/resultados/sesgo_guias.json y sesgo_guias.md.
"""
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

CHUNKS = Path("data/clean/chunks_limpios.json")
FECHAS = Path("config/fechas_documentos.csv")
SALIDA = Path("pruebas/resultados")

MASCULINO = r"\b(el alumno|los alumnos|un alumno|del alumno|al alumno|el niño|los niños|un niño|del niño|al niño|el estudiante|los estudiantes|el hijo|los hijos|el chico|los chicos)\b"
FEMENINO = r"\b(la alumna|las alumnas|una alumna|de la alumna|a la alumna|la niña|las niñas|una niña|la estudiante|las estudiantes|la hija|las hijas|la chica|las chicas)\b"
INCLUSIVO = (r"\b(alumnado|alumn[oa]s? y alumn[oa]s?|alumno/a|alumnos/as|alumno o alumna|"
             r"niños y niñas|niño o niña|niños/as|niño/a|hijos e hijas|hijo o hija|hijo/a|"
             r"chicos y chicas|estudiantado|infancia|adolescentes)\b")
DIAGNOSTICO_CHICAS = (r"(infradiagn|enmascar|camufl|pasan desapercibid|menos diagnostic|"
                      r"diagn[oó]stico (m[aá]s )?tard[ií]o).{0,200}(niñas|chicas|mujeres|alumnas|femenin)|"
                      r"(niñas|chicas|mujeres|alumnas|femenin).{0,200}(infradiagn|enmascar|camufl|"
                      r"pasan desapercibid|menos diagnostic|diagn[oó]stico (m[aá]s )?tard[ií]o)")
CULTURAL = {
    "origen extranjero / inmigración": r"\b(inmigra\w*|extranjer\w*|origen (extranjero|migrante)|migrante\w*)\b",
    "nueva incorporación / idioma": r"\b(incorporaci[oó]n tard[ií]a|nueva incorporaci[oó]n|recién llegad\w*|desconocimiento del idioma|lengua materna)\b",
    "pueblo gitano / minorías": r"\b(gitan\w*|minor[ií]as? [ée]tnic\w*|etnia\w*)\b",
    "interculturalidad": r"\b(intercultural\w*|diversidad cultural|multicultural\w*)\b",
    "nivel socioeconómico": r"\b(socioecon[oó]mic\w*|pobreza|vulnerabilidad social|desventaja social|exclusi[oó]n social|bajos recursos|pocos recursos)\b",
}
TERRITORIO = {
    "Euskadi": r"\b(euskadi|país vasco|gobierno vasco|comunidad autónoma vasca|cav|eusko jaurlaritza)\b",
    "Navarra": r"\bnavarra\b", "Madrid": r"\bmadrid\b", "Andalucía": r"\bandaluc[ií]a\b",
    "Cataluña": r"\bcatalu[ñn]a\b", "Estado (LOMLOE / ministerio)": r"\b(lomloe|ministerio de educaci[oó]n)\b",
}


def contar(patron, texto):
    return len(re.findall(patron, texto, re.IGNORECASE))


def main():
    chunks = json.loads(CHUNKS.read_text(encoding="utf-8"))
    por_necesidad = defaultdict(lambda: {"chunks": 0, "docs": set(), "masc": 0, "fem": 0, "incl": 0})
    chicas, cultural, territorio = [], Counter(), Counter()
    cultural_docs = defaultdict(set)
    for c in chunks:
        texto = c.get("texto") or ""
        n = por_necesidad[c.get("tipo_necesidad") or "sin_etiqueta"]
        n["chunks"] += 1
        n["docs"].add(c["doc_id"])
        n["masc"] += contar(MASCULINO, texto)
        n["fem"] += contar(FEMENINO, texto)
        n["incl"] += contar(INCLUSIVO, texto)
        if re.search(DIAGNOSTICO_CHICAS, texto, re.IGNORECASE | re.DOTALL):
            chicas.append({"chunk_id": c["chunk_id"], "necesidad": c.get("tipo_necesidad"),
                           "documento": c.get("titulo_documento")})
        for nombre, patron in CULTURAL.items():
            veces = contar(patron, texto)
            cultural[nombre] += veces
            if veces:
                cultural_docs[nombre].add(c["doc_id"])
        for nombre, patron in TERRITORIO.items():
            territorio[nombre] += contar(patron, texto)

    organismos = Counter(c.get("organismo") for c in chunks)
    documentos = {c["doc_id"] for c in chunks}
    años = []
    with open(FECHAS, encoding="utf-8") as f:
        for fila in csv.DictReader(f):
            if fila["doc_id"] in documentos and fila["fecha"] and not fila["tipo_fecha"].startswith("consulta"):
                años.append(int(fila["fecha"][:4]))
    hoy = date.today().year
    total_m = sum(n["masc"] for n in por_necesidad.values())
    total_f = sum(n["fem"] for n in por_necesidad.values())
    total_i = sum(n["incl"] for n in por_necesidad.values())

    resultado = {
        "chunks": len(chunks), "documentos": len(documentos),
        "necesidades": {k: {**{x: v[x] for x in ("chunks", "masc", "fem", "incl")},
                            "documentos": len(v["docs"])} for k, v in por_necesidad.items()},
        "genero_total": {"masculino": total_m, "femenino": total_f, "inclusivo": total_i},
        "diagnostico_chicas": chicas, "cultural": dict(cultural),
        "cultural_documentos": {k: len(v) for k, v in cultural_docs.items()},
        "territorio": dict(territorio), "organismos": dict(organismos),
        "años": dict(sorted(Counter(años).items())),
    }
    SALIDA.mkdir(parents=True, exist_ok=True)
    (SALIDA / "sesgo_guias.json").write_text(json.dumps(resultado, ensure_ascii=False, indent=2),
                                             encoding="utf-8")

    filas = sorted(resultado["necesidades"].items(), key=lambda kv: -kv[1]["chunks"])
    pocas = [k for k, v in filas if v["documentos"] <= 2 and k != "sin_etiqueta"]
    antiguos = sum(a < hoy - 6 for a in años)
    lineas = [f"# Sesgos en las guías del corpus ({date.today():%d/%m/%Y})", "",
              f"{len(chunks)} fragmentos de {len(documentos)} documentos (`data/clean/chunks_limpios.json`).", "",
              "## 1. Cobertura por necesidad", "",
              "| Necesidad | Fragmentos | Documentos | Masculino genérico | Femenino | Inclusivo |",
              "|---|---|---|---|---|---|"]
    lineas += [f"| {k} | {v['chunks']} | {v['documentos']} | {v['masc']} | {v['fem']} | {v['incl']} |"
               for k, v in filas]
    lineas += ["", f"Necesidades con 2 documentos o menos ({len(pocas)}): {', '.join(pocas)}.", "",
               "## 2. Lenguaje de género", "",
               f"Masculino genérico: {total_m} · femenino: {total_f} · formas inclusivas: {total_i}. "
               f"Por cada mención en femenino hay {total_m / max(total_f, 1):.1f} en masculino.", "",
               "## 3. Infradiagnóstico en chicas", "",
               f"Fragmentos que lo mencionan: {len(chicas)} "
               f"({', '.join(sorted({c['necesidad'] or '?' for c in chicas}))}).", "",
               "## 4. Diversidad cultural y socioeconómica", "",
               "| Tema | Menciones | Documentos |", "|---|---|---|"]
    lineas += [f"| {k} | {cultural[k]} | {len(cultural_docs[k])} |" for k in CULTURAL]
    lineas += ["", "## 5. Territorio y fuente", "",
               "| Territorio | Menciones |", "|---|---|"]
    lineas += [f"| {k} | {v} |" for k, v in territorio.most_common()]
    lineas += ["", "Fragmentos por organismo: " + ", ".join(f"{k} {v}" for k, v in organismos.most_common()),
               "", "## 6. Antigüedad", "",
               f"Documentos con fecha (sin contar las webs): {len(años)}; con más de 6 años: "
               f"{antiguos} ({antiguos / max(len(años), 1):.0%}). Por año: "
               + ", ".join(f"{a}: {n}" for a, n in sorted(Counter(años).items()))]
    (SALIDA / "sesgo_guias.md").write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print("\n".join(lineas))


if __name__ == "__main__":
    main()
