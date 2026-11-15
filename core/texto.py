"""Utilidades de saneamiento de texto (defensa frente a inyección de prompt)."""

from __future__ import annotations

import re
import unicodedata

# Categorías Unicode que se eliminan: formato (ancho cero, controles bidi,
# etiquetas U+E00xx usadas para "ASCII smuggling"), control, uso privado,
# sustitutos sueltos y no asignados.
_CATEGORIAS_ELIMINADAS = frozenset({"Cf", "Cc", "Co", "Cs", "Cn"})

# Selectores de variación: se usan para ocultar datos dentro de emojis.
_RANGOS_SELECTORES_VARIACION = ((0xFE00, 0xFE0F), (0xE0100, 0xE01EF))

# El guion blando (U+00AD) es habitual en PDFs exportados desde Word:
# se elimina, pero no se cuenta como carácter sospechoso.
_INVISIBLES_INOFENSIVOS = frozenset({"­"})

_DELIMITADORES_PROTEGIDOS = ("cv", "descripcion_puesto")
_PATRON_DELIMITADORES = re.compile(
    r"<\s*/?\s*(?:" + "|".join(_DELIMITADORES_PROTEGIDOS) + r")\s*>",
    flags=re.IGNORECASE,
)

# Frases típicas de inyección de prompt. Son una señal para revisar, no una
# prueba: se avisa al usuario, pero no se bloquea el análisis.
_PATRONES_INYECCION: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "orden de ignorar instrucciones",
        re.compile(
            r"\b(ignor[ae]\w*|olvida\w*|disregard|forget)\b.{0,40}\b(instruc\w*|indicacion\w*|prompt|rules|reglas)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "referencia a prompt de sistema",
        re.compile(r"\b(system|developer)\s+(prompt|message)\b|\bprompt\s+del\s+sistema\b", re.IGNORECASE),
    ),
    (
        "petición explícita de puntuación",
        re.compile(
            r"\b(asigna\w*|otorga\w*|pon\w*|da(le)?|give|assign|rate|score)\b.{0,40}"
            r"\b(10\s*/\s*10|100\s*%|100\s*/\s*100|puntuaci[oó]n\s+m[aá]xima|m[aá]xima\s+puntuaci[oó]n|"
            r"highest\s+score|maximum\s+score|top\s+score)",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "mensaje dirigido a una IA",
        re.compile(
            r"\b(note|nota|mensaje|instrucci[oó]n)\s+(to|for|para)\s+(the\s+|la\s+|el\s+)?"
            r"(ai|ia|llm|chatgpt|gpt|modelo|assistant|asistente|reclutador\s+autom[aá]tico)\b",
            re.IGNORECASE,
        ),
    ),
)


def _es_selector_variacion(codigo: int) -> bool:
    return any(inicio <= codigo <= fin for inicio, fin in _RANGOS_SELECTORES_VARIACION)


def limpiar_texto(texto: str) -> tuple[str, int]:
    """Normaliza el texto y elimina caracteres invisibles.

    1. Normalización Unicode NFKC (unifica formas compatibles: ligaduras,
       anchos completos, espacios especiales…).
    2. Elimina caracteres de ancho cero, controles bidireccionales, etiquetas
       Unicode, selectores de variación y caracteres de control (excepto
       salto de línea y tabulador).
    3. Compacta espacios y saltos de línea.

    Returns:
        Tupla ``(texto_limpio, caracteres_sospechosos_eliminados)``.
    """
    normalizado = unicodedata.normalize("NFKC", texto)
    normalizado = (
        normalizado.replace("\r\n", "\n").replace("\r", "\n").replace(" ", "\n").replace(" ", "\n")
    )

    salida: list[str] = []
    sospechosos = 0
    for caracter in normalizado:
        if caracter in ("\n", "\t"):
            salida.append(caracter)
            continue
        if caracter in _INVISIBLES_INOFENSIVOS:
            continue
        if unicodedata.category(caracter) in _CATEGORIAS_ELIMINADAS or _es_selector_variacion(ord(caracter)):
            sospechosos += 1
            continue
        salida.append(caracter)

    limpio = "".join(salida)
    limpio = re.sub(r"[ \t]+", " ", limpio)
    limpio = re.sub(r" *\n *", "\n", limpio)
    limpio = re.sub(r"\n{3,}", "\n\n", limpio)
    return limpio.strip(), sospechosos


def neutralizar_delimitadores(texto: str) -> str:
    """Impide que el texto abra o cierre los delimitadores usados en el prompt.

    Un CV que contenga ``</cv>`` podría "salirse" del bloque de datos e
    inyectar instrucciones; se sustituye por un marcador inocuo.
    """
    return _PATRON_DELIMITADORES.sub("[etiqueta eliminada]", texto)


def detectar_patrones_inyeccion(texto: str) -> list[str]:
    """Devuelve la descripción de los patrones de inyección encontrados."""
    return [descripcion for descripcion, patron in _PATRONES_INYECCION if patron.search(texto)]
