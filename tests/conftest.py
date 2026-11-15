"""Fixtures compartidas: generación de PDFs de prueba y configuración aislada."""

from __future__ import annotations

from io import BytesIO
from typing import Callable

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from config.settings import Settings
from models.cv_model import AnalisisCV

TEXTO_CV = [
    "Ana Garcia Lopez - Desarrolladora Full Stack",
    "Experiencia: 6 anos con Python, Django, React y PostgreSQL.",
    "2019-2025 Senior Developer en Empresa X: APIs REST, microservicios, Docker.",
    "Formacion: Grado en Ingenieria Informatica. Certificacion AWS Developer.",
]


def _pdf(dibujar: Callable[[canvas.Canvas], None], paginas: int = 1, encrypt: str | None = None) -> bytes:
    buffer = BytesIO()
    lienzo = canvas.Canvas(buffer, pagesize=A4, encrypt=encrypt)
    for _ in range(paginas):
        dibujar(lienzo)
        lienzo.showPage()
    lienzo.save()
    return buffer.getvalue()


def _texto_normal(lienzo: canvas.Canvas, lineas: list[str] | None = None) -> None:
    lienzo.setFont("Helvetica", 11)
    y = 780
    for linea in lineas or TEXTO_CV:
        lienzo.drawString(50, y, linea)
        y -= 18


@pytest.fixture
def pdf_valido() -> bytes:
    return _pdf(_texto_normal)


@pytest.fixture
def crear_pdf() -> Callable[..., bytes]:
    """Fábrica para casos especiales: ``crear_pdf(dibujar, paginas=1, encrypt=None)``."""
    return _pdf


@pytest.fixture
def texto_normal() -> Callable[..., None]:
    return _texto_normal


@pytest.fixture
def settings() -> Settings:
    """Settings sin leer el .env real del desarrollador."""
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        openai_api_key="sk-test-123",
        auth_emails_permitidos="ana@empresa.com, Jefe@Otra.org",
        auth_dominios_permitidos="@empresa.es",
    )


def analisis_ejemplo(**cambios: object) -> AnalisisCV:
    datos: dict[str, object] = {
        "nombre_candidato": "Ana García López",
        "experiencia_anios": 6,
        "habilidades_clave": ["Python", "Django", "React", "PostgreSQL", "Docker"],
        "educacion": "Grado en Ingeniería Informática",
        "experiencia_relevante": "Seis años desarrollando APIs REST y microservicios.",
        "fortalezas": ["Backend sólido", "Experiencia en cloud", "Trayectoria estable"],
        "areas_mejora": ["Testing end-to-end", "Liderazgo de equipos"],
        "puntuaciones": {
            "experiencia": {"puntuacion": 8, "justificacion": "Seis años en puestos similares."},
            "habilidades": {"puntuacion": 7, "justificacion": "Domina el stack principal."},
            "formacion": {"puntuacion": 6, "justificacion": "Grado y una certificación."},
            "coherencia": {"puntuacion": 9, "justificacion": "Progresión clara."},
        },
        "posible_manipulacion": False,
        "detalle_manipulacion": "",
    }
    datos.update(cambios)
    return AnalisisCV.model_validate(datos)
