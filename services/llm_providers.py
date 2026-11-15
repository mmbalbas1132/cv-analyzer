"""Proveedores de IA: credenciales (BYOK / servidor) y creación de modelos.

* OpenAI y DeepSeek → ``langchain-openai`` (DeepSeek es compatible con la API de OpenAI).
* Google Gemini     → ``langchain-google-genai``.

La salida estructurada se construye igual para los tres: ``bind_tools`` con
la herramienta ``AnalisisCV`` forzada + el parser de Pydantic de LangChain.
Se evita ``with_structured_output`` porque en OpenAI añade parámetros
(``parallel_tool_calls``) que DeepSeek no documenta.
"""

from __future__ import annotations

import string
from dataclasses import dataclass, field
from typing import Any, Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.output_parsers.openai_tools import PydanticToolsParser
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from config.settings import Settings
from core.exceptions import ApiKeyRequiredError, InvalidInputError
from core.proveedores import PROVEEDORES, Proveedor, nombre_proveedor
from models.cv_model import AnalisisCV

OrigenClave = Literal["usuario", "servidor"]

LONGITUD_MIN_CLAVE = 20
LONGITUD_MAX_CLAVE = 512
_CARACTERES_CLAVE = frozenset(string.ascii_letters + string.digits + "-_.")


@dataclass(frozen=True)
class Credenciales:
    """Proveedor + API key + de dónde sale la clave.

    ``api_key`` es ``SecretStr`` y está excluida del ``repr``: nunca aparece
    en logs ni en trazas aunque se imprima el objeto.
    """

    proveedor: Proveedor
    api_key: SecretStr = field(repr=False)
    origen: OrigenClave

    @property
    def es_prueba_gratuita(self) -> bool:
        return self.origen == "servidor"

    @property
    def nombre_proveedor(self) -> str:
        return nombre_proveedor(self.proveedor)


# --------------------------------------------------------------------------- #
# Credenciales
# --------------------------------------------------------------------------- #
def validar_formato_clave(clave: str, proveedor: Proveedor) -> str:
    """Validación básica de forma (no garantiza que la clave sea válida en el proveedor)."""
    clave = clave.strip()
    if not (LONGITUD_MIN_CLAVE <= len(clave) <= LONGITUD_MAX_CLAVE) or not set(clave) <= _CARACTERES_CLAVE:
        raise InvalidInputError(
            f"La API key de {nombre_proveedor(proveedor)} no tiene un formato válido. "
            "Cópiala de nuevo sin espacios ni saltos de línea."
        )
    return clave


def parece_clave_de_otro_proveedor(clave: str, proveedor: Proveedor) -> bool:
    """Aviso orientativo: el prefijo no coincide con el habitual del proveedor."""
    clave = clave.strip()
    return bool(clave) and not clave.startswith(PROVEEDORES[proveedor].prefijos_clave)


def resolver_credenciales(proveedor: Proveedor, clave_usuario: str | None, settings: Settings) -> Credenciales:
    """Prioridad: clave del usuario (BYOK) → clave del servidor (prueba gratuita).

    Raises:
        InvalidInputError: la clave del usuario tiene un formato imposible.
        ApiKeyRequiredError: no hay clave del usuario ni prueba gratuita para ese proveedor.
    """
    proveedor = Proveedor(proveedor)
    if clave_usuario and clave_usuario.strip():
        clave = validar_formato_clave(clave_usuario, proveedor)
        return Credenciales(proveedor, SecretStr(clave), "usuario")

    clave_servidor = settings.clave_servidor(proveedor)
    if clave_servidor is None or settings.freemium_analisis_por_sesion == 0:
        raise ApiKeyRequiredError(
            f"{nombre_proveedor(proveedor)} no tiene prueba gratuita disponible. "
            "Introduce tu API key en la barra lateral."
        )
    return Credenciales(proveedor, clave_servidor, "servidor")


# --------------------------------------------------------------------------- #
# Modelos
# --------------------------------------------------------------------------- #
def crear_modelo_chat(credenciales: Credenciales, settings: Settings) -> BaseChatModel:
    """Instancia el modelo de chat del proveedor con timeout y reintentos."""
    proveedor = credenciales.proveedor
    modelo = settings.modelo(proveedor)
    comunes: dict[str, Any] = {"timeout": settings.llm_timeout, "max_retries": settings.llm_max_retries}

    if proveedor is Proveedor.OPENAI:
        return ChatOpenAI(
            model=modelo,
            api_key=credenciales.api_key,
            temperature=settings.openai_temperature,
            **comunes,
        )

    if proveedor is Proveedor.DEEPSEEK:
        return ChatOpenAI(
            model=modelo,
            api_key=credenciales.api_key,
            base_url=settings.deepseek_base_url,
            temperature=settings.deepseek_temperature,
            # deepseek-flash activa el "thinking" por defecto, y en ese modo
            # DeepSeek rechaza forzar una herramienta concreta (error 400).
            extra_body={"thinking": {"type": "disabled"}},
            **comunes,
        )

    if proveedor is Proveedor.GEMINI:
        # Import diferido: el SDK de Google es pesado y solo se carga si se usa.
        from langchain_google_genai import ChatGoogleGenerativeAI

        opcionales: dict[str, Any] = {}
        if settings.gemini_temperature is not None:
            opcionales["temperature"] = settings.gemini_temperature
        return ChatGoogleGenerativeAI(
            model=modelo,
            google_api_key=credenciales.api_key,
            **comunes,
            **opcionales,
        )

    raise ValueError(f"Proveedor no soportado: {proveedor}")  # pragma: no cover


def crear_salida_estructurada(llm: BaseChatModel) -> Runnable[Any, dict[str, Any]]:
    """Fuerza la herramienta ``AnalisisCV`` y devuelve ``{"raw", "parsed", "parsing_error"}``.

    Mismo contrato que ``with_structured_output(..., include_raw=True)``, pero
    idéntico para los tres proveedores.
    """
    nombre_herramienta = AnalisisCV.__name__
    con_herramienta = llm.bind_tools([AnalisisCV], tool_choice=nombre_herramienta)
    parser = PydanticToolsParser(tools=[AnalisisCV], first_tool_only=True)

    def _parsear(mensaje: AIMessage) -> dict[str, Any]:
        try:
            return {"raw": mensaje, "parsed": parser.invoke(mensaje), "parsing_error": None}
        except Exception as exc:  # ValidationError, OutputParserException…
            return {"raw": mensaje, "parsed": None, "parsing_error": exc}

    return con_herramienta | RunnableLambda(_parsear, name="parsear_analisis_cv")
