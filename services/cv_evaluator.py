"""Evaluación de candidatos con LangChain y varios proveedores de IA (BYOK).

Responsabilidades:
* Construir la cadena prompt → modelo → parser para el proveedor elegido.
* Sanear las entradas y protegerlas frente a inyección.
* Traducir los errores de OpenAI, DeepSeek y Gemini a excepciones de la aplicación.
* Diagnosticar respuestas no válidas del LLM y reintentar una vez.
* Calcular el porcentaje de ajuste en Python (no lo calcula el LLM).

Nunca devuelve un análisis "falso" ante un error: siempre lanza una excepción.

Claves de API y caché
---------------------
* Con la clave del SERVIDOR la cadena se cachea con ``@st.cache_resource``:
  es única por proceso y se reutiliza entre sesiones.
* Con la clave del USUARIO la cadena se construye en cada análisis y NO se
  cachea. Una caché global de Streamlit es compartida por todas las sesiones:
  guardar ahí la clave de un usuario la dejaría en memoria del servidor
  indefinidamente y, con un error en la clave de caché, otro usuario podría
  acabar usándola. Construir el cliente cuesta milisegundos.
* Las claves nunca se registran: los logs solo incluyen proveedor, origen de
  la clave (usuario/servidor) y el tipo de error.

Logs y datos personales
-----------------------
La respuesta cruda del LLM contiene datos del CV. En WARNING solo se registra
un diagnóstico sin datos personales; el error completo y la respuesta cruda
solo con ``LOG_LEVEL=DEBUG`` (para depurar en local, nunca en producción).
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Literal

import openai
import streamlit as st
from langchain_core import exceptions as lc_exc
from langchain_core.messages import AIMessage
from langchain_core.runnables import Runnable
from pydantic import ValidationError

from config.settings import Settings
from core.exceptions import (
    EvaluationError,
    InvalidInputError,
    LLMAuthenticationError,
    LLMConnectionError,
    LLMInputTooLongError,
    LLMModelNotFoundError,
    LLMQuotaExceededError,
    LLMRateLimitError,
    LLMResponseError,
    LLMServiceError,
    LLMTimeoutError,
)
from core.texto import limpiar_texto, neutralizar_delimitadores
from models.cv_model import AnalisisCV, MetadatosAnalisis, ResultadoAnalisis
from prompts.cv_prompts import VERSION_PROMPT, crear_prompt
from services.llm_providers import Credenciales, crear_modelo_chat, crear_salida_estructurada
from services.pdf_processor import DocumentoExtraido
from services.scoring import calcular_porcentaje_ajuste, clasificar_nivel

logger = logging.getLogger(__name__)

# Intentos ante una respuesta del LLM que no se puede validar (1 llamada + 1 reintento).
MAX_INTENTOS_LLM = 2
# Longitud máxima de la respuesta cruda volcada en DEBUG.
MAX_CARACTERES_RAW_DEBUG = 5_000

CategoriaError = Literal["auth", "cuota", "rate", "timeout", "conexion", "contexto", "modelo", "servicio"]


# --------------------------------------------------------------------------- #
# Construcción de la cadena
# --------------------------------------------------------------------------- #
def _construir_cadena(credenciales: Credenciales, settings: Settings) -> Runnable[dict[str, Any], dict[str, Any]]:
    llm = crear_modelo_chat(credenciales, settings)
    return crear_prompt() | crear_salida_estructurada(llm)


@st.cache_resource(show_spinner=False, max_entries=10)
def _cadena_servidor(
    proveedor: str,
    firma_configuracion: str,
    _credenciales: Credenciales,
    _settings: Settings,
) -> Runnable[dict[str, Any], dict[str, Any]]:
    """Cadena con la clave del servidor, cacheada por proveedor + configuración.

    Los parámetros con ``_`` no forman parte de la clave de caché (Streamlit no
    los hashea), así que la API key nunca se usa como clave ni se copia.
    """
    logger.info("Construyendo cadena para %s (clave del servidor)", proveedor)
    return _construir_cadena(_credenciales, _settings)


def _firma_configuracion(credenciales: Credenciales, settings: Settings) -> str:
    """Todo lo que, si cambia, obliga a reconstruir la cadena (sin secretos)."""
    return "|".join(
        str(v)
        for v in (
            settings.modelo(credenciales.proveedor),
            settings.llm_timeout,
            settings.llm_max_retries,
            settings.openai_temperature,
            settings.deepseek_temperature,
            settings.deepseek_base_url,
            settings.gemini_temperature,
            VERSION_PROMPT,
        )
    )


def crear_evaluador_cv(
    credenciales: Credenciales, settings: Settings
) -> Runnable[dict[str, Any], dict[str, Any]]:
    """Devuelve la cadena para las credenciales dadas (cacheada solo si son del servidor)."""
    if credenciales.es_prueba_gratuita:
        return _cadena_servidor(
            credenciales.proveedor.value,
            _firma_configuracion(credenciales, settings),
            credenciales,
            settings,
        )
    return _construir_cadena(credenciales, settings)


# --------------------------------------------------------------------------- #
# Evaluación
# --------------------------------------------------------------------------- #
def calcular_resultado(
    analisis: AnalisisCV,
    documento: DocumentoExtraido,
    settings: Settings,
    credenciales: Credenciales,
    uso_tokens: dict[str, Any] | None = None,
    intentos: int = 1,
) -> ResultadoAnalisis:
    """Combina el análisis del LLM con el porcentaje calculado en Python."""
    porcentaje = calcular_porcentaje_ajuste(analisis.puntuaciones)
    uso_tokens = uso_tokens or {}
    avisos = list(documento.avisos)
    if analisis.correcciones:
        avisos.append(
            f"La respuesta de la IA no cumplía exactamente el formato esperado y se ha ajustado "
            f"automáticamente ({len(analisis.correcciones)} corrección(es)). Revisa el desglose; "
            "el detalle está en el JSON exportado."
        )
    return ResultadoAnalisis(
        analisis=analisis,
        porcentaje_ajuste=porcentaje,
        nivel=clasificar_nivel(porcentaje).codigo,
        avisos=avisos,
        metadatos=MetadatosAnalisis(
            fecha_utc=datetime.now(timezone.utc),
            proveedor=credenciales.proveedor.value,
            modelo=settings.modelo(credenciales.proveedor),
            origen_clave=credenciales.origen,
            version_prompt=VERSION_PROMPT,
            sha256_cv=documento.sha256,
            paginas_cv=documento.num_paginas,
            cv_truncado=documento.truncado,
            tokens_entrada=uso_tokens.get("input_tokens"),
            tokens_salida=uso_tokens.get("output_tokens"),
            intentos_llm=intentos,
        ),
    )


def evaluar_candidato(
    documento: DocumentoExtraido,
    descripcion_puesto: str,
    settings: Settings,
    credenciales: Credenciales,
) -> ResultadoAnalisis:
    """Evalúa un CV ya extraído frente a la descripción de un puesto.

    Raises:
        InvalidInputError: descripción del puesto vacía, muy corta o muy larga.
        EvaluationError: alguna de sus subclases si falla el proveedor de IA.
    """
    puesto = _preparar_descripcion(descripcion_puesto, settings)
    texto_cv = neutralizar_delimitadores(documento.texto)
    entrada = {"texto_cv": texto_cv, "descripcion_puesto": puesto}
    cadena = crear_evaluador_cv(credenciales, settings)

    inicio = time.monotonic()
    uso_total: dict[str, int] = {"input_tokens": 0, "output_tokens": 0}
    ultimo_error: LLMResponseError | None = None

    for intento in range(1, MAX_INTENTOS_LLM + 1):
        try:
            respuesta = cadena.invoke(entrada)
        except Exception as exc:
            traducida = traducir_error_llm(exc, credenciales, settings)
            if traducida is None:
                raise  # error desconocido: la UI lo registra con un código de referencia
            raise traducida from exc

        _acumular_uso(uso_total, respuesta)
        try:
            analisis = _extraer_analisis(respuesta, intento)
        except LLMResponseError as exc:
            ultimo_error = exc
            if intento < MAX_INTENTOS_LLM:
                logger.warning("Reintentando la evaluación (intento %d de %d)…", intento + 1, MAX_INTENTOS_LLM)
            continue

        if analisis.correcciones:
            # Solo nombres de campo y valores numéricos: sin datos del CV.
            logger.warning(
                "Respuesta del LLM ajustada automáticamente (%d): %s",
                len(analisis.correcciones),
                " | ".join(analisis.correcciones),
            )
        resultado = calcular_resultado(analisis, documento, settings, credenciales, uso_total, intento)
        logger.info(
            "Evaluación completada sha256=%s proveedor=%s modelo=%s origen_clave=%s porcentaje=%d "
            "manipulacion=%s intentos=%d tokens_in=%s tokens_out=%s duracion=%.1fs",
            documento.sha256[:12],
            credenciales.proveedor.value,
            settings.modelo(credenciales.proveedor),
            credenciales.origen,
            resultado.porcentaje_ajuste,
            analisis.posible_manipulacion,
            intento,
            uso_total["input_tokens"],
            uso_total["output_tokens"],
            time.monotonic() - inicio,
        )
        return resultado

    logger.error(
        "La IA no devolvió una respuesta válida tras %d intentos (proveedor=%s, sha256=%s).",
        MAX_INTENTOS_LLM,
        credenciales.proveedor.value,
        documento.sha256[:12],
    )
    assert ultimo_error is not None
    raise ultimo_error


# --------------------------------------------------------------------------- #
# Validación y diagnóstico de la respuesta
# --------------------------------------------------------------------------- #
def _extraer_analisis(respuesta: Any, intento: int = 1) -> AnalisisCV:
    """Valida la salida ``{"raw", "parsed", "parsing_error"}`` de la cadena."""
    if not isinstance(respuesta, dict):
        raise LLMResponseError(detalle=f"Tipo de respuesta inesperado: {type(respuesta).__name__}")

    error_parseo = respuesta.get("parsing_error")
    analisis = respuesta.get("parsed")
    if error_parseo is None and isinstance(analisis, AnalisisCV):
        return analisis

    raw = respuesta.get("raw")
    diagnostico = _diagnosticar(raw, error_parseo)
    logger.warning(
        "Respuesta del LLM no válida (intento %d): error=%s | finish_reason=%s | %s | estructura=%s",
        intento,
        diagnostico["error"],
        diagnostico["finish_reason"],
        diagnostico["llamada"],
        diagnostico["estructura"],
    )
    if logger.isEnabledFor(logging.DEBUG):
        # ⚠️ Contiene datos personales del CV: solo con LOG_LEVEL=DEBUG.
        logger.debug("parsing_error completo:\n%s", error_parseo)
        logger.debug("Argumentos crudos devueltos por el proveedor:\n%s", _argumentos_crudos(raw))

    raise LLMResponseError(detalle=f"{diagnostico['error']} (finish_reason={diagnostico['finish_reason']})")


def _diagnosticar(raw: Any, error_parseo: Any) -> dict[str, str]:
    """Resumen del fallo sin datos personales."""
    if isinstance(error_parseo, ValidationError):
        errores = error_parseo.errors(include_url=False)
        # Solo el TIPO del valor recibido (str, NoneType, dict…), nunca su contenido.
        error = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or '<raíz>'} [{e['type']}]: {e['msg']} "
            f"(recibido: {type(e.get('input')).__name__})"
            for e in errores
        )
        error = f"ValidationError ({len(errores)}): {error}"
    elif error_parseo is not None:
        # Otros errores (p. ej. OutputParserException) pueden incluir el texto
        # del CV en su mensaje: en WARNING solo se registra el tipo.
        error = type(error_parseo).__name__
    else:
        error = "parsed vacío sin parsing_error"

    finish_reason = "-"
    llamada = "sin respuesta"
    estructura = "-"
    if isinstance(raw, AIMessage):
        metadatos = raw.response_metadata or {}
        finish_reason = str(metadatos.get("finish_reason", "-"))
        if raw.additional_kwargs.get("refusal"):
            llamada = "el modelo se negó a responder (refusal)"
        elif raw.tool_calls:
            llamada = f"tool_call '{raw.tool_calls[0].get('name')}'"
            estructura = json.dumps(_describir_estructura(raw.tool_calls[0].get("args")), ensure_ascii=False)
        elif raw.invalid_tool_calls:
            invalida = raw.invalid_tool_calls[0]
            llamada = f"tool_call con JSON inválido ({len(str(invalida.get('args') or ''))} caracteres)"
        else:
            llamada = (
                "el modelo respondió con texto en lugar de llamar a la herramienta "
                f"({len(str(raw.content))} caracteres)"
            )

    return {"error": error, "finish_reason": finish_reason, "llamada": llamada, "estructura": estructura}


def _describir_estructura(valor: Any, profundidad: int = 0) -> Any:
    """Describe la forma de un valor sin revelar su texto: claves, tipos, longitudes."""
    if isinstance(valor, dict):
        if profundidad >= 3:
            return f"dict[{len(valor)}]"
        return {str(k): _describir_estructura(v, profundidad + 1) for k, v in valor.items()}
    if isinstance(valor, list):
        tipos = sorted({type(v).__name__ for v in valor})
        return f"list[{len(valor)}]<{'|'.join(tipos) or 'vacía'}>"
    if isinstance(valor, str):
        return f"str[{len(valor)}]"
    if isinstance(valor, bool) or valor is None:
        return valor
    if isinstance(valor, (int, float)):
        return f"{type(valor).__name__}={valor}"
    return type(valor).__name__


def _argumentos_crudos(raw: Any) -> str:
    """Argumentos JSON tal y como los envió el proveedor (solo para DEBUG)."""
    if not isinstance(raw, AIMessage):
        return repr(raw)[:MAX_CARACTERES_RAW_DEBUG]
    llamadas = raw.additional_kwargs.get("tool_calls") or []
    if llamadas:
        texto = str(llamadas[0].get("function", {}).get("arguments", ""))
    elif raw.invalid_tool_calls:
        texto = str(raw.invalid_tool_calls[0].get("args", ""))
    elif raw.tool_calls:
        texto = json.dumps(raw.tool_calls[0].get("args"), ensure_ascii=False, indent=2)
    else:
        texto = str(raw.content)
    if len(texto) > MAX_CARACTERES_RAW_DEBUG:
        texto = texto[:MAX_CARACTERES_RAW_DEBUG] + f"… [{len(texto) - MAX_CARACTERES_RAW_DEBUG} caracteres más]"
    return texto


def _acumular_uso(total: dict[str, int], respuesta: Any) -> None:
    raw = respuesta.get("raw") if isinstance(respuesta, dict) else None
    uso = getattr(raw, "usage_metadata", None) or {}
    for clave in ("input_tokens", "output_tokens"):
        total[clave] += int(uso.get(clave) or 0)


def _preparar_descripcion(descripcion_puesto: str, settings: Settings) -> str:
    puesto, _ = limpiar_texto(descripcion_puesto or "")
    if len(puesto) < settings.puesto_min_caracteres:
        raise InvalidInputError(
            f"La descripción del puesto es demasiado breve (mínimo {settings.puesto_min_caracteres} caracteres). "
            "Incluye requisitos, responsabilidades y tecnologías."
        )
    if len(puesto) > settings.puesto_max_caracteres:
        raise InvalidInputError(
            f"La descripción del puesto supera el máximo de {settings.puesto_max_caracteres:,} caracteres."
        )
    return neutralizar_delimitadores(puesto)


# --------------------------------------------------------------------------- #
# Errores de los proveedores
# --------------------------------------------------------------------------- #
_INDICIOS_CLAVE_INVALIDA = (
    "api_key_invalid",
    "api key not valid",
    "invalid api key",
    "invalid_api_key",
    "incorrect api key",
    "authentication fails",
    "api key expired",
)
_INDICIOS_CUOTA = ("quota", "billing", "insufficient balance", "insufficient_quota", "credit")


def _textos_cadena(exc: BaseException) -> str:
    """Texto de la excepción y de sus causas (solo para buscar indicios; nunca se registra)."""
    partes: list[str] = []
    actual: BaseException | None = exc
    for _ in range(5):
        if actual is None:
            break
        partes.append(str(actual))
        actual = actual.__cause__ or actual.__context__
    return " ".join(partes).lower()


def _clasificar_error(exc: BaseException) -> CategoriaError | None:
    """Clasifica errores de OpenAI/DeepSeek (SDK openai), Gemini (LangChain/google-genai) y HTTP."""
    texto = _textos_cadena(exc)
    clave_invalida = any(indicio in texto for indicio in _INDICIOS_CLAVE_INVALIDA)
    sin_cuota = any(indicio in texto for indicio in _INDICIOS_CUOTA)

    # SDK de OpenAI: OpenAI y DeepSeek
    if isinstance(exc, openai.APIError):
        codigo = getattr(exc, "code", None) or ""
        if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
            return "auth"
        if isinstance(exc, openai.RateLimitError):
            return "cuota" if codigo == "insufficient_quota" or sin_cuota else "rate"
        if getattr(exc, "status_code", None) == 402:  # DeepSeek: "Insufficient Balance"
            return "cuota"
        if isinstance(exc, openai.APITimeoutError):  # subclase de APIConnectionError: va antes
            return "timeout"
        if isinstance(exc, openai.APIConnectionError):
            return "conexion"
        if isinstance(exc, openai.NotFoundError):
            return "modelo"
        if isinstance(exc, openai.BadRequestError):
            if "context_length" in codigo:
                return "contexto"
            if clave_invalida:
                return "auth"
        return "servicio"

    # Excepciones estándar de LangChain (las usa langchain-google-genai)
    if isinstance(exc, lc_exc.ContextOverflowError):
        return "contexto"
    if isinstance(exc, (lc_exc.ModelAuthenticationError, lc_exc.ModelPermissionDeniedError)):
        return "auth"
    if isinstance(exc, lc_exc.ModelRateLimitError):
        return "cuota" if sin_cuota else "rate"
    if isinstance(exc, lc_exc.ModelTimeoutError):
        return "timeout"
    if isinstance(exc, lc_exc.ModelConnectionError):
        return "conexion"
    if isinstance(exc, lc_exc.ModelNotFoundError):
        return "modelo"
    if isinstance(exc, lc_exc.ModelInvalidRequestError):
        # Gemini responde a una clave inválida con 400 INVALID_ARGUMENT (API_KEY_INVALID)
        return "auth" if clave_invalida else "servicio"
    if isinstance(exc, lc_exc.ModelError):
        return "servicio"

    # SDK de Google sin envolver (google.genai.errors.APIError)
    if type(exc).__module__.startswith("google.") and isinstance(getattr(exc, "code", None), int):
        codigo_http = exc.code  # type: ignore[attr-defined]
        if codigo_http in (401, 403) or clave_invalida:
            return "auth"
        if codigo_http == 404:
            return "modelo"
        if codigo_http == 429:
            return "cuota" if sin_cuota else "rate"
        return "servicio"

    # Timeouts y fallos de red de httpx/httpx2 (por nombre: no depende de la versión)
    nombre = type(exc).__name__.lower()
    if "timeout" in nombre:
        return "timeout"
    if "connect" in nombre or "network" in nombre:
        return "conexion"
    return None


def traducir_error_llm(
    exc: BaseException, credenciales: Credenciales, settings: Settings
) -> EvaluationError | None:
    """Convierte un error del proveedor en una excepción con mensaje para el usuario.

    El mensaje distingue si la clave es del usuario (BYOK: "revisa tu clave") o
    del servidor (prueba gratuita: "contacta con el administrador"). Devuelve
    ``None`` si el error no es reconocible.
    """
    categoria = _clasificar_error(exc)
    if categoria is None:
        return None

    nombre = credenciales.nombre_proveedor
    modelo = settings.modelo(credenciales.proveedor)
    es_usuario = credenciales.origen == "usuario"
    detalle = f"{credenciales.proveedor.value}/{credenciales.origen}: {type(exc).__name__}"

    # Nunca se registra str(exc): algunos SDK incluyen parte de la clave en el mensaje.
    nivel = logging.WARNING if es_usuario or categoria in ("rate", "timeout", "conexion") else logging.ERROR
    logger.log(nivel, "Error del proveedor (%s): categoria=%s", detalle, categoria)

    if categoria == "auth":
        if es_usuario:
            return LLMAuthenticationError(
                f"La API key de {nombre} no es válida o no tiene permisos. Revísala en la barra lateral.",
                detalle=detalle,
            )
        return LLMAuthenticationError(detalle=detalle)
    if categoria == "cuota":
        if es_usuario:
            return LLMQuotaExceededError(
                f"Tu cuenta de {nombre} no tiene saldo o cuota disponible. Revisa la facturación en {nombre}.",
                detalle=detalle,
            )
        return LLMQuotaExceededError(
            "La prueba gratuita no está disponible temporalmente. Introduce tu propia API key para continuar.",
            detalle=detalle,
        )
    if categoria == "rate":
        return LLMRateLimitError(
            f"{nombre} está limitando las peticiones en este momento. Espera un minuto y reinténtalo.",
            detalle=detalle,
        )
    if categoria == "timeout":
        return LLMTimeoutError(f"{nombre} ha tardado demasiado en responder. Inténtalo de nuevo.", detalle=detalle)
    if categoria == "conexion":
        return LLMConnectionError(
            f"No se ha podido conectar con {nombre}. Revisa la conexión e inténtalo de nuevo.", detalle=detalle
        )
    if categoria == "contexto":
        return LLMInputTooLongError(detalle=detalle)
    if categoria == "modelo":
        sufijo = " para tu cuenta." if es_usuario else ". Contacta con el administrador."
        return LLMModelNotFoundError(f"El modelo '{modelo}' no está disponible en {nombre}{sufijo}", detalle=detalle)
    return LLMServiceError(f"{nombre} ha devuelto un error. Inténtalo de nuevo más tarde.", detalle=detalle)
