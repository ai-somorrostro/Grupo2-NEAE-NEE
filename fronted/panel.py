"""
panel.py · Casos de aula en tiempo real
=======================================
Panel que se actualiza solo cada 5 segundos con los casos de uso que van llegando
(los genera qwen con casos_uso/producer_continuo.py y los guarda consumer_casos.py
en data/casos/casos_simulados.json). Sirve para enseñar el tiempo real en la presentación
sin entrar en Kibana.

Arrancar (con el venv activado), a la vez que el chatbot si se quiere:
    cd fronted
    streamlit run panel.py --server.port 8502
"""
import html
import json
from datetime import datetime, timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

CARPETA = Path(__file__).resolve().parent
CASOS = CARPETA.parent / "data" / "casos" / "casos_simulados.json"
REFRESCO = 5                    # segundos entre actualizaciones
VENTANA = 30                    # minutos que se ven en el gráfico de llegada
VERDE = "#2f5d50"               # el verde pino del tema (fronted/.streamlit/config.toml)
ETAPAS = {"infantil": "Infantil", "primaria": "Primaria", "eso": "ESO",
          "bachillerato": "Bachillerato", "fp": "FP"}

st.set_page_config(page_title="Casos en tiempo real · NEAE", page_icon=":material/monitoring:",
                   layout="wide")
st.html("""<style>
.block-container { padding-top: 2rem; max-width: 1200px; }
.panel-titulo { font-size: 1.9rem; font-weight: 650; margin: 0; }
.panel-sub { color: #5b6b64; margin: .2rem 0 1.2rem; }
.vivo { display: inline-block; width: .6rem; height: .6rem; border-radius: 50%;
        background: #c0392b; margin-right: .55rem; vertical-align: .25rem;
        animation: latir 1.6s infinite; }
@keyframes latir { 50% { opacity: .25; } }
.cifra { background: #fff; border: 1px solid #cbd3ca; border-radius: .6rem; padding: .9rem 1.1rem; }
.cifra dt { color: #5b6b64; font-size: .85rem; }
.cifra dd { margin: 0; font-size: 2rem; font-weight: 650; }
.ultimo { background: #fff; border-left: 4px solid #2f5d50; border-radius: .4rem;
          padding: .8rem 1rem; margin-bottom: 1rem; }
.ultimo small { color: #5b6b64; }
.ultimo p { margin: .25rem 0 0; font-size: 1.1rem; font-weight: 600; }
</style>""")


def leer_casos():
    """Los casos guardados como tabla. Los antiguos sin fecha_hora usan su fecha (a las 00:00)."""
    if not CASOS.exists():
        return pd.DataFrame()
    try:
        casos = json.loads(CASOS.read_text(encoding="utf-8"))
    except json.JSONDecodeError:          # justo se está escribiendo: se lee en la siguiente vuelta
        return pd.DataFrame()
    if not casos:
        return pd.DataFrame()
    zona = datetime.now().astimezone().strftime("%z")          # p. ej. +0100
    zona = f"{zona[:3]}:{zona[3:]}"
    filas = [{
        "hora": c.get("fecha_hora") or f"{c.get('fecha')}T00:00:00{zona}",
        "necesidad": c.get("nombre_necesidad") or c.get("tipo_necesidad"),
        "etapa": ETAPAS.get(c.get("etapa"), c.get("etapa")),
        "curso": c.get("curso"),
        "titulo": c.get("titulo"),
        "origen": "Docente" if c.get("simulado") is False else "Simulado (qwen)",
    } for c in casos]
    tabla = pd.DataFrame(filas)
    # todo a la hora local de este PC y sin zona, para comparar con datetime.now()
    tabla["hora"] = pd.to_datetime(tabla["hora"], utc=True, format="mixed").dt.tz_convert(
        datetime.now().astimezone().tzinfo).dt.tz_localize(None)
    return tabla.sort_values("hora", ascending=False)


def cifra(titulo, valor):
    return f"<dl class='cifra'><dt>{html.escape(titulo)}</dt><dd>{html.escape(str(valor))}</dd></dl>"


def barras(tabla, campo, titulo):
    """Barras horizontales ordenadas de mayor a menor, un solo color."""
    cuenta = tabla[campo].value_counts().reset_index()
    cuenta.columns = [campo, "casos"]
    return alt.Chart(cuenta, title=titulo).mark_bar(
        color=VERDE, cornerRadiusEnd=4, height={"band": 0.7}).encode(
        x=alt.X("casos:Q", title=None, axis=alt.Axis(tickMinStep=1, grid=True)),
        y=alt.Y(f"{campo}:N", sort="-x", title=None,
                axis=alt.Axis(labelLimit=260, labelOverlap=False, labelFontSize=13)),
        tooltip=[alt.Tooltip(f"{campo}:N", title=titulo), alt.Tooltip("casos:Q", title="Casos")],
    ).properties(height=max(160, 28 * len(cuenta)))


st.html("<p class='panel-titulo'><span class='vivo'></span>Casos de aula en tiempo real</p>"
        "<p class='panel-sub'>Casos de alumnado NEAE generados con qwen a partir de las guías "
        "oficiales. Llegan por Kafka y se actualizan aquí cada pocos segundos.</p>")


@st.fragment(run_every=REFRESCO)
def panel():
    tabla = leer_casos()
    if tabla.empty:
        st.info("Todavía no hay casos. Lanza casos_uso/producer_continuo.py y el consumer.")
        return
    ahora = datetime.now()
    recientes = tabla[tabla["hora"] >= ahora - timedelta(minutes=10)]

    uno, dos, tres, cuatro = st.columns(4)
    uno.html(cifra("Casos en total", len(tabla)))
    dos.html(cifra("Últimos 10 minutos", len(recientes)))
    tres.html(cifra("Necesidades con casos", tabla["necesidad"].nunique()))
    hace = max(0, int((ahora - tabla["hora"].iloc[0]).total_seconds()))
    if hace < 120:
        texto_hace = f"{hace} s"
    elif hace < 7200:
        texto_hace = f"{hace // 60} min"
    else:
        texto_hace = f"{hace // 3600} h"
    cuatro.html(cifra("Último caso hace", texto_hace))

    ultimo = tabla.iloc[0]
    st.html(f"<div class='ultimo'><small>Último caso · {ultimo['hora']:%H:%M:%S} · "
            f"{html.escape(str(ultimo['necesidad']))} · {html.escape(str(ultimo['etapa']))}</small>"
            f"<p>{html.escape(str(ultimo['titulo']))}</p></div>")

    # Llegada por minuto en la última hora
    ventana = tabla[tabla["hora"] >= ahora - timedelta(minutes=VENTANA)].copy()
    ventana["minuto"] = ventana["hora"].dt.floor("min")
    por_minuto = ventana.groupby("minuto").size().reset_index(name="casos")
    llegada = alt.Chart(por_minuto, title=f"Casos que llegan por minuto (últimos {VENTANA} minutos)").mark_bar(
        color=VERDE, cornerRadiusTopLeft=4, cornerRadiusTopRight=4, width=8).encode(
        x=alt.X("minuto:T", title=None, axis=alt.Axis(format="%H:%M", tickCount=10, labelAngle=0),
                scale=alt.Scale(domain=[(ahora - timedelta(minutes=VENTANA)).isoformat(),
                                        ahora.isoformat()])),
        y=alt.Y("casos:Q", title=None, axis=alt.Axis(tickMinStep=1)),
        tooltip=[alt.Tooltip("minuto:T", title="Minuto", format="%H:%M"),
                 alt.Tooltip("casos:Q", title="Casos")],
    ).properties(height=220)
    st.altair_chart(llegada, use_container_width=True)

    izquierda, derecha = st.columns([3, 2])
    izquierda.altair_chart(barras(tabla, "necesidad", "Casos por necesidad"), use_container_width=True)
    derecha.altair_chart(barras(tabla, "etapa", "Casos por etapa"), use_container_width=True)

    st.markdown("**Últimos casos**")
    st.dataframe(tabla.head(15)[["hora", "necesidad", "etapa", "curso", "titulo", "origen"]],
                 hide_index=True, use_container_width=True,
                 column_config={"hora": st.column_config.DatetimeColumn("Hora", format="HH:mm:ss"),
                                "necesidad": "Necesidad", "etapa": "Etapa", "curso": "Curso",
                                "titulo": st.column_config.TextColumn("Título", width="large"),
                                "origen": "Origen"})


panel()
