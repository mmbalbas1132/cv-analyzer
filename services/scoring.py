"""Política de puntuación: única fuente de verdad para pesos y umbrales.

El LLM puntúa cada criterio de 1 a 10. El porcentaje de ajuste se calcula
aquí, de forma determinista y auditable:

    porcentaje = Σ (peso_% × puntuación) / 10

Ejemplo: experiencia 8, habilidades 7, formación 6, coherencia 9
    → (40·8 + 35·7 + 15·6 + 10·9) / 10 = (320 + 245 + 90 + 90) / 10 = 74,5 → 75 %

Se usa aritmética entera para evitar errores de redondeo en coma flotante.
Como la puntuación mínima de cada criterio es 1, el porcentaje mínimo es 10 %.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Mapping

from models.cv_model import NivelCodigo, PuntuacionesCriterios

# Pesos en porcentaje entero (deben sumar 100).
PESOS_CRITERIOS: Mapping[str, int] = MappingProxyType(
    {
        "experiencia": 40,
        "habilidades": 35,
        "formacion": 15,
        "coherencia": 10,
    }
)

ETIQUETAS_CRITERIOS: Mapping[str, str] = MappingProxyType(
    {
        "experiencia": "Experiencia relevante",
        "habilidades": "Habilidades técnicas",
        "formacion": "Formación y certificaciones",
        "coherencia": "Coherencia profesional",
    }
)

if sum(PESOS_CRITERIOS.values()) != 100:  # pragma: no cover - protección de configuración
    raise RuntimeError("Los pesos de los criterios deben sumar 100.")
if set(PESOS_CRITERIOS) != set(PuntuacionesCriterios.model_fields):  # pragma: no cover
    raise RuntimeError("Los pesos no coinciden con los criterios del modelo PuntuacionesCriterios.")


TipoAlerta = Literal["success", "info", "warning", "error"]


@dataclass(frozen=True)
class NivelAjuste:
    """Nivel de ajuste con todo lo necesario para presentarlo de forma coherente."""

    codigo: NivelCodigo
    umbral_minimo: int
    etiqueta: str
    color: str  # color de Markdown de Streamlit: green, blue, orange, red…
    resumen: str
    sugerencia: str
    tipo_alerta: TipoAlerta


# Ordenados de mayor a menor umbral. Umbrales unificados: 80 / 60 / 40.
NIVELES: tuple[NivelAjuste, ...] = (
    NivelAjuste(
        codigo="EXCELENTE",
        umbral_minimo=80,
        etiqueta="Ajuste excelente",
        color="green",
        resumen="El perfil cubre de forma sólida los requisitos del puesto.",
        sugerencia="Avanzar a la siguiente fase del proceso (entrevista).",
        tipo_alerta="success",
    ),
    NivelAjuste(
        codigo="BUENO",
        umbral_minimo=60,
        etiqueta="Buen ajuste",
        color="blue",
        resumen="El perfil cubre la mayoría de los requisitos, con algunas carencias.",
        sugerencia="Entrevista para validar las áreas de mejora identificadas.",
        tipo_alerta="info",
    ),
    NivelAjuste(
        codigo="REGULAR",
        umbral_minimo=40,
        etiqueta="Ajuste parcial",
        color="orange",
        resumen="El perfil cubre parte de los requisitos; hay carencias relevantes.",
        sugerencia="Revisión manual detallada antes de decidir si continuar.",
        tipo_alerta="warning",
    ),
    NivelAjuste(
        codigo="BAJO",
        umbral_minimo=0,
        etiqueta="Ajuste bajo",
        color="red",
        resumen="El perfil no cubre requisitos clave del puesto.",
        sugerencia="Revisar manualmente; probablemente encaje mejor en otra posición.",
        tipo_alerta="error",
    ),
)


@dataclass(frozen=True)
class FilaDesglose:
    """Contribución de un criterio al porcentaje final."""

    criterio: str
    etiqueta: str
    peso: int
    puntuacion: int
    aportacion: float  # puntos porcentuales aportados al total
    justificacion: str


def calcular_porcentaje_ajuste(puntuaciones: PuntuacionesCriterios) -> int:
    """Calcula el porcentaje de ajuste (10-100) a partir de las puntuaciones 1-10."""
    total = sum(peso * getattr(puntuaciones, criterio).puntuacion for criterio, peso in PESOS_CRITERIOS.items())
    # total está entre 100 y 1000 → porcentaje con redondeo "half up" en enteros.
    porcentaje = (total + 5) // 10
    return max(0, min(100, porcentaje))


def clasificar_nivel(porcentaje: int) -> NivelAjuste:
    """Devuelve el nivel correspondiente a un porcentaje."""
    for nivel in NIVELES:
        if porcentaje >= nivel.umbral_minimo:
            return nivel
    return NIVELES[-1]  # pragma: no cover - el último umbral es 0


def desglosar_puntuaciones(puntuaciones: PuntuacionesCriterios) -> list[FilaDesglose]:
    """Desglose por criterio, en el orden de ``PESOS_CRITERIOS``."""
    filas: list[FilaDesglose] = []
    for criterio, peso in PESOS_CRITERIOS.items():
        detalle = getattr(puntuaciones, criterio)
        filas.append(
            FilaDesglose(
                criterio=criterio,
                etiqueta=ETIQUETAS_CRITERIOS[criterio],
                peso=peso,
                puntuacion=detalle.puntuacion,
                aportacion=peso * detalle.puntuacion / 10,
                justificacion=detalle.justificacion,
            )
        )
    return filas
