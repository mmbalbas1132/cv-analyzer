"""Catálogo de proveedores de IA soportados (sin dependencias de LangChain).

Se mantiene en ``core`` para que la configuración, los servicios y la UI
compartan una única definición.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping


class Proveedor(StrEnum):
    OPENAI = "openai"
    DEEPSEEK = "deepseek"
    GEMINI = "gemini"


@dataclass(frozen=True)
class InfoProveedor:
    """Datos de presentación de un proveedor."""

    nombre: str
    url_claves: str
    prefijos_clave: tuple[str, ...]  # solo orientativo: se usa para avisar, nunca para bloquear


PROVEEDORES: Mapping[Proveedor, InfoProveedor] = MappingProxyType(
    {
        Proveedor.OPENAI: InfoProveedor(
            nombre="OpenAI",
            url_claves="https://platform.openai.com/api-keys",
            prefijos_clave=("sk-",),
        ),
        Proveedor.DEEPSEEK: InfoProveedor(
            nombre="DeepSeek",
            url_claves="https://platform.deepseek.com/api_keys",
            prefijos_clave=("sk-",),
        ),
        Proveedor.GEMINI: InfoProveedor(
            nombre="Google Gemini",
            url_claves="https://aistudio.google.com/apikey",
            prefijos_clave=("AIza", "AQ."),
        ),
    }
)


def nombre_proveedor(proveedor: Proveedor | str) -> str:
    return PROVEEDORES[Proveedor(proveedor)].nombre
