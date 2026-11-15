"""Configuración centralizada (pydantic-settings).

Los valores se leen, por orden de prioridad, de:
1. Variables de entorno del sistema.
2. El archivo ``.env`` en la raíz del proyecto (ver ``.env.example``).

Claves de API
-------------
* Las claves de ESTE archivo son las del servidor: se usan para la prueba
  gratuita (freemium). Todas son opcionales: un proveedor sin clave de
  servidor solo funciona si el usuario introduce la suya (BYOK).
* Se guardan como ``SecretStr``: no aparecen en ``repr()``, en logs ni en
  mensajes de error.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from core.exceptions import ConfigurationError
from core.proveedores import Proveedor

RAIZ_PROYECTO = Path(__file__).resolve().parent.parent

_VALORES_DE_EJEMPLO = {"changeme", "xxx", "tu-clave", "your-api-key"}


def _lista_csv(valor: str) -> frozenset[str]:
    return frozenset(item.strip().lower().lstrip("@") for item in valor.split(",") if item.strip())


class Settings(BaseSettings):
    """Parámetros de la aplicación."""

    model_config = SettingsConfigDict(
        env_file=RAIZ_PROYECTO / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Claves del servidor (prueba gratuita). Opcionales. -----------------
    openai_api_key: SecretStr | None = None
    deepseek_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None

    # --- Proveedores y modelos ----------------------------------------------
    proveedor_por_defecto: Proveedor = Proveedor.OPENAI
    openai_model: str = "gpt-4o-mini"
    openai_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    deepseek_model: str = "deepseek-flash"
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    gemini_model: str = "gemini-3.6-flash"
    # None = valor por defecto del modelo (Google recomienda no bajarlo en Gemini 3).
    gemini_temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    llm_timeout: float = Field(default=30.0, gt=0, le=120)
    llm_max_retries: int = Field(default=2, ge=0, le=5)

    # --- Freemium -------------------------------------------------------------
    # Análisis gratuitos (con claves del servidor) por sesión del navegador. 0 = desactivado.
    freemium_analisis_por_sesion: int = Field(default=2, ge=0, le=100)
    # Segunda barrera contra el abuso (recargar la página crea una sesión nueva):
    # análisis con claves del servidor por usuario y ventana. Sin login, todos los
    # visitantes comparten el mismo contador, así que actúa como tope global.
    limite_analisis_por_usuario: int = Field(default=10, ge=1)
    ventana_limite_segundos: int = Field(default=3600, ge=60)

    # --- Límites de entrada -------------------------------------------------
    pdf_max_bytes: int = Field(default=5 * 1024 * 1024, gt=0, le=20 * 1024 * 1024)
    pdf_max_paginas: int = Field(default=10, ge=1, le=50)
    pdf_tiempo_max_segundos: float = Field(default=20.0, gt=0, le=120)
    cv_max_caracteres: int = Field(default=30_000, ge=1_000, le=200_000)
    puesto_min_caracteres: int = Field(default=50, ge=1)
    puesto_max_caracteres: int = Field(default=8_000, ge=100, le=50_000)

    # --- Autenticación (st.login + lista de acceso) ------------------------
    auth_habilitada: bool = True
    auth_emails_permitidos: str = ""
    auth_dominios_permitidos: str = ""

    # --- Observabilidad -----------------------------------------------------
    log_level: str = Field(default="INFO", pattern=r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$")

    @field_validator("openai_api_key", "deepseek_api_key", "google_api_key", mode="before")
    @classmethod
    def _clave_vacia_es_none(cls, valor: Any) -> Any:
        """Una clave vacía o con el valor de ejemplo equivale a "no configurada"."""
        texto = valor.get_secret_value() if isinstance(valor, SecretStr) else valor
        if texto is None:
            return None
        texto = str(texto).strip()
        if not texto or texto.lower() in _VALORES_DE_EJEMPLO or "tu-clave" in texto.lower():
            return None
        return texto

    @field_validator("gemini_temperature", mode="before")
    @classmethod
    def _vacio_es_none(cls, valor: Any) -> Any:
        """``GEMINI_TEMPERATURE=`` (vacío) significa "usar el valor por defecto del modelo"."""
        return None if isinstance(valor, str) and not valor.strip() else valor

    @field_validator("log_level", mode="before")
    @classmethod
    def _log_level_mayusculas(cls, valor: Any) -> Any:
        return valor.strip().upper() if isinstance(valor, str) else valor

    # --- Ayudas ---------------------------------------------------------------
    def clave_servidor(self, proveedor: Proveedor) -> SecretStr | None:
        return {
            Proveedor.OPENAI: self.openai_api_key,
            Proveedor.DEEPSEEK: self.deepseek_api_key,
            Proveedor.GEMINI: self.google_api_key,
        }[Proveedor(proveedor)]

    def modelo(self, proveedor: Proveedor) -> str:
        return {
            Proveedor.OPENAI: self.openai_model,
            Proveedor.DEEPSEEK: self.deepseek_model,
            Proveedor.GEMINI: self.gemini_model,
        }[Proveedor(proveedor)]

    def tiene_prueba_gratuita(self, proveedor: Proveedor) -> bool:
        return self.freemium_analisis_por_sesion > 0 and self.clave_servidor(proveedor) is not None

    @property
    def emails_permitidos(self) -> frozenset[str]:
        return _lista_csv(self.auth_emails_permitidos)

    @property
    def dominios_permitidos(self) -> frozenset[str]:
        return _lista_csv(self.auth_dominios_permitidos)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Devuelve la configuración (se carga una sola vez por proceso).

    Raises:
        ConfigurationError: si algún valor es inválido.
    """
    try:
        return Settings()
    except ValidationError as exc:
        campos = ", ".join(sorted({str(error["loc"][0]).upper() for error in exc.errors() if error["loc"]}))
        # ``from None``: el ValidationError original incluye los valores de
        # entrada (podría contener una API key) y no debe llegar a los logs.
        raise ConfigurationError(
            f"Configuración inválida en: {campos}. Revisa el archivo .env (consulta .env.example)."
        ) from None
