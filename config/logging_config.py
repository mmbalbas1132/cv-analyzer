"""Configuración de logging.

Reglas:
* Nunca se registra el contenido de un CV ni de la descripción del puesto
  (salvo el volcado explícito de ``LOG_LEVEL=DEBUG`` del evaluador).
* Nunca se registran API keys. El código no las escribe en ningún log, y
  además el formateador las tacha como defensa en profundidad (por si una
  librería de terceros incluyera una en un mensaje o en una traza).
"""

from __future__ import annotations

import logging
import re
import sys

_configurado = False

_LOGGERS_RUIDOSOS = (
    "pdfminer", "pdfplumber", "httpx", "httpcore", "httpx2", "httpcore2", "openai", "urllib3", "watchdog",
    "google_genai", "google.genai", "langchain_google_genai",
)

# Formatos de clave conocidos (OpenAI/DeepSeek "sk-…", Google "AIza…" y "AQ.…",
# LangSmith, Tavily) y cabeceras/parámetros que transportan claves.
_PATRONES_SECRETOS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"\bAQ\.[0-9A-Za-z_\-]{20,}"),
    re.compile(r"\blsv2_[A-Za-z0-9_]{20,}"),
    re.compile(r"\btvly-[A-Za-z0-9_\-]{20,}"),
    re.compile(
        r"(?i)((?:api[_-]?key|x-goog-api-key|authorization)[\"']?\s*[:=]\s*[\"']?(?:bearer\s+)?)[^\s\"',;&]{8,}"
    ),
)
TEXTO_TACHADO = "[CLAVE OCULTA]"


def ocultar_secretos(texto: str) -> str:
    """Sustituye cualquier cosa con forma de API key por ``[CLAVE OCULTA]``."""
    for patron in _PATRONES_SECRETOS:
        if patron.groups:
            texto = patron.sub(lambda m: m.group(1) + TEXTO_TACHADO, texto)
        else:
            texto = patron.sub(TEXTO_TACHADO, texto)
    return texto


class FormateadorSinSecretos(logging.Formatter):
    """Formatea el registro completo (incluidas trazas) y tacha las claves."""

    def format(self, record: logging.LogRecord) -> str:
        return ocultar_secretos(super().format(record))


def configurar_logging(nivel: str = "INFO") -> None:
    """Configura el logging una sola vez por proceso (Streamlit re-ejecuta el script)."""
    global _configurado
    if _configurado:
        return

    raiz = logging.getLogger()
    raiz.setLevel(nivel)
    if not any(getattr(h, "_cv_analyzer", False) for h in raiz.handlers):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(FormateadorSinSecretos("%(asctime)s %(levelname)-8s [%(name)s] %(message)s"))
        handler._cv_analyzer = True  # type: ignore[attr-defined]
        raiz.addHandler(handler)

    for nombre in _LOGGERS_RUIDOSOS:
        logging.getLogger(nombre).setLevel(logging.WARNING)

    _configurado = True
