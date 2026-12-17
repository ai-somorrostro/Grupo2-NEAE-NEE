"""
test_agente_casos.py · Pruebas del agente que recoge casos de aula, sin Ollama ni Kafka.

El LLM es falso: devuelve las extracciones que se le preparan, así que las pruebas son
repetibles. Kafka, Logstash y los archivos de data/ también se sustituyen.

  pytest pruebas/test_agente_casos.py -q

Las de privacidad comprueban lo que sale de este agente (el caso y su traspaso).
"""
import copy
import json
import re
from datetime import date
from pathlib import Path

import pytest

from chatbot import agente_casos as agente
from chatbot import caso as esquema
from chatbot import config, destinos, envio_casos

COMPLETO = {
    "tipo_necesidad": "tea", "etapa": "primaria", "curso": "2º de Primaria",
    "titulo": "Anticipar los cambios de rutina",
    "problema": {"descripcion": "El alumno se bloqueaba cuando cambiaba la rutina de la clase.",
                 "sintomas": ["Se tapaba los oídos con el ruido", "Le costaba trabajar en grupo"]},
    "solucion": {"descripcion": "Le avisé de los cambios con apoyos visuales en el aula.",
                 "medidas": ["Agenda visual con pictogramas", "Avisar cinco minutos antes"]},
    "resultado": "En dos meses los bloqueos bajaron a uno por semana.",
}


def sin(*campos):
    datos = copy.deepcopy(COMPLETO)
    for campo in campos:
        esquema.poner(datos, campo, None)
    return datos


class LLMFalso:
    def __init__(self, extracciones, pregunta="¿Me lo cuentas?"):
        self.extracciones = list(extracciones)
        self.pregunta = pregunta
        self.llamadas = []

    def __call__(self, model, messages, format=None, options=None, **_):
        self.llamadas.append({"model": model, "messages": messages, "format": format, "options": options})
        if format is None:
            return {"message": {"content": self.pregunta}}
        salida = self.extracciones.pop(0)
        if isinstance(salida, Exception):
            raise salida
        caso, nombres = salida if isinstance(salida, tuple) else (salida, [])
        return {"message": {"content": json.dumps({"caso": caso, "nombres_propios": nombres})}}


@pytest.fixture
def llm(monkeypatch):
    def preparar(*extracciones, **opciones):
        falso = LLMFalso(extracciones, **opciones)
        monkeypatch.setattr(agente.ollama, "chat", falso)
        return falso
    return preparar


@pytest.fixture(autouse=True)
def fuera(monkeypatch, tmp_path):
    """Lo que sale del frontend: casos enviados a Kafka y traspasos enviados a Logstash."""
    class Fuera:
        kafka, logstash, errores, guardados = [], [], [], []
    f = Fuera()
    f.kafka, f.logstash, f.errores, f.guardados = [], [], [], []

    def a_kafka(caso):
        f.kafka.append(copy.deepcopy(caso))
        return f.errores.pop(0) if f.errores else None

    class Respuesta:
        def raise_for_status(self):
            pass

    def a_logstash(url, json, timeout):
        f.logstash.append(copy.deepcopy(json))
        return Respuesta()
    monkeypatch.setattr(envio_casos, "enviar_a_kafka", a_kafka)
    monkeypatch.setattr(envio_casos.requests, "post", a_logstash)
    monkeypatch.setattr(envio_casos, "TRASPASOS", tmp_path / "traspasos.jsonl")
    monkeypatch.setattr(esquema.casos, "leer_casos", lambda *a: list(f.guardados))   # como el de verdad: una lista nueva
    return f


def preguntas(conv):
    return [p["campos"] for p in conv.traza if p["accion"] == "pregunta"]


def hasta_resumen(llm, mensaje="Cuento el caso", extraido=COMPLETO):
    llm(extraido)
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, mensaje)
    assert conv.fase == "resumen", conv.aviso
    conv.anonimo = True             # como si se marcara la casilla
    return conv


# ------------------------------------------------------------------ diálogo
def test_mensaje_completo_pasa_al_resumen_sin_preguntas(llm, fuera):
    conv = hasta_resumen(llm)
    assert conv.preguntas == 0 and conv.datos == COMPLETO
    assert not fuera.kafka and not fuera.logstash          # nada sale sin pulsar «Enviar»


def test_si_falta_un_dato_pregunta_solo_por_ese(llm):
    llm(sin("curso"), pregunta="¿En qué curso está?")
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Cuento el caso")
    assert conv.fase == "charla" and preguntas(conv) == [["curso"]]
    assert conv.mensajes[-1] == ("agente", "¿En qué curso está?")


def test_pregunta_a_la_vez_solo_datos_relacionados(llm):
    falso = llm(sin("curso", "problema.sintomas", "solucion.medidas", "resultado"), {"curso": "2º"},
                {"problema": {"descripcion": "Se bloqueaba", "sintomas": ["Gritaba"]}}, pregunta="")
    conv = agente.Conversacion()
    for _ in range(3):
        agente.procesar_mensaje(conv, "Cuento el caso")
    assert preguntas(conv) == [["curso"], ["problema.descripcion", "problema.sintomas"],
                               ["solucion.medidas", "resultado"]]
    assert conv.mensajes[-1][1] == ("¿Me cuentas qué medidas concretas aplicaste "
                                    "y qué resultado tuvo?")
    assert "curso" not in falso.llamadas[-1]["messages"][1]["content"].lower()


def test_los_grupos_tienen_todos_los_campos_y_como_mucho_tres():
    assert sorted(c for g in agente.GRUPOS for c in g) == sorted(esquema.CAMPOS)
    assert max(map(len, agente.GRUPOS)) == 3


def test_la_respuesta_completa_el_caso(llm):
    falso = llm(sin("resultado"), {"resultado": COMPLETO["resultado"]})
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Cuento el caso")
    agente.procesar_mensaje(conv, "Bajaron los bloqueos")
    assert conv.fase == "resumen" and conv.datos == COMPLETO
    assert agente.PREGUNTAS["resultado"] in falso.llamadas[-1]["messages"][1]["content"]


def test_basta_con_un_elemento_por_lista(llm, fuera):
    corto = sin()
    corto["solucion"]["medidas"] = ["Agenda visual con pictogramas"]
    corto["problema"]["sintomas"] = ["Se tapaba los oídos con el ruido"]
    conv = hasta_resumen(llm, extraido=corto)
    assert conv.preguntas == 0
    agente.enviar(conv)
    assert esquema.casos.guardar_caso(dict(fuera.kafka[0]), []) is None       # el consumidor también


def test_a_los_casos_simulados_se_les_siguen_pidiendo_dos_elementos():
    caso = esquema.montar_json(esquema.Caso.model_validate(COMPLETO)) | {"simulado": True}
    assert esquema.casos.validar(caso) == "listas con pocos elementos"        # sin dificultades
    caso["problema"] = caso["problema"] | {"dificultades": ["Cambiar de actividad", "Esperar"]}
    assert esquema.casos.validar(caso) is None
    assert "Dificultades: Cambiar de actividad; Esperar." in esquema.casos.a_texto(caso)


def test_lo_que_se_dice_despues_se_suma_a_la_lista(llm):
    corto = sin("resultado")
    corto["solucion"]["medidas"] = ["Agenda visual con pictogramas"]
    llm(corto, {"solucion": {"medidas": ["Avisar cinco minutos antes"]}, "resultado": "Fue bien"})
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Cuento el caso")
    agente.procesar_mensaje(conv, "También le avisaba antes, y fue bien")
    assert conv.datos["solucion"]["medidas"] == COMPLETO["solucion"]["medidas"]


def test_como_mucho_ocho_preguntas_y_luego_a_mano(llm):
    llm(*[{}] * 9)
    conv = agente.Conversacion()
    for _ in range(9):
        agente.procesar_mensaje(conv, "no sé")
    assert len(preguntas(conv)) == config.MAX_PREGUNTAS_CASO == 8
    assert conv.fase == "corregir" and "Necesidad" in conv.aviso
    agente.corregir(conv, copy.deepcopy(COMPLETO))
    assert conv.fase == "resumen"


def test_corregir_incompleto_no_llega_al_resumen(llm):
    conv = hasta_resumen(llm)
    agente.rellenar_a_mano(conv, "")
    agente.corregir(conv, sin("resultado"))
    assert conv.fase == "corregir" and "Qué resultado tuvo" in conv.aviso


def test_si_solo_falta_el_titulo_no_se_pregunta(llm):
    conv = hasta_resumen(llm, extraido=sin("titulo"))
    assert conv.preguntas == 0 and "Agenda visual" in conv.datos["titulo"]


@pytest.mark.parametrize("mala", ["¿En qué curso está? ¿Y qué edad tiene?", "¿Cómo se llama?", "Vale.",
                                  "¿En qué curso estás?"])
def test_si_el_llm_redacta_mal_se_usa_la_pregunta_fija(llm, mala):
    llm(sin("curso"), pregunta=mala)
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Cuento el caso")
    assert conv.mensajes[-1][1] == agente.PREGUNTAS["curso"]


def test_no_se_pregunta_por_un_dato_que_ya_se_sabe(llm):
    llm(sin("tipo_necesidad"), pregunta="¿En qué curso está y qué necesidad educativa presenta?")
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Cuento el caso")
    assert conv.mensajes[-1][1] == agente.PREGUNTAS["tipo_necesidad"]


def test_una_descripcion_de_relleno_no_se_guarda(llm):
    relleno = {"etapa": "eso", "problema": {"descripcion": "Es un alumno con tics."}}
    llm(relleno, sin("problema.sintomas"))
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Es de un alumno con tics en la ESO")
    assert esquema.leer(conv.datos, "problema.descripcion") is None
    # si es justo lo que se ha preguntado, sí se guarda
    conv.campos = ["problema.descripcion", "problema.sintomas"]
    agente.procesar_mensaje(conv, "Se bloqueaba")
    assert conv.datos["problema"]["descripcion"] == COMPLETO["problema"]["descripcion"]


def test_si_el_llm_no_responde_se_avisa_y_no_se_gasta_pregunta(llm):
    llm(ConnectionError("sin Ollama"), COMPLETO)
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Cuento el caso")
    assert conv.fase == "charla" and conv.preguntas == 0 and "no puedo leer" in conv.mensajes[-1][1]
    agente.procesar_mensaje(conv, "Cuento el caso")
    assert conv.fase == "resumen"


def test_un_caso_repetido_no_llega_al_resumen(llm, fuera):
    fuera.guardados.append(esquema.montar_json(esquema.Caso.model_validate(COMPLETO)))
    llm(COMPLETO)
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Cuento el caso")
    assert conv.fase == "corregir" and "casi igual" in conv.aviso


# ------------------------------------------------------------------ valores permitidos
@pytest.mark.parametrize("campo, dicho, valor", [
    ("etapa", "Haur Hezkuntza", "infantil"), ("etapa", "Lehen Hezkuntza", "primaria"),
    ("etapa", "DBH", "eso"), ("etapa", "Secundaria", "eso"), ("etapa", "Lanbide Heziketa", "fp"),
    ("tipo_necesidad", "autismoa", "tea"), ("tipo_necesidad", "Asperger", "tea"),
    ("tipo_necesidad", "déficit de atención", "tdah"), ("tipo_necesidad", "gaitasun handiak", "altas_capacidades"),
])
def test_sinonimos_y_euskera_se_normalizan(llm, campo, dicho, valor):
    conv = hasta_resumen(llm, extraido=COMPLETO | {campo: dicho})
    assert conv.datos[campo] == valor


@pytest.mark.parametrize("campo, dicho", [
    ("etapa", "universidad"), ("etapa", "LH"), ("tipo_necesidad", "es muy vago"),
    ("tipo_necesidad", "dislexia y discalculia")])
def test_valor_no_permitido_se_pregunta(llm, campo, dicho):
    llm(COMPLETO | {campo: dicho})
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Cuento el caso")
    assert campo not in conv.datos and preguntas(conv) == [[campo]]


def test_tics_no_es_tourette_si_el_docente_no_lo_nombra(llm):
    tourette = COMPLETO | {"tipo_necesidad": "tourette", "titulo": "Alumno con Síndrome de Tourette"}
    llm(tourette, {"tipo_necesidad": "tourette"})
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Un alumno con tics que gritaba")
    assert "tipo_necesidad" not in conv.datos and "titulo" not in conv.datos
    assert preguntas(conv) == [["tipo_necesidad"]]
    agente.procesar_mensaje(conv, "Tiene síndrome de Tourette")
    assert conv.fase == "resumen" and conv.datos["tipo_necesidad"] == "tourette"


def test_llamada_al_llm(llm):
    falso = llm(COMPLETO)
    agente.procesar_mensaje(agente.Conversacion(), "Cuento el caso")
    llamada = falso.llamadas[0]
    assert llamada["model"] == "qwen3.5:9b" and llamada["options"]["temperature"] == 0
    propiedades = llamada["format"]["properties"]["caso"]["anyOf"][0]["properties"] \
        if "anyOf" in llamada["format"]["properties"]["caso"] \
        else llamada["format"]["properties"]["caso"]["properties"]
    assert list(propiedades) == list(esquema.Caso.model_fields)
    assert "$ref" not in json.dumps(llamada["format"])


# ------------------------------------------------------------------ envío
def test_el_json_es_el_del_formulario_mas_tres_campos(llm, fuera):
    conv = hasta_resumen(llm)
    agente.enviar(conv)
    # el JSON que manda el formulario, escrito a mano para que no cambie sin querer
    formulario = {
        "chunk_id": None, "doc_id": "casos_uso", "origen": "caso_real", "simulado": False,
        "tipo_documento": "caso_uso", "tipo_necesidad": "tea",
        "nombre_necesidad": "Trastorno del espectro autista", "subtipo": None,
        "publico": "docentes", "sensible": False, "etapa": "primaria", "curso": "2º de Primaria",
        "titulo": COMPLETO["titulo"], "problema": COMPLETO["problema"] | {"dificultades": []},
        "solucion": COMPLETO["solucion"], "resultado": COMPLETO["resultado"], "fuentes": [],
        "texto": None, "modelo": None, "fecha": date.today().isoformat()}
    formulario["texto"] = esquema.casos.a_texto(formulario)
    assert esquema.montar_json(esquema.Caso.model_validate(COMPLETO)) == formulario
    assert fuera.kafka == [formulario | {"origen": "agente", "caso_id": conv.caso_id,
                                         "destino": "neurodesarrollo"}]


def test_dos_clics_en_enviar_mandan_un_solo_caso(llm, fuera):
    conv = hasta_resumen(llm)
    agente.enviar(conv)
    agente.enviar(conv)
    assert len(fuera.kafka) == 1 and conv.fase == "enviado"


def test_sin_confirmar_que_es_anonimo_no_se_envia(llm, fuera):
    conv = hasta_resumen(llm)
    conv.anonimo = False
    agente.enviar(conv)
    assert not fuera.kafka and not fuera.logstash and conv.fase == "resumen"


def test_al_corregir_hay_que_confirmar_otra_vez(llm):
    conv = hasta_resumen(llm)
    agente.rellenar_a_mano(conv, "")
    agente.corregir(conv, copy.deepcopy(COMPLETO))
    assert conv.fase == "resumen" and not conv.anonimo


def test_no_se_envia_sin_pasar_por_el_resumen(llm, fuera):
    llm(sin("curso"))
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Cuento el caso")
    conv.anonimo = True
    agente.enviar(conv)
    assert not fuera.kafka


def test_si_falla_queda_registrado_y_se_reintenta_con_el_mismo_id(llm, fuera):
    fuera.errores += ["sin conexión"] * agente.INTENTOS_ENVIO
    conv = hasta_resumen(llm)
    agente.enviar(conv)
    assert conv.fase == "error" and conv.aviso == "sin conexión"
    assert fuera.logstash[-1]["envio_estado"] == "error"
    assert fuera.logstash[-1]["envio_error"] == "sin conexión"
    agente.enviar(conv)
    assert conv.fase == "enviado" and len({c["caso_id"] for c in fuera.kafka}) == 1
    assert fuera.logstash[-1]["envio_estado"] == "enviado"
    assert fuera.logstash[0]["chunk_id"] == fuera.logstash[-1]["chunk_id"]


def test_si_kafka_lo_recibio_sin_confirmar_no_se_manda_otra_vez(llm, fuera):
    fuera.errores += ["sin confirmar"] * agente.INTENTOS_ENVIO
    conv = hasta_resumen(llm)
    agente.enviar(conv)
    fuera.guardados.append(fuera.kafka[0])
    antes = len(fuera.kafka)
    agente.enviar(conv)
    assert conv.fase == "enviado" and len(fuera.kafka) == antes


def test_el_consumidor_guarda_el_caso_una_vez_con_su_id_y_destino(llm, fuera):
    conv = hasta_resumen(llm)
    agente.enviar(conv)
    guardados = []
    assert esquema.casos.guardar_caso(dict(fuera.kafka[0]), guardados) is None
    assert "mismo caso_id" in esquema.casos.guardar_caso(dict(fuera.kafka[0]), guardados)
    assert len(guardados) == 1
    assert guardados[0]["caso_id"] == conv.caso_id and guardados[0]["destino"] == "neurodesarrollo"
    assert guardados[0]["chunk_id"] == "caso-real-tea-0001"


def test_los_casos_de_siempre_se_guardan_sin_campos_nuevos():
    guardados = []
    formulario = esquema.montar_json(esquema.Caso.model_validate(COMPLETO))
    assert esquema.casos.guardar_caso(formulario, guardados) is None
    assert list(guardados[0]) == esquema.casos.CAMPOS


# ------------------------------------------------------------------ constancia y destinos
def test_el_traspaso_lleva_todo_y_no_cuenta_como_caso(llm, fuera):
    llm(sin("resultado"), {"resultado": COMPLETO["resultado"]})
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Cuento el caso")
    agente.procesar_mensaje(conv, "Fue bien")
    conv.anonimo = True
    agente.enviar(conv)
    t = fuera.logstash[0]
    assert t["caso_id"] == conv.caso_id and t["destino"] == "neurodesarrollo" and t["fecha_traspaso"]
    assert t["caso"]["problema"] == COMPLETO["problema"] | {"dificultades": []}
    assert [p["accion"] for p in t["traza"]] == ["extracción", "pregunta", "extracción", "resumen", "envío"]
    # los paneles de Kibana cuentan por estos campos: un traspaso no puede llevarlos arriba
    assert not {"simulado", "etapa", "nombre_necesidad", "fecha_hora", "fecha"} & set(t)
    assert json.loads(envio_casos.TRASPASOS.read_text(encoding="utf-8")) == t


def test_si_logstash_no_responde_el_envio_sigue_bien(llm, fuera, monkeypatch):
    def falla(*_, **__):
        raise envio_casos.requests.ConnectionError("sin Logstash")
    monkeypatch.setattr(envio_casos.requests, "post", falla)
    conv = hasta_resumen(llm)
    agente.enviar(conv)
    assert conv.fase == "enviado" and envio_casos.TRASPASOS.exists()


def test_todas_las_necesidades_tienen_un_destino():
    repartidas = [n for lista in destinos.DESTINOS.values() for n in lista]
    assert sorted(repartidas) == sorted(esquema.NECESIDADES)


@pytest.mark.parametrize("mensaje, urgente", [
    ("Un día me enseñó que se autolesionaba", True), ("Habló de suicidio", True),
    ("Creo que sufre maltrato en casa", True), ("bere buruaz beste egin nahi zuela esan zuen", True),
    ("A veces se hace daño en los brazos", True), ("Le pegan en el recreo", True),
    ("Sufre acoso en clase", True), ("Dice que no quiere vivir", True), ("Se autoagrede", True),
    ("No hay autolesiones, que yo sepa", True),                          # ante la duda, prioritario
    ("Hace un uso abusivo del móvil", False), ("Le cuesta acostumbrarse", False),
    ("Se levantaba sin permiso", False)])
def test_los_casos_de_riesgo_van_a_revision_prioritaria(llm, mensaje, urgente):
    conv = hasta_resumen(llm, mensaje)
    assert (agente.destino(conv) == "revision_prioritaria") == urgente


def test_si_el_mensaje_esta_en_euskera_tambien_se_mira_la_traduccion(llm):
    conv = hasta_resumen(llm, "Besoetan zauriak egiten zituen",
                         COMPLETO | {"resultado": "Ya no se hacía cortes en los brazos."})
    assert agente.destino(conv) == "revision_prioritaria"


# ------------------------------------------------------------------ privacidad de lo que sale
@pytest.mark.parametrize("personal, detectados_por_el_llm", [
    ("Mi alumno Iker Etxeberria se bloquea", []),
    ("La madre de Zuhaitz me avisó", []),
    ("mi alumno jon se bloquea", []),
    ("Ane se bloquea y Ane grita", []),
    ("Zuhaitz se bloquea", ["Zuhaitz"]),
    ("Su DNI es 12345678Z o 12.345.678-Z", []),
    ("Su NIE es X1234567L", []),
    ("Escribid a familia.ane@gmail.com", []),
    ("Llamad al 612 34 56 78, al 612345678 o al +34 943 123 456", []),
    ("Nació el 03/05/2014, o sea, el 3 de mayo de 2014, y está en 3º B", []),
])
def test_ni_el_caso_ni_el_traspaso_llevan_datos_personales(llm, fuera, personal, detectados_por_el_llm):
    # el peor caso: el LLM copia el texto del docente en todos los campos
    copia = copy.deepcopy(COMPLETO)
    for campo in esquema.CAMPOS:
        if campo in esquema.LISTAS:
            esquema.poner(copia, campo, [personal, *esquema.leer(copia, campo)])
        elif campo not in esquema.ALIAS:
            esquema.poner(copia, campo, f"{personal}. {esquema.leer(copia, campo)}")
    conv = hasta_resumen(llm, personal, (copia, detectados_por_el_llm))
    agente.enviar(conv)
    salida = json.dumps([fuera.kafka, fuera.logstash], ensure_ascii=False) + \
        envio_casos.TRASPASOS.read_text(encoding="utf-8")
    for dato in ("Iker", "Etxeberria", "Zuhaitz", "jon ", "Ane", "ane@", "12345678Z", "12.345.678",
                 "X1234567L", "612", "943 123", "03/05/2014", "mayo de 2014"):
        if dato in personal:
            assert dato not in salida, f"se ha escapado «{dato}»"
    assert not re.search(r"3º B\b", salida)


def test_un_nombre_descubierto_tarde_se_quita_de_todo(llm, fuera):
    """El nombre se descubre en el segundo mensaje: hay que quitarlo también de lo anterior."""
    llm(sin("resultado") | {"titulo": "El caso de Zuhaitz"},
        ({"resultado": "Zuhaitz está mejor"}, ["Zuhaitz"]), pregunta="¿Qué tal le fue a Zuhaitz?")
    conv = agente.Conversacion()
    agente.procesar_mensaje(conv, "Zuhaitz se bloquea")
    agente.procesar_mensaje(conv, "Zuhaitz está mejor")
    conv.anonimo = True
    agente.enviar(conv)
    assert fuera.kafka and fuera.logstash
    assert "Zuhaitz" not in json.dumps([fuera.kafka, fuera.logstash], ensure_ascii=False)
    assert "Zuhaitz" not in json.dumps([conv.datos, conv.mensajes], ensure_ascii=False)


def test_lo_que_se_escribe_al_corregir_tambien_se_anonimiza(llm, fuera):
    conv = hasta_resumen(llm)
    agente.rellenar_a_mano(conv, "")
    agente.corregir(conv, copy.deepcopy(COMPLETO) | {"resultado": "Mi alumna Ane López mejoró. López ya participa."})
    conv.anonimo = True
    agente.enviar(conv)
    assert fuera.kafka[0]["resultado"] == "Mi alumna [PERSONA] mejoró. [PERSONA] ya participa."


def test_el_curso_pierde_el_grupo_pero_no_el_nivel(llm):
    conv = hasta_resumen(llm, "Está en 2º de Primaria B", COMPLETO | {"curso": "2º de Primaria B"})
    assert conv.datos["curso"] == "2º de Primaria"


@pytest.mark.parametrize("etapa, curso, completo", [
    ("eso", "2º", "2º de ESO"), ("bachillerato", "2", "2º de Bachillerato"),
    ("infantil", "5 años", "5 años"), ("primaria", "2º B", "2º de Primaria")])
def test_el_curso_se_completa_con_la_etapa(llm, etapa, curso, completo):
    conv = hasta_resumen(llm, extraido=COMPLETO | {"etapa": etapa, "curso": curso})
    assert conv.datos["curso"] == completo


def test_los_ejemplos_del_prompt_cumplen_el_esquema():
    for _, caso in agente.EJEMPLOS:
        esquema.CasoParcial.model_validate(caso)
    assert "{" in agente._sistema_extraer() and "{ejemplos}" not in agente._sistema_extraer()


def test_no_se_borran_las_necesidades_con_nombre_propio(llm):
    conv = hasta_resumen(llm, "Tiene Asperger y su madre ayudó",
                         (COMPLETO | {"resultado": "Su madre entendió el Asperger."}, ["Asperger", "madre"]))
    assert conv.datos["resultado"] == "Su madre entendió el Asperger."


def test_los_mensajes_de_ejemplo_son_diez_y_sin_datos_personales():
    ruta = Path(__file__).with_name("mensajes_casos.json")
    mensajes = json.loads(ruta.read_text(encoding="utf-8"))
    assert len(mensajes) == 10
    for m in mensajes:
        assert agente.anonimizar.limpiar(m["mensaje"]) == m["mensaje"]
