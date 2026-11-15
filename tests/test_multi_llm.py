"""Multi-LLM (BYOK), prueba gratuita, errores por proveedor y protección de claves."""

import logging

import httpx
import openai
import pytest
from langchain_core.exceptions import ModelNotFoundError
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import (
    GoogleAuthenticationError,
    GoogleInvalidRequestError,
    GoogleRateLimitError,
)
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from config.logging_config import TEXTO_TACHADO, FormateadorSinSecretos, ocultar_secretos
from config.settings import Settings
from core.exceptions import (
    ApiKeyRequiredError,
    FreemiumExhaustedError,
    InvalidInputError,
    LLMAuthenticationError,
    LLMModelNotFoundError,
    LLMQuotaExceededError,
    LLMRateLimitError,
)
from core.proveedores import Proveedor
from services import cv_evaluator, freemium
from services.llm_providers import (
    Credenciales,
    crear_modelo_chat,
    crear_salida_estructurada,
    parece_clave_de_otro_proveedor,
    resolver_credenciales,
)
from services.pdf_processor import DocumentoExtraido
from tests.conftest import analisis_ejemplo

CLAVE_USUARIO = "sk-usuario-SECRETA-1234567890abcdef"
CLAVE_GEMINI = "AIzaSyUSUARIO_SECRETA_1234567890abcdef"


@pytest.fixture
def ajustes() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        openai_api_key="sk-servidor-openai-1234567890",
        google_api_key="AQ.servidor-google-1234567890abcdef",
        deepseek_api_key=None,
    )


# --------------------------------------------------------------------------- #
# Credenciales
# --------------------------------------------------------------------------- #
def test_clave_del_usuario_tiene_prioridad(ajustes):
    cred = resolver_credenciales(Proveedor.OPENAI, f"  {CLAVE_USUARIO}  ", ajustes)
    assert cred.origen == "usuario"
    assert cred.api_key.get_secret_value() == CLAVE_USUARIO
    assert not cred.es_prueba_gratuita


def test_sin_clave_se_usa_la_del_servidor(ajustes):
    cred = resolver_credenciales(Proveedor.GEMINI, "", ajustes)
    assert cred.origen == "servidor"
    assert cred.es_prueba_gratuita


def test_proveedor_sin_clave_de_servidor_exige_byok(ajustes):
    with pytest.raises(ApiKeyRequiredError, match="DeepSeek"):
        resolver_credenciales(Proveedor.DEEPSEEK, None, ajustes)


def test_freemium_desactivado_exige_byok():
    ajustes = Settings(_env_file=None, openai_api_key="sk-servidor-1234567890ab", freemium_analisis_por_sesion=0)  # type: ignore[call-arg]
    with pytest.raises(ApiKeyRequiredError):
        resolver_credenciales(Proveedor.OPENAI, "", ajustes)


@pytest.mark.parametrize("clave", ["corta", "sk-con espacio-1234567890abc", "sk-ñandú-1234567890abcdef", "x" * 600])
def test_formato_de_clave_invalido(ajustes, clave):
    with pytest.raises(InvalidInputError):
        resolver_credenciales(Proveedor.OPENAI, clave, ajustes)


def test_la_clave_no_aparece_en_el_repr_de_credenciales(ajustes):
    cred = resolver_credenciales(Proveedor.OPENAI, CLAVE_USUARIO, ajustes)
    assert CLAVE_USUARIO not in repr(cred) and CLAVE_USUARIO not in str(cred)


def test_aviso_de_clave_de_otro_proveedor():
    assert parece_clave_de_otro_proveedor(CLAVE_GEMINI, Proveedor.OPENAI)
    assert not parece_clave_de_otro_proveedor(CLAVE_GEMINI, Proveedor.GEMINI)
    assert not parece_clave_de_otro_proveedor("AQ.nuevo-formato-google-123456", Proveedor.GEMINI)


# --------------------------------------------------------------------------- #
# Creación de modelos
# --------------------------------------------------------------------------- #
def test_modelo_openai(ajustes):
    llm = crear_modelo_chat(Credenciales(Proveedor.OPENAI, SecretStr(CLAVE_USUARIO), "usuario"), ajustes)
    assert isinstance(llm, ChatOpenAI)
    assert llm.model_name == "gpt-4o-mini"
    assert llm.openai_api_base is None
    assert (llm.request_timeout, llm.max_retries) == (30.0, 2)


def test_modelo_deepseek_usa_su_endpoint_y_sin_thinking(ajustes):
    llm = crear_modelo_chat(Credenciales(Proveedor.DEEPSEEK, SecretStr(CLAVE_USUARIO), "usuario"), ajustes)
    assert isinstance(llm, ChatOpenAI)
    assert llm.model_name == "deepseek-flash"
    assert llm.openai_api_base == "https://api.deepseek.com"
    assert llm.extra_body == {"thinking": {"type": "disabled"}}


def test_modelo_gemini(ajustes):
    llm = crear_modelo_chat(Credenciales(Proveedor.GEMINI, SecretStr(CLAVE_GEMINI), "usuario"), ajustes)
    assert isinstance(llm, ChatGoogleGenerativeAI)
    assert llm.model.endswith("gemini-3.6-flash")
    assert llm.timeout == 30.0 and llm.max_retries == 2
    assert CLAVE_GEMINI not in repr(llm)


def test_peticion_deepseek_fuerza_la_herramienta_sin_parametros_no_documentados(ajustes):
    from langchain_core.messages import HumanMessage

    llm = crear_modelo_chat(Credenciales(Proveedor.DEEPSEEK, SecretStr(CLAVE_USUARIO), "usuario"), ajustes)
    enlazado = llm.bind_tools([cv_evaluator.AnalisisCV], tool_choice="AnalisisCV")
    carga = enlazado.bound._get_request_payload([HumanMessage("hola")], **enlazado.kwargs)
    assert carga["tool_choice"] == {"type": "function", "function": {"name": "AnalisisCV"}}
    assert "parallel_tool_calls" not in carga
    assert carga["extra_body"] == {"thinking": {"type": "disabled"}}


def test_salida_estructurada_misma_forma_para_todos():
    """Emula un modelo que llama a la herramienta y comprueba el contrato raw/parsed/parsing_error."""
    args = analisis_ejemplo().model_dump(exclude={"correcciones"})
    mensaje = AIMessage(content="", tool_calls=[{"name": "AnalisisCV", "args": args, "id": "1"}])

    class Falso:
        def bind_tools(self, tools, tool_choice):
            assert tool_choice == "AnalisisCV"
            return RunnableLambda(lambda _: mensaje)

    salida = crear_salida_estructurada(Falso()).invoke("x")  # type: ignore[arg-type]
    assert salida["parsing_error"] is None
    assert salida["parsed"].puntuaciones.experiencia.puntuacion == 8
    assert salida["raw"] is mensaje


# --------------------------------------------------------------------------- #
# Prueba gratuita
# --------------------------------------------------------------------------- #
def test_contador_freemium():
    estado: dict = {}
    assert freemium.usos_restantes(estado, 2) == 2
    freemium.registrar_uso(estado)
    freemium.comprobar_disponible(estado, 2)
    freemium.registrar_uso(estado)
    assert freemium.usos_restantes(estado, 2) == 0
    with pytest.raises(FreemiumExhaustedError, match="2 análisis gratuitos"):
        freemium.comprobar_disponible(estado, 2)


# --------------------------------------------------------------------------- #
# Traducción de errores
# --------------------------------------------------------------------------- #
_REQ = httpx.Request("POST", "https://api.example.com")


def _openai_error(clase, status, code=None, mensaje="boom"):
    body = {"message": mensaje, "code": code} if code else None
    return clase(mensaje, response=httpx.Response(status, request=_REQ), body=body)


USUARIO = Credenciales(Proveedor.GEMINI, SecretStr(CLAVE_GEMINI), "usuario")
SERVIDOR = Credenciales(Proveedor.GEMINI, SecretStr("AQ.servidor-google-1234567890abcdef"), "servidor")
DEEPSEEK_USUARIO = Credenciales(Proveedor.DEEPSEEK, SecretStr(CLAVE_USUARIO), "usuario")


@pytest.mark.parametrize(
    ("error", "credenciales", "esperada", "texto"),
    [
        # Gemini: clave inválida llega como 400 INVALID_ARGUMENT (API_KEY_INVALID)
        (GoogleInvalidRequestError("400 INVALID_ARGUMENT. API key not valid. reason: API_KEY_INVALID"),
         USUARIO, LLMAuthenticationError, "API key de Google Gemini no es válida"),
        (GoogleAuthenticationError("401 UNAUTHENTICATED"), USUARIO, LLMAuthenticationError, "Revísala"),
        (GoogleAuthenticationError("401 UNAUTHENTICATED"), SERVIDOR, LLMAuthenticationError, "administrador"),
        (GoogleRateLimitError("429 RESOURCE_EXHAUSTED. You exceeded your current quota"), USUARIO,
         LLMQuotaExceededError, "saldo o cuota"),
        (GoogleRateLimitError("429 RESOURCE_EXHAUSTED. Too many requests"), USUARIO, LLMRateLimitError, "limitando"),
        (GoogleRateLimitError("429 quota exceeded"), SERVIDOR, LLMQuotaExceededError, "prueba gratuita"),
        (ModelNotFoundError("404 model not found"), USUARIO, LLMModelNotFoundError, "gemini-3.6-flash"),
        # DeepSeek (SDK de OpenAI)
        (_openai_error(openai.AuthenticationError, 401), DEEPSEEK_USUARIO, LLMAuthenticationError, "DeepSeek"),
        (_openai_error(openai.APIStatusError, 402, mensaje="Insufficient Balance"), DEEPSEEK_USUARIO,
         LLMQuotaExceededError, "DeepSeek"),
        (_openai_error(openai.NotFoundError, 404), DEEPSEEK_USUARIO, LLMModelNotFoundError, "deepseek-flash"),
    ],
)
def test_traduccion_de_errores_por_proveedor(ajustes, error, credenciales, esperada, texto):
    traducida = cv_evaluator.traducir_error_llm(error, credenciales, ajustes)
    assert isinstance(traducida, esperada)
    assert texto in traducida.mensaje_usuario


def test_error_desconocido_no_se_traduce(ajustes):
    assert cv_evaluator.traducir_error_llm(RuntimeError("x"), USUARIO, ajustes) is None


def test_clave_invalida_del_usuario_no_llega_a_los_logs(monkeypatch, ajustes, caplog):
    """Error de autenticación con clave de usuario: mensaje claro y la clave fuera de los logs."""
    def _fallar(_):
        raise _openai_error(
            openai.AuthenticationError, 401, mensaje=f"Incorrect API key provided: {CLAVE_USUARIO}"
        )

    monkeypatch.setattr(cv_evaluator, "crear_evaluador_cv", lambda *a, **k: RunnableLambda(_fallar))
    caplog.set_level(logging.DEBUG)
    documento = DocumentoExtraido(texto="CV de prueba " * 10, num_paginas=1, sha256="c" * 64)
    cred = resolver_credenciales(Proveedor.OPENAI, CLAVE_USUARIO, ajustes)

    with pytest.raises(LLMAuthenticationError) as exc:
        cv_evaluator.evaluar_candidato(documento, "Puesto de backend con Python y Django " * 3, ajustes, cred)

    assert "API key de OpenAI no es válida" in exc.value.mensaje_usuario
    assert CLAVE_USUARIO not in caplog.text
    assert "SECRETA" not in caplog.text
    assert "openai/usuario" in caplog.text


# --------------------------------------------------------------------------- #
# Logs: tachado de claves (defensa en profundidad)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "texto",
    [
        f"error con {CLAVE_USUARIO}",
        f"clave {CLAVE_GEMINI}",
        "nueva clave AQ.EjemploFicticio_0123456789abcdefXYZ",
        "headers={'x-goog-api-key': 'cualquier-valor-secreto-123'}",
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz",
        "url?api_key=valor-secreto-123456",
    ],
)
def test_ocultar_secretos(texto):
    oculto = ocultar_secretos(texto)
    assert TEXTO_TACHADO in oculto
    assert "SECRETA" not in oculto and "secreto" not in oculto and "abcdefghij" not in oculto


def test_formateador_tacha_tambien_las_trazas():
    formateador = FormateadorSinSecretos("%(message)s")
    try:
        raise ValueError(f"fallo con {CLAVE_USUARIO}")
    except ValueError:
        import sys

        registro = logging.LogRecord("x", logging.ERROR, __file__, 1, "error", None, sys.exc_info())
    salida = formateador.format(registro)
    assert "Traceback" in salida and CLAVE_USUARIO not in salida
