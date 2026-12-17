"""
limite.py · Límite de peticiones por usuario (riesgo R9: que nadie sature la GPU)
================================================================================
Ventana deslizante en memoria: cada usuario puede hacer como mucho N peticiones en los
últimos 60 segundos; la siguiente recibe 429 Too Many Requests con la cabecera Retry-After.

¿Quién es «un usuario»? La clave X-API-Key + la IP + la cabecera X-Usuario si el cliente la
manda. El frontend (Streamlit) comparte una sola clave para todos los docentes, así que manda
en X-Usuario el identificador anónimo de la sesión: cada docente tiene su propio límite y uno
que abuse no deja sin servicio a los demás.

Limitaciones: vive en la memoria del proceso (si hubiera varias réplicas de la API, cada una
contaría por su lado) y un cliente puede cambiar X-Usuario para tener más cupo; por eso hay
además un límite global por clave e IP (LIMITE_GLOBAL_FACTOR veces el de un usuario).
"""
import hashlib
import math
import threading
import time
from collections import defaultdict, deque


class LimitePeticiones:
    def __init__(self, por_minuto, ventana=60.0, reloj=time.monotonic):
        self.por_minuto, self.ventana, self.reloj = por_minuto, ventana, reloj
        self._marcas = defaultdict(deque)
        self._cerrojo = threading.Lock()

    def permitir(self, quien):
        """(True, 0) si puede pasar; (False, segundos que debe esperar) si no."""
        if self.por_minuto <= 0:            # 0 = sin límite
            return True, 0
        ahora = self.reloj()
        with self._cerrojo:
            marcas = self._marcas[quien]
            while marcas and ahora - marcas[0] >= self.ventana:
                marcas.popleft()
            if len(marcas) >= self.por_minuto:
                return False, max(1, math.ceil(self.ventana - (ahora - marcas[0])))
            marcas.append(ahora)
            return True, 0


def identificador(clave, ip, usuario=None):
    """No se guarda la clave ni la IP en claro: solo un resumen (hash) para contar."""
    base = f"{clave or ''}|{ip or ''}|{(usuario or '')[:64]}"
    return hashlib.sha256(base.encode()).hexdigest()[:16]
