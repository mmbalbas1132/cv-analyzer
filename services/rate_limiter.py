"""Limitador de uso por usuario (ventana deslizante, en memoria).

Adecuado para una demo con un único proceso de Streamlit: el estado se pierde
al reiniciar y no se comparte entre réplicas. En la Fase 1 se sustituirá por
Redis (slowapi/limits) y cuotas persistidas en base de datos.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Callable

from core.exceptions import RateLimitExceededError


class LimitadorUso:
    """Permite como máximo ``max_peticiones`` por clave en ``ventana_segundos``."""

    def __init__(
        self,
        max_peticiones: int,
        ventana_segundos: float,
        reloj: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_peticiones < 1 or ventana_segundos <= 0:
            raise ValueError("max_peticiones >= 1 y ventana_segundos > 0")
        self.max_peticiones = max_peticiones
        self.ventana_segundos = ventana_segundos
        self._reloj = reloj
        self._registros: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _purgar(self, clave: str, ahora: float) -> deque[float]:
        registros = self._registros.setdefault(clave, deque())
        limite = ahora - self.ventana_segundos
        while registros and registros[0] <= limite:
            registros.popleft()
        return registros

    def consumir(self, clave: str) -> None:
        """Registra un uso o lanza ``RateLimitExceededError`` si no quedan."""
        with self._lock:
            ahora = self._reloj()
            registros = self._purgar(clave, ahora)
            if len(registros) >= self.max_peticiones:
                espera = math.ceil(registros[0] + self.ventana_segundos - ahora)
                raise RateLimitExceededError(segundos_espera=espera, limite=self.max_peticiones)
            registros.append(ahora)

    def restantes(self, clave: str) -> int:
        with self._lock:
            registros = self._purgar(clave, self._reloj())
            restantes = self.max_peticiones - len(registros)
            if not registros:
                self._registros.pop(clave, None)  # no acumular claves inactivas
            return max(0, restantes)
