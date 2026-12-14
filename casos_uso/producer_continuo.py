"""
PRODUCER EN TIEMPO REAL: qwen genera casos de uso sin parar y cada uno se envía a Kafka
en cuanto está hecho (topic "casos_uso"), igual que producer_casos.py pero en continuo.

Es nuestra "fuente de datos en tiempo real": en vez de scrapear una web que cambia,
qwen va inventando casos de aula (basados en los documentos limpios) y entran al
pipeline de uno en uno:

    producer_continuo.py -> Kafka (casos_uso) -> consumer_casos.py -> JSON + Logstash -> Kibana

En cada vuelta elige una necesidad (más a menudo las que tienen menos casos) y una etapa
al azar, pide el caso a qwen, lo envía a Kafka y espera unos segundos antes del siguiente.
Con qwen cada caso tarda unos 30 s, así que salen unos 2 casos por minuto.

Uso (desde la carpeta casos_uso, con el consumer abierto en otra terminal):
    python producer_continuo.py                    # sin fin, hasta Ctrl+C
    python producer_continuo.py --pausa 10         # 10 s de espera entre casos
    python producer_continuo.py --minutos 10       # para solo a los 10 minutos
    python producer_continuo.py --max 5            # para cuando haya enviado 5 casos
    python producer_continuo.py --necesidades tdah tea   # solo esas necesidades
"""
import argparse
import json
import random
import time

from producer_casos import producer, delivery_report, generador, TOPIC


def elegir_necesidad(necesidades, cuantos_hay):
    """Elige una necesidad al azar, con más probabilidad las que tienen menos casos."""
    pesos = [1 / (1 + cuantos_hay.get(n, 0)) for n in necesidades]
    return random.choices(necesidades, weights=pesos)[0]


def emitir_continuo(pausa=5, minutos=None, maximo=None, elegidas=None):
    """Genera y envía casos uno a uno. Devuelve cuántos se han enviado."""

    datos = generador.cargar_datos()
    necesidades = generador.necesidades_a_generar(datos, elegidas)   # todas menos "general"
    etapas = list(generador.ETAPAS)                                   # infantil, primaria, eso...

    # Cuántos casos hay ya de cada necesidad (para repartir mejor los nuevos)
    cuantos_hay = {}
    for caso in generador.leer_casos():
        cuantos_hay[caso["tipo_necesidad"]] = cuantos_hay.get(caso["tipo_necesidad"], 0) + 1

    fin = time.time() + minutos * 60 if minutos else None
    enviados = 0
    fallidos = 0

    print(f"Emitiendo casos en tiempo real al topic '{TOPIC}' (Ctrl+C para parar)\n")

    try:
        while True:
            if fin and time.time() >= fin:
                print("Se ha acabado el tiempo.")
                break
            if maximo and enviados >= maximo:
                print("Ya se han enviado todos los casos pedidos.")
                break

            necesidad = elegir_necesidad(necesidades, cuantos_hay)
            etapa = random.choice(etapas)
            inicio = time.time()

            try:
                caso, motivo = generador.generar_caso(necesidad, etapa, datos)
            except Exception as e:          # p. ej. se ha cortado el túnel con qwen
                caso, motivo = None, f"error hablando con qwen: {e}"

            if caso is None:
                fallidos += 1
                print(f"[descartado] {necesidad} · {etapa}: {motivo}")
            else:
                producer.produce(
                    topic=TOPIC,
                    key=necesidad.encode("utf-8"),
                    value=json.dumps(caso, ensure_ascii=False).encode("utf-8"),
                    callback=delivery_report,
                )
                producer.flush()            # que llegue YA, no al final
                enviados += 1
                cuantos_hay[necesidad] = cuantos_hay.get(necesidad, 0) + 1
                segundos = time.time() - inicio
                print(f"[{time.strftime('%H:%M:%S')}] caso {enviados} enviado "
                      f"({necesidad} · {etapa}, {segundos:.0f} s): {caso['titulo']}")

            time.sleep(pausa)

    except KeyboardInterrupt:
        print("\nParado con Ctrl+C.")

    producer.flush()
    print(f"\nTotal: {enviados} casos enviados, {fallidos} descartados")
    return enviados


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Casos de uso NEAE en tiempo real")
    ap.add_argument("--pausa", type=int, default=5, help="segundos de espera entre casos")
    ap.add_argument("--minutos", type=float, help="parar al cabo de estos minutos")
    ap.add_argument("--max", type=int, help="parar al enviar estos casos")
    ap.add_argument("--necesidades", nargs="*", help="solo estas necesidades (por defecto, todas)")
    args = ap.parse_args()
    emitir_continuo(args.pausa, args.minutos, args.max, args.necesidades)
