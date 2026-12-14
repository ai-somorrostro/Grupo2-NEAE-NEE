"""
Casos de uso NEAE + Prefect.

El flow lanza el producer para cada necesidad. Cada necesidad es una task:
si falla (por ejemplo, se corta la conexión con qwen) Prefect la reintenta.
Los casos los guarda el consumer_casos.py, que tiene que estar abierto en otra terminal.

Uso:
    python flujo_prefect.py              # una ejecución: todas las necesidades
    python flujo_prefect.py tdah 2       # una ejecución: solo 2 casos de TDAH
    python flujo_prefect.py serve        # automático, una vez a la semana
    python flujo_prefect.py continuo 10  # tiempo real: casos sin parar durante 10 minutos
"""
import sys

from prefect import flow, task

from producer_casos import enviar_casos, generador
from producer_continuo import emitir_continuo


# TASK: generar y enviar los casos de una necesidad
@task(retries=2, retry_delay_seconds=30)
def generar_casos(necesidad: str, cuantos: int | None) -> int:
    return enviar_casos(necesidad, cuantos)


# FLOW: una task por cada necesidad
@flow(name="casos-uso-neae", log_prints=True)
def pipeline_casos(necesidad: str | None = None, cuantos: int | None = None):
    if necesidad:
        necesidades = [necesidad]
    else:
        necesidades = generador.necesidades_a_generar(generador.cargar_datos())

    total = 0
    for n in necesidades:
        total += generar_casos(n, cuantos)

    print(f"Total: {total} casos enviados a Kafka")
    return total


# FLOW: tiempo real. qwen genera casos uno a uno durante unos minutos
@flow(name="casos-tiempo-real", log_prints=True)
def pipeline_tiempo_real(minutos: float = 10, pausa: int = 5):
    return emitir_continuo(pausa=pausa, minutos=minutos)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "continuo":
        minutos = float(sys.argv[2]) if len(sys.argv) > 2 else 10
        pipeline_tiempo_real(minutos)
    elif len(sys.argv) > 1 and sys.argv[1] == "serve":
        pipeline_casos.serve(name="casos-cada-semana", interval=7 * 24 * 60 * 60)
    elif len(sys.argv) > 1:
        cuantos = int(sys.argv[2]) if len(sys.argv) > 2 else None
        pipeline_casos(sys.argv[1], cuantos)
    else:
        pipeline_casos()
