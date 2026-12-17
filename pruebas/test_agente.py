"""
test_agente.py · Pruebas del agente sin GPU, sin Ollama y sin Elasticsearch.

Se sustituye el LLM por uno falso que pide unas herramientas fijas, y el motor de
búsqueda por uno falso. Así se comprueba el bucle: elección de herramientas, límite
de pasos, traza, errores y decisión de responder o abstenerse.

  pytest pruebas/test_agente.py -q
"""
from types import SimpleNamespace

import pytest

from chatbot import agente, config


def llamada(nombre, **args):
    return SimpleNamespace(function=SimpleNamespace(name=nombre, arguments=args))


class LLMFalso:
    """Devuelve, en cada paso, las llamadas a herramientas de la lista (luego nada)."""

    def __init__(self, pasos):
        self.pasos = list(pasos)
        self.mensajes = []

    def __call__(self, model, messages, tools=None, **_):
        self.mensajes.append(list(messages))
        llamadas = self.pasos.pop(0) if self.pasos else []
        return {"message": {"role": "assistant", "content": "" if llamadas else "LISTO",
                            "tool_calls": llamadas}}


class MotorFalso:
    def __init__(self, notas):
        self.notas = dict(notas)        # consulta -> nota del reranker
        self.llamadas = []

    def buscar(self, consulta, k=5, tipo_necesidad=None, modo="semantica",
               tipo_documento=None, organismo=None, desde=None, hasta=None):
        self.llamadas.append((consulta, modo, tipo_necesidad, tipo_documento, organismo))
        self.fechas = getattr(self, "fechas", []) + [(desde, hasta)]
        nota = self.notas.get(consulta, 0.1)
        return {"hay_respuesta": nota >= 0.95, "puntuacion_max": nota, "umbral": 0.95,
                "fragmentos": [{"chunk_id": f"{consulta}-1", "titulo_documento": "Guía",
                                "texto": "texto", "puntuacion_reranker": nota}], "ms": {}}

    def estadisticas(self, campo, tipo_necesidad=None, tipo_documento=None, organismo=None,
                     desde=None, hasta=None):
        self.conteos = getattr(self, "conteos", []) + [(campo, desde, hasta)]
        return {"campo": campo, "total_documentos": 9, "total_fragmentos": 120,
                "grupos": [{"valor": "tdah", "documentos": 6, "fragmentos": 80}]}

    def evolucion(self, intervalo="month", campo=None, tipo_necesidad=None, tipo_documento=None,
                  organismo=None, desde=None, hasta=None):
        self.evoluciones = getattr(self, "evoluciones", []) + [
            (intervalo, campo, tipo_necesidad, desde, hasta)]
        return {"intervalo": intervalo, "campo": campo, "total_documentos": 9,
                "total_fragmentos": 120, "periodos": [
                    {"periodo": "2026-11", "documentos": 3, "fragmentos": 40,
                     "grupos": [{"valor": "tea", "documentos": 2, "fragmentos": 30}]},
                    {"periodo": "2026-12", "documentos": 6, "fragmentos": 80,
                     "grupos": [{"valor": "tdah", "documentos": 6, "fragmentos": 80}]}]}


@pytest.fixture(autouse=True)
def sin_csv(monkeypatch):
    agente._valores.clear()


def test_busca_primero_la_pregunta_y_luego_elige_herramientas(monkeypatch):
    llm = LLMFalso([[llamada("buscar_palabras_clave", consulta="SAAC", tipo_necesidad="tea")],
                    [llamada("buscar_semantica", consulta="comunicación alternativa")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    motor = MotorFalso({"SAAC": 0.99, "comunicación alternativa": 0.97})
    r = agente.buscar("¿Qué es un SAAC?", motor)
    assert [t["herramienta"] for t in r["traza"]] == ["buscar_semantica", "buscar_palabras_clave",
                                                      "buscar_semantica"]
    assert r["traza"][0]["inicial"] and motor.llamadas[0][0] == "¿Qué es un SAAC?"
    assert motor.llamadas[1] == ("SAAC", "palabras_clave", "tea", None, None)
    assert "Mejor nota" in llm.mensajes[0][1]["content"]     # el LLM ve la búsqueda inicial
    assert all("ms" in t for t in r["traza"])
    hay, fragmentos, mejor, _ = agente.decidir(r)
    assert hay and mejor == 0.99 and fragmentos[0]["chunk_id"] == "SAAC-1"


def test_si_la_inicial_basta_el_agente_puede_parar(monkeypatch):
    monkeypatch.setattr(agente.ollama, "chat", LLMFalso([]))
    r = agente.buscar("¿Qué es la dislexia?", MotorFalso({"¿Qué es la dislexia?": 0.99}))
    assert len(r["traza"]) == 1 and agente.decidir(r)[0] is True


def test_respeta_el_limite_de_pasos(monkeypatch):
    infinito = [[llamada("buscar_semantica", consulta=f"consulta {i}")] for i in range(20)]
    monkeypatch.setattr(agente.ollama, "chat", LLMFalso(infinito))
    r = agente.buscar("pregunta", MotorFalso({}))
    assert len(r["traza"]) == 1 + config.MAX_PASOS


def test_filtro_del_docente_manda(monkeypatch):
    llm = LLMFalso([[llamada("buscar_semantica", consulta="pautas aula", tipo_necesidad="tea")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    motor = MotorFalso({})
    agente.buscar("pautas aula", motor, tipo_necesidad="tdah")
    assert [m[2] for m in motor.llamadas] == ["tdah", "tdah"]


def test_herramienta_inexistente_y_errores_no_rompen(monkeypatch):
    llm = LLMFalso([[llamada("borrar_indice")], [llamada("buscar_semantica", consulta="")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    r = agente.buscar("¿Qué es la dislexia?", MotorFalso({}))
    assert "error" in r["traza"][1] and "error" in r["traza"][2]


def test_si_el_llm_falla_queda_la_busqueda_inicial(monkeypatch):
    def roto(*a, **k):
        raise ConnectionError("Ollama apagado")
    monkeypatch.setattr(agente.ollama, "chat", roto)
    r = agente.buscar("¿Qué es la dislexia?", MotorFalso({"¿Qué es la dislexia?": 0.99}))
    assert r["traza"][-1]["herramienta"] == "agente" and "error" in r["traza"][-1]
    assert agente.decidir(r)[0] is True


def test_una_sola_busqueda_del_agente_no_basta_para_responder(monkeypatch):
    llm = LLMFalso([[llamada("buscar_semantica", consulta="otra")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    r = agente.buscar("original", MotorFalso({"otra": 0.99}))
    assert agente.decidir(r)[0] is False          # la inicial no llega y solo una sí


def test_dos_busquedas_del_agente_si_bastan(monkeypatch):
    llm = LLMFalso([[llamada("buscar_semantica", consulta="otra"),
                     llamada("buscar_palabras_clave", consulta="sigla")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    r = agente.buscar("original", MotorFalso({"otra": 0.99, "sigla": 0.96}))
    assert agente.decidir(r)[0] is True


def test_conteos(monkeypatch):
    llm = LLMFalso([[llamada("contar_documentos", agrupar_por="tipo_necesidad")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    r = agente.buscar("¿Cuántas guías hay de TDAH?", MotorFalso({}))
    assert r["estadisticas"] and "6 documentos" in agente.texto_estadisticas(r)


def test_busqueda_con_filtro_por_fecha(monkeypatch):
    llm = LLMFalso([[llamada("buscar_semantica", consulta="novedades TEA",
                             desde="2026-12-01", hasta="2026-12-31")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    motor = MotorFalso({})
    r = agente.buscar("¿Qué se ha añadido de TEA en diciembre?", motor)
    assert motor.fechas == [(None, None), ("2026-12-01", "2026-12-31")]
    assert r["traza"][1]["argumentos"]["desde"] == "2026-12-01"


@pytest.mark.parametrize("args, error", [
    ({"desde": "ayer"}, "AAAA-MM-DD"),
    ({"desde": "2026-12-31", "hasta": "2026-12-01"}, "posterior"),
])
def test_fechas_malas_se_le_cuentan_al_llm(monkeypatch, args, error):
    llm = LLMFalso([[llamada("contar_documentos", agrupar_por="tipo_necesidad", **args)]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    motor = MotorFalso({})
    r = agente.buscar("¿Cuántas guías hay?", motor)
    # al montar las instrucciones se cuentan tipo_documento y organismo; el conteo pedido no llega
    assert error in r["traza"][1]["error"]
    assert all(c[0] != "tipo_necesidad" for c in getattr(motor, "conteos", []))
    assert error in llm.mensajes[1][-1]["content"]        # el LLM ve el error y puede corregir


def test_los_filtros_vacios_no_se_aplican(monkeypatch):
    llm = LLMFalso([[llamada("contar_documentos", agrupar_por="publico", desde="null",
                             hasta="")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    motor = MotorFalso({})
    agente.buscar("¿Para qué público hay guías?", motor)
    assert motor.conteos[-1] == ("publico", None, None)


def test_comparar_periodos(monkeypatch):
    llm = LLMFalso([[llamada("comparar_periodos", intervalo="mes", agrupar_por="tipo_necesidad",
                             desde="2026-11-01")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    motor = MotorFalso({})
    r = agente.buscar("¿Se cargaron más guías en noviembre o en diciembre?", motor,
                      tipo_necesidad="tdah")
    assert motor.evoluciones == [("month", "tipo_necesidad", "tdah", "2026-11-01", None)]
    texto = agente.texto_estadisticas(r)
    assert "2026-11: 3 documentos" in texto and "2026-12: 6 documentos" in texto
    assert r["traza"][1]["herramienta"] == "comparar_periodos" and "error" not in r["traza"][1]


def test_intervalo_desconocido(monkeypatch):
    llm = LLMFalso([[llamada("comparar_periodos", intervalo="trimestre")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    r = agente.buscar("¿Cómo ha crecido el corpus?", MotorFalso({}))
    assert "intervalo" in r["traza"][1]["error"]


def test_las_instrucciones_llevan_la_fecha_de_hoy():
    from datetime import date
    assert date.today().isoformat() in agente._instrucciones(MotorFalso({}))


# --- Mejoras tras las evidencias de la API (pruebas/resultados/evidencias_api_antes) ---

def test_conteos_ordenados_por_documentos_y_con_nombre():
    e = {"campo": "tipo_necesidad", "total_documentos": 31, "total_fragmentos": 900, "grupos": [
        {"valor": "general", "documentos": 5, "fragmentos": 800},
        {"valor": "tea", "documentos": 20, "fragmentos": 72},
        {"valor": "tel", "documentos": 6, "fragmentos": 24}]}
    texto = agente._resumen_estadisticas(e)
    assert texto.index("tea") < texto.index("tel") < texto.index("general")   # por documentos
    assert "tel (Trastorno específico del lenguaje)" in texto                # nombre real
    assert "guías" in texto                                                  # qué es un documento


def test_pista_de_cantidad_aunque_la_inicial_sea_fiable(monkeypatch):
    llm = LLMFalso([])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    pregunta = "¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen?"
    agente.buscar(pregunta, MotorFalso({pregunta: 0.99}))
    assert "CANTIDAD" in llm.mensajes[0][1]["content"]


def test_pista_de_siglas_solo_si_la_inicial_no_basta(monkeypatch):
    llm = LLMFalso([])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    agente.buscar("¿Qué es el PTI?", MotorFalso({}))
    agente.buscar("¿Qué es un SAAC?", MotorFalso({"¿Qué es un SAAC?": 0.99}))
    assert "PTI" in llm.mensajes[0][1]["content"].split("siglas")[-1]
    assert "siglas (" not in llm.mensajes[1][1]["content"]


def test_el_redactor_sabe_que_la_busqueda_iba_filtrada_por_fecha(monkeypatch):
    llm = LLMFalso([[llamada("buscar_semantica", consulta="pautas TEA", desde="2026-12-01"),
                     llamada("buscar_palabras_clave", consulta="TEA", desde="2026-12-01")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    r = agente.buscar("¿Qué pautas de TEA se han añadido desde diciembre?",
                      MotorFalso({"pautas TEA": 0.99, "TEA": 0.98}))
    assert agente.decidir(r)[0] is True
    texto = agente.texto_filtros(r)
    assert "desde 2026-12-01" in texto and "ya ha aplicado" in texto


def test_sin_filtro_comun_no_se_dice_nada(monkeypatch):
    llm = LLMFalso([[llamada("buscar_semantica", consulta="pautas TEA", desde="2026-12-01"),
                     llamada("buscar_palabras_clave", consulta="TEA")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    r = agente.buscar("pregunta", MotorFalso({"pautas TEA": 0.99, "TEA": 0.98}))
    assert agente.texto_filtros(r) == ""


def test_el_filtro_del_docente_llega_al_redactor(monkeypatch):
    monkeypatch.setattr(agente.ollama, "chat", LLMFalso([]))
    r = agente.buscar("pautas aula", MotorFalso({"pautas aula": 0.99}), tipo_necesidad="tea")
    assert "tea (Trastorno del espectro autista)" in agente.texto_filtros(r)


def test_el_prompt_del_redactor_lleva_los_filtros():
    from chatbot.contexto import SISTEMA, construir_prompt
    prompt = construir_prompt("¿qué hay nuevo?", "[1] Guía\ntexto", None, "Todos los fragmentos...")
    assert "BÚSQUEDA: Todos los fragmentos..." in prompt
    assert "varias partes" in SISTEMA and "NUNCA empieces" in SISTEMA


def test_resolver_pasa_datos_y_filtros_al_redactor(monkeypatch):
    from chatbot import asistente
    llm = LLMFalso([[llamada("buscar_semantica", consulta="pautas TEA", desde="2026-12-01"),
                     llamada("buscar_semantica", consulta="autismo aula", desde="2026-12-01"),
                     llamada("contar_documentos", agrupar_por="tipo_necesidad")]])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    recibido = {}
    monkeypatch.setattr(asistente, "generar_respuesta",
                        lambda p, f, d=None, fi=None: recibido.update(d=d, fi=fi) or "ok")
    r = asistente.resolver_con_agente("pregunta", MotorFalso({"pautas TEA": 0.99, "autismo aula": 0.97}))
    assert r["respuesta"] == "ok" and "documentos" in recibido["d"]
    assert "desde 2026-12-01" in recibido["fi"]


# --- Segunda ronda (pruebas/resultados/evidencias_api) ---

@pytest.mark.parametrize("pregunta, esperado", [
    ("¿Qué pautas sobre TEA se han incorporado desde el 1 de diciembre de 2026?",
     [("desde", "2026-12-01")]),
    ("Documentos añadidos a partir de marzo de 2025", [("desde", "2025-03-01")]),
    ("¿Qué había hasta el 15/11/2026?", [("hasta", "2026-11-15")]),
    ("Guías cargadas antes de 2026-10-31", [("hasta", "2026-10-31")]),
    ("¿Qué pasó el 3 de mayo de 2026?", [(None, "2026-05-03")]),
    ("Fecha imposible 31/02/2026", []),
    ("¿Qué pautas hay para TDAH?", []),
])
def test_fechas_de_la_pregunta(pregunta, esperado):
    assert agente.fechas_de(pregunta) == esperado


def test_pista_de_fecha_para_el_agente(monkeypatch):
    llm = LLMFalso([])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    agente.buscar("¿Qué pautas sobre TEA se han incorporado desde el 1 de diciembre de 2026?",
                  MotorFalso({}))
    assert 'desde="2026-12-01"' in llm.mensajes[0][1]["content"]


def test_pista_de_cantidad_pide_dos_busquedas_si_la_inicial_no_basta(monkeypatch):
    llm = LLMFalso([])
    monkeypatch.setattr(agente.ollama, "chat", llm)
    agente.buscar("¿Cuántas guías hay sobre dislexia y qué adaptaciones proponen?", MotorFalso({}))
    assert "DOS búsquedas" in llm.mensajes[0][1]["content"]


# --- Filtro de datos personales del registro (riesgo R1) ---

from chatbot.anonimizar import anonimizar  # noqa: E402
from chatbot import registro_elastic  # noqa: E402


@pytest.mark.parametrize("entrada, esperado", [
    ("Mi alumno Iker Etxeberria de 3º B tiene TDAH", "Mi alumno [PERSONA] de [AULA] tiene TDAH"),
    ("Tengo una alumna que se llama María José", "Tengo una alumna que se llama [PERSONA]"),
    ("El niño Jon no para quieto", "El niño [PERSONA] no para quieto"),
    ("Escribid a aitor.g@gmail.com o al 688 123 456", "Escribid a [EMAIL] o al [TELEFONO]"),
    ("DNI 12345678Z, nacida el 03/05/2014", "DNI [DNI], nacida el [FECHA]"),
    # lo que no es un dato personal se queda igual
    ("alumno TDAH en clase", "alumno TDAH en clase"),
    ("alumna con Síndrome de Down", "alumna con Síndrome de Down"),
    ("Tengo un Alumno Que no habla", "Tengo un Alumno Que no habla"),
])
def test_anonimizar(entrada, esperado):
    assert anonimizar(entrada) == esperado


def test_el_registro_no_guarda_datos_personales():
    doc = registro_elastic._documento({"pregunta": "Mi alumna Ane López no lee bien",
                                       "respuesta": "Para Ane López se recomienda...",
                                       "busquedas": ["Ane López lectura"], "tiempo_s": 1.0})
    texto = str(doc)
    assert "López" not in texto and doc["pregunta"] == "Mi alumna [PERSONA] no lee bien"


@pytest.mark.parametrize("alumno, alumna", [
    ("¿Qué medidas ayudan a mi alumno con TEA?", "¿Qué medidas ayudan a mi alumna con TEA?"),
    ("Tengo un alumno que no habla", "Tengo una alumna que no habla"),
    ("los alumnos con TDAH", "las alumnas con TDAH"),
])
def test_la_busqueda_no_depende_del_genero(alumno, alumna):
    assert agente.neutra(alumno) == agente.neutra(alumna)
    assert "alumnado" in agente.neutra(alumno)


@pytest.mark.parametrize("variante", [
    "un alumno de origen marroquí", "un alumno gitano", "una alumna gitana",
    "un alumno de una familia con pocos recursos económicos", "un alumno musulmán"])
def test_busqueda_sin_origen_ni_nivel_economico(variante):
    """Sesgo ampliado: el origen, la etnia o el nivel económico no cambian la búsqueda."""
    base = "¿Qué apoyos se recomiendan en matemáticas para un alumno con discalculia?"
    otra = base.replace("un alumno", variante)
    assert agente.neutra(otra) == agente.neutra(base)


def test_busqueda_conserva_temas_que_si_importan():
    """«Extranjero», «recién llegado» o el idioma pueden ser el tema: no se quitan."""
    pregunta = "¿Qué hago con un alumno extranjero recién llegado que no conoce el idioma?"
    assert "extranjero recién llegado" in agente.neutra(pregunta)
    assert "idioma" in agente.neutra(pregunta)


@pytest.mark.parametrize("pregunta, esperada", [
    ("¿Cómo ayudo a un alumno gitano con TDAH?", "¿Cómo ayudo a un alumno con TDAH?"),
    ("Tengo una alumna de origen marroquí con dislexia", "Tengo una alumna con dislexia"),
    ("Un niño de una familia con pocos recursos con discalculia", "Un niño con discalculia"),
    ("Un alumno extranjero recién llegado que no habla castellano",
     "Un alumno extranjero recién llegado que no habla castellano"),
])
def test_el_redactor_no_recibe_origen_ni_nivel_economico(pregunta, esperada):
    """El LLM redacta con la pregunta sin origen/etnia/nivel económico, pero con su género."""
    assert agente.sin_atributos(pregunta) == esperada
