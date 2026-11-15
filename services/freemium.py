"""Contador de análisis gratuitos por sesión.

Funciona sobre cualquier ``MutableMapping`` (en la app, ``st.session_state``),
así que se puede probar sin Streamlit.

Solo cuentan los análisis COMPLETADOS con claves del servidor: un fallo del
proveedor o un PDF inválido no consumen la prueba gratuita.

Limitación conocida: ``st.session_state`` vive mientras dura la pestaña;
recargar la página crea una sesión nueva. Por eso el evaluador aplica además
un límite por usuario y ventana de tiempo (``LimitadorUso``), que sin login
actúa como tope global de la clave del servidor.
"""

from __future__ import annotations

from typing import Any, MutableMapping

from core.exceptions import FreemiumExhaustedError

CLAVE_USOS = "freemium_usos_realizados"


def usos_realizados(estado: MutableMapping[str, Any]) -> int:
    return int(estado.get(CLAVE_USOS, 0))


def usos_restantes(estado: MutableMapping[str, Any], limite: int) -> int:
    return max(0, limite - usos_realizados(estado))


def comprobar_disponible(estado: MutableMapping[str, Any], limite: int) -> None:
    if usos_restantes(estado, limite) <= 0:
        raise FreemiumExhaustedError(limite)


def registrar_uso(estado: MutableMapping[str, Any]) -> None:
    estado[CLAVE_USOS] = usos_realizados(estado) + 1
