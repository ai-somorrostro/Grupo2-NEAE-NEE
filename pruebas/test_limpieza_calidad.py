"""
Pruebas del idioma de los chunks y del informe de calidad (paso 04 y revisar_euskera.py).
No necesitan Ollama: la traducción se sustituye por una función de prueba.

  pytest pruebas/test_limpieza_calidad.py -q
"""
from pathlib import Path
import csv
import importlib.util

import polars as pl
import pytest

RAIZ = Path(__file__).resolve().parent.parent


def modulo(nombre):
    spec = importlib.util.spec_from_file_location(f"m_{nombre}", RAIZ / "scripts" / f"{nombre}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


L = modulo("04_limpiar")
R = modulo("revisar_euskera")

CASTELLANO = ("Estimada familia: el Departamento de Educación ha puesto en marcha un protocolo "
              "para identificar al alumnado de altas capacidades en Primaria y Secundaria.")
EUSKERA = ("Familia agurgarria: Hezkuntza Sailak adimen gaitasun handiko ikasleak identifikatzeko "
           "protokolo bat abian jarri du eta ikastetxe guztietan egin behar da, Lehen Hezkuntzan eta "
           "Bigarren Hezkuntzan ere bai.")
SOLO_EUSKERA = ("Atal honetan ikaslearen ikaskuntza eta parte-hartzea oztopatu duten oztopoak baloratu "
                "behar dira, bai eta eskola eta irakasle taldearen laguntzak ere.")
MIXTO = ("Deskriba itzazu ikasteko estiloaren alderdi esanguratsuak eta ikaslearen behar berezien ezaugarriak | "
         "Describe algunos aspectos relevantes de su estilo de aprendizaje: persistencia, esfuerzo")
URL = ("Más información en http://www.hezkuntza.ejgv.euskadi.eus/contenidos/eta-ikastetxe-hezkuntza-"
       "irakasle-gela-bat/ sobre el programa.")


def chunks(*textos, doc_id="d1"):
    return pl.DataFrame([{
        "chunk_id": f"{doc_id}-c{i:04d}", "doc_id": doc_id, "documento": "doc.pdf", "titulo_documento": "Doc",
        "url": None, "origen": "texto", "ruta_conversion": "docling", "secciones": "Carta", "paginas": [1],
        "texto": t, "texto_original": t, "imagen": None, "modo_imagen": None,
    } for i, t in enumerate(textos)])


def traduccion_falsa(texto):
    return {EUSKERA: CASTELLANO, SOLO_EUSKERA: "En este apartado se valoran las barreras que han "
            "dificultado el aprendizaje y la participación del alumno, y los apoyos del equipo docente."}[texto]


# =================================================================== idioma
def test_idioma_de_cada_chunk():
    d = L.con_indicadores(chunks(CASTELLANO, EUSKERA, MIXTO, URL))
    assert d["idioma"].to_list() == ["es", "eu", "mixto", "es"]   # la web no cuenta como euskera


def test_sin_revisar_se_descarta_con_su_motivo_y_los_mixtos_se_quedan():
    d = L.marcar_descartes(chunks(CASTELLANO, EUSKERA, MIXTO), euskera={})
    assert d["motivo_descarte"].to_list() == [None, "euskera_sin_traducir", None]


def test_decisiones_del_csv():
    df = chunks(CASTELLANO, EUSKERA, SOLO_EUSKERA)
    decisiones = {L.huella(EUSKERA): {"decision": "descartar", "traduccion": CASTELLANO},
                  L.huella(SOLO_EUSKERA): {"decision": "traducir", "traduccion": "Texto traducido."}}
    d = L.marcar_descartes(df, euskera=decisiones)
    assert d["motivo_descarte"].to_list() == [None, "ya_en_castellano", None]
    assert d["texto"][2] == "Texto traducido." and d["traducido"].to_list() == [False, False, True]
    assert d["texto_original"][2] == SOLO_EUSKERA            # el original se guarda


def test_la_huella_no_depende_del_chunk_id_ni_de_espacios():
    assert L.huella("Familia  agurgarria:\n") == L.huella("familia agurgarria")


def test_una_traduccion_no_se_deshace_aunque_se_pase_de_tokens():
    df = pl.DataFrame([{"chunk_id": "a", "secciones": "", "texto": "traducción larga", "texto_original": "eu",
                        "chunks_unidos": ["a"], "traducido": True}])
    assert L.deshacer_si_se_pasa(df, lambda t: 9999)["texto"][0] == "traducción larga"


def test_csv_con_decision_mala(tmp_path):
    ruta = tmp_path / "e.csv"
    ruta.write_text("huella,chunk_id,decision,nota,texto_euskera,traduccion,revisado_por\n"
                    "abc,d1-c0001,traducir,,eu,,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="d1-c0001"):
        L.leer_euskera(ruta)


# =================================================================== revisar_euskera.py
def test_propone_descartar_lo_que_ya_esta_en_castellano_y_traducir_lo_demas(tmp_path):
    ruta = tmp_path / "e.csv"
    filas = R.actualizar(ruta, traduccion_falsa, chunks(CASTELLANO, EUSKERA, SOLO_EUSKERA))
    assert [(f["chunk_id"], f["decision"]) for f in filas] == [("d1-c0001", "descartar"), ("d1-c0002", "traducir")]
    assert "d1-c0000" in filas[0]["nota"]
    d = L.marcar_descartes(chunks(CASTELLANO, EUSKERA, SOLO_EUSKERA), euskera=L.leer_euskera(ruta))
    assert d["motivo_descarte"].to_list() == [None, "ya_en_castellano", None]


def test_no_toca_lo_revisado_ni_vuelve_a_traducir(tmp_path):
    ruta = tmp_path / "e.csv"
    filas = R.actualizar(ruta, traduccion_falsa, chunks(CASTELLANO, EUSKERA, SOLO_EUSKERA))
    filas[0].update(decision="conservar", revisado_por="Ane")          # revisado a mano
    filas[1]["traduccion"] = filas[1]["traduccion"].replace("dificultado", "obstaculizado")  # corregido
    with open(ruta, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=R.COLUMNAS)
        w.writeheader()
        w.writerows(filas)
    llamadas = []
    filas = R.actualizar(ruta, lambda t: llamadas.append(t) or "otra", chunks(CASTELLANO, EUSKERA, SOLO_EUSKERA))
    assert llamadas == []
    assert (filas[0]["decision"], filas[0]["revisado_por"]) == ("conservar", "Ane")
    assert "obstaculizado" in filas[1]["traduccion"] and filas[1]["decision"] == "traducir"


def test_borra_las_filas_de_chunks_que_ya_no_existen(tmp_path):
    ruta = tmp_path / "e.csv"
    R.actualizar(ruta, traduccion_falsa, chunks(CASTELLANO, EUSKERA, SOLO_EUSKERA))
    filas = R.actualizar(ruta, None, chunks(CASTELLANO, SOLO_EUSKERA))
    assert [f["chunk_id"] for f in filas] == ["d1-c0001"] and filas[0]["decision"] == "traducir"


# =================================================================== informe de calidad
def final(n, necesidad="tdah", doc="d1"):
    return pl.DataFrame({"chunk_id": [f"{doc}-{i}" for i in range(n)], "doc_id": [doc] * n,
                         "n_tokens": list(range(40, 40 + n)), "tipo_necesidad": [necesidad] * n,
                         "organismo": ["gobierno_vasco"] * n, "idioma": ["es"] * n, "traducido": [False] * n})


def descartados(n, motivo="vacio", idioma="es", doc="d1"):
    return pl.DataFrame({"doc_id": [doc] * n, "motivo_descarte": [motivo] * n, "idioma": [idioma] * n},
                        schema={"doc_id": pl.String, "motivo_descarte": pl.String, "idioma": pl.String})


def test_informe_sin_avisos_si_nada_cambia():
    inventario = pl.DataFrame({"doc_id": ["d1", "d2"], "decision": ["incluir", "incluir"]})
    i = L.informe_calidad(final(90), descartados(10), inventario)
    assert i["pct_descartado"] == 10 and i["documentos_sin_chunks"] == ["d2"] and i["por_necesidad"] == {"tdah": 90}
    assert L.informe_calidad(final(90), descartados(10), inventario, anterior=i)["avisos"] == []
    assert "Calidad del dataset" in L.informe_markdown(i)


def test_informe_avisa_de_los_cambios_bruscos():
    anterior = L.informe_calidad(pl.concat([final(90), final(10, "dislexia", "d2")]), descartados(5))
    ahora = L.informe_calidad(final(60), descartados(30), pl.DataFrame({"doc_id": ["d1", "d2"]}), anterior)
    texto = " | ".join(ahora["avisos"])
    assert "se descarta el 33.33 %" in texto and "hay 60 chunks" in texto
    assert "necesidades que se han quedado sin chunks: dislexia" in texto
    assert "documentos que se han quedado sin chunks: d2" in texto


def test_informe_avisa_de_euskera_pendiente_y_de_documentos_enteros_en_euskera():
    i = L.informe_calidad(final(2, doc="d1"), pl.concat([descartados(1, "euskera_sin_traducir", "eu", "d1"),
                                                          descartados(5, "euskera_sin_traducir", "eu", "d9")]))
    assert any("6 chunks en euskera sin traducir" in a for a in i["avisos"])
    assert any("d9 está casi entero en euskera" in a for a in i["avisos"])
    assert not any("d1 está" in a for a in i["avisos"])


def test_si_la_traduccion_sale_en_euskera_no_propone_nada(tmp_path):
    filas = R.actualizar(tmp_path / "e.csv", lambda texto: texto, chunks(CASTELLANO, SOLO_EUSKERA))
    assert filas[0]["decision"] == "" and "decide a mano" in filas[0]["nota"]
    d = L.marcar_descartes(chunks(CASTELLANO, SOLO_EUSKERA), euskera=L.leer_euskera(tmp_path / "e.csv"))
    assert d["motivo_descarte"].to_list() == [None, "euskera_sin_traducir"]
