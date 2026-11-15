"""Extracción segura de texto de CVs en PDF (pdfplumber).

Validaciones, en orden (de la más barata a la más costosa):
    1. Archivo no vacío y tamaño máximo.
    2. Firma ``%PDF-`` al inicio (magic bytes).
    3. Tipo MIME real con python-magic (libmagic).
    4. Apertura con pdfplumber: PDF cifrado o corrupto.
    5. Número máximo de páginas.
    6. Presupuesto de tiempo de extracción.

Defensas frente a inyección de prompt:
    * Se detecta y EXCLUYE del texto el contenido invisible para una persona:
      caracteres de tamaño < 4 pt y texto blanco sin fondo oscuro debajo.
    * Normalización Unicode NFKC y eliminación de caracteres de ancho cero.
    * Detección heurística de frases dirigidas a una IA.
    Todo ello se comunica mediante ``DocumentoExtraido.avisos``.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

import pdfplumber
from pdfminer.pdfdocument import PDFEncryptionError, PDFPasswordIncorrect
from pdfminer.pdfparser import PDFSyntaxError
from pdfplumber.utils.exceptions import PdfminerException

from core.exceptions import (
    PdfCorruptError,
    PdfEncryptedError,
    PdfError,
    PdfInvalidFormatError,
    PdfNoTextError,
    PdfProcessingTimeoutError,
    PdfTooLargeError,
    PdfTooManyPagesError,
)
from core.texto import detectar_patrones_inyeccion, limpiar_texto

if TYPE_CHECKING:
    from config.settings import Settings

logger = logging.getLogger(__name__)

FIRMA_PDF = b"%PDF-"
MIME_PDF = "application/pdf"
TAMANO_MINIMO_VISIBLE_PT = 4.0
UMBRAL_BLANCO = 0.95  # componente de color >= 0.95 se considera blanco
MIN_CARACTERES_OCULTOS_AVISO = 5  # evita avisos por un punto o espacio suelto
MIN_INVISIBLES_AVISO = 5
MIN_CARACTERES_TEXTO = 50  # por debajo, se considera que no hay capa de texto

_aviso_magic_emitido = False


@runtime_checkable
class ArchivoConBytes(Protocol):
    """Cualquier objeto con ``getvalue()`` (p. ej. ``UploadedFile`` de Streamlit o ``BytesIO``)."""

    def getvalue(self) -> bytes: ...


@dataclass(frozen=True)
class LimitesPdf:
    """Límites de procesamiento. Los valores por defecto coinciden con ``Settings``."""

    max_bytes: int = 5 * 1024 * 1024
    max_paginas: int = 10
    max_caracteres: int = 30_000
    tiempo_max_segundos: float = 20.0

    @classmethod
    def desde_settings(cls, settings: Settings) -> LimitesPdf:
        return cls(
            max_bytes=settings.pdf_max_bytes,
            max_paginas=settings.pdf_max_paginas,
            max_caracteres=settings.cv_max_caracteres,
            tiempo_max_segundos=settings.pdf_tiempo_max_segundos,
        )


@dataclass(frozen=True)
class DocumentoExtraido:
    """Texto extraído y saneado de un PDF, con información de trazabilidad."""

    texto: str
    num_paginas: int
    sha256: str
    avisos: tuple[str, ...] = ()
    truncado: bool = False
    texto_oculto_detectado: bool = False

    @property
    def num_caracteres(self) -> int:
        return len(self.texto)


# --------------------------------------------------------------------------- #
# API pública
# --------------------------------------------------------------------------- #
def extraer_texto_pdf(archivo: ArchivoConBytes | bytes, limites: LimitesPdf | None = None) -> DocumentoExtraido:
    """Valida un PDF y extrae su texto visible, saneado.

    Args:
        archivo: ``UploadedFile`` de Streamlit, ``BytesIO`` o ``bytes``.
            Se usa ``getvalue()``, que no consume el buffer.
        limites: límites de tamaño, páginas, caracteres y tiempo.

    Raises:
        PdfError: alguna de sus subclases, según el problema detectado.
    """
    limites = limites or LimitesPdf()
    datos = _obtener_bytes(archivo)

    _validar_tamano(datos, limites)
    _validar_firma(datos)
    _validar_mime(datos)

    sha256 = hashlib.sha256(datos).hexdigest()
    texto_bruto, num_paginas, n_diminutos, n_blancos = _extraer(datos, limites)

    texto, n_invisibles = limpiar_texto(texto_bruto)
    if len(texto) < MIN_CARACTERES_TEXTO:
        raise PdfNoTextError(detalle=f"Solo {len(texto)} caracteres extraídos (sha256={sha256[:12]})")

    avisos: list[str] = []
    if n_diminutos >= MIN_CARACTERES_OCULTOS_AVISO:
        avisos.append(
            f"Se han detectado {n_diminutos} caracteres con tamaño inferior a "
            f"{TAMANO_MINIMO_VISIBLE_PT:g} pt (posible texto oculto). Se han excluido del análisis."
        )
    if n_blancos >= MIN_CARACTERES_OCULTOS_AVISO:
        avisos.append(
            f"Se han detectado {n_blancos} caracteres de color blanco sin fondo visible "
            "(posible texto oculto). Se han excluido del análisis; revisa el PDF original."
        )
    if n_invisibles >= MIN_INVISIBLES_AVISO:
        avisos.append(
            f"Se han eliminado {n_invisibles} caracteres invisibles (ancho cero o de control) "
            "que podrían usarse para ocultar instrucciones."
        )
    patrones = detectar_patrones_inyeccion(texto)
    if patrones:
        avisos.append(
            "El texto del CV contiene frases que parecen instrucciones dirigidas a una IA "
            f"({'; '.join(patrones)}). Revisa el CV manualmente."
        )

    truncado = len(texto) > limites.max_caracteres
    if truncado:
        texto = _truncar(texto, limites.max_caracteres)
        avisos.append(
            f"El CV supera los {limites.max_caracteres:,} caracteres; solo se ha analizado la primera parte."
        )

    logger.info(
        "PDF procesado sha256=%s paginas=%d caracteres=%d avisos=%d",
        sha256[:12],
        num_paginas,
        len(texto),
        len(avisos),
    )
    return DocumentoExtraido(
        texto=texto,
        num_paginas=num_paginas,
        sha256=sha256,
        avisos=tuple(avisos),
        truncado=truncado,
        texto_oculto_detectado=(n_diminutos + n_blancos) >= MIN_CARACTERES_OCULTOS_AVISO,
    )


# --------------------------------------------------------------------------- #
# Validaciones previas
# --------------------------------------------------------------------------- #
def _obtener_bytes(archivo: ArchivoConBytes | bytes) -> bytes:
    if isinstance(archivo, (bytes, bytearray, memoryview)):
        return bytes(archivo)
    if isinstance(archivo, ArchivoConBytes):
        return archivo.getvalue()
    raise TypeError("Se esperaba bytes o un objeto con getvalue()")


def _validar_tamano(datos: bytes, limites: LimitesPdf) -> None:
    if not datos:
        raise PdfInvalidFormatError("El archivo está vacío.", detalle="0 bytes")
    if len(datos) > limites.max_bytes:
        max_mb = limites.max_bytes / (1024 * 1024)
        raise PdfTooLargeError(
            f"El PDF supera el tamaño máximo permitido ({max_mb:g} MB).",
            detalle=f"{len(datos)} bytes",
        )


def _validar_firma(datos: bytes) -> None:
    # Se exige la firma al principio del archivo (más estricto que algunos
    # lectores, que la aceptan en los primeros 1024 bytes): evita políglotas.
    if not datos.startswith(FIRMA_PDF):
        raise PdfInvalidFormatError(detalle=f"Firma inicial no válida: {datos[:8]!r}")


def _validar_mime(datos: bytes) -> None:
    """Comprueba el tipo MIME real con libmagic.

    La firma ``%PDF-`` ya se ha validado; si libmagic no está instalada en el
    sistema, se registra un aviso (una vez) y se continúa.
    """
    global _aviso_magic_emitido
    try:
        import magic  # python-magic (Linux/macOS) o python-magic-bin (Windows)

        mime = magic.from_buffer(datos[:8192], mime=True)
    except Exception as exc:  # ImportError si falta libmagic, MagicException…
        if not _aviso_magic_emitido:
            logger.warning(
                "python-magic/libmagic no disponible (%s): se valida solo la firma %%PDF-.",
                type(exc).__name__,
            )
            _aviso_magic_emitido = True
        return
    if mime != MIME_PDF:
        raise PdfInvalidFormatError(detalle=f"MIME detectado: {mime}")


# --------------------------------------------------------------------------- #
# Extracción
# --------------------------------------------------------------------------- #
def _extraer(datos: bytes, limites: LimitesPdf) -> tuple[str, int, int, int]:
    """Devuelve ``(texto, num_paginas, n_caracteres_diminutos, n_caracteres_blancos)``."""
    inicio = time.monotonic()
    try:
        with pdfplumber.open(BytesIO(datos)) as pdf:
            num_paginas = len(pdf.pages)
            if num_paginas == 0:
                raise PdfNoTextError(detalle="El PDF no tiene páginas")
            if num_paginas > limites.max_paginas:
                raise PdfTooManyPagesError(
                    f"El PDF tiene {num_paginas} páginas; el máximo permitido es {limites.max_paginas}.",
                    detalle=f"{num_paginas} páginas",
                )

            partes: list[str] = []
            total_diminutos = 0
            total_blancos = 0
            for numero, pagina in enumerate(pdf.pages, start=1):
                if time.monotonic() - inicio > limites.tiempo_max_segundos:
                    raise PdfProcessingTimeoutError(detalle=f"Superado en la página {numero}")

                ocultos = _clasificar_ocultos(pagina)
                total_diminutos += ocultos.diminutos
                total_blancos += ocultos.blancos

                if ocultos.ids:
                    ids = ocultos.ids
                    pagina = pagina.filter(lambda obj, ids=ids: id(obj) not in ids)
                texto_pagina = pagina.extract_text() or ""
                if texto_pagina.strip():
                    partes.append(f"[Página {numero}]\n{texto_pagina}")

            return "\n\n".join(partes), num_paginas, total_diminutos, total_blancos

    except PdfError:
        raise
    except PDFPasswordIncorrect as exc:
        raise PdfEncryptedError(detalle=type(exc).__name__) from exc
    except PdfminerException as exc:
        causa = exc.args[0] if exc.args else exc
        if isinstance(causa, (PDFPasswordIncorrect, PDFEncryptionError)):
            raise PdfEncryptedError(detalle=type(causa).__name__) from exc
        raise PdfCorruptError(detalle=f"pdfminer: {type(causa).__name__}") from exc
    except (PDFSyntaxError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise PdfCorruptError(detalle=type(exc).__name__) from exc
    except MemoryError as exc:
        raise PdfCorruptError(detalle="MemoryError") from exc


@dataclass(frozen=True)
class _Ocultos:
    ids: frozenset[int]
    diminutos: int
    blancos: int


def _clasificar_ocultos(pagina: Any) -> _Ocultos:
    """Identifica los caracteres que una persona no vería al leer el PDF."""
    chars = pagina.chars
    if not chars:
        return _Ocultos(frozenset(), 0, 0)

    fondos = _fondos(pagina)
    ids: set[int] = set()
    diminutos = 0
    blancos = 0
    for char in chars:
        visible = bool(char.get("text", "").strip())
        tamano = char.get("size") or 0
        if tamano < TAMANO_MINIMO_VISIBLE_PT:
            ids.add(id(char))
            diminutos += visible
        elif _es_blanco(char.get("non_stroking_color")) and not _tiene_fondo(char, fondos):
            ids.add(id(char))
            blancos += visible
    return _Ocultos(frozenset(ids), diminutos, blancos)


def _fondos(pagina: Any) -> list[tuple[float, float, float, float]]:
    """Rectángulos/curvas rellenos de color no blanco e imágenes (posibles fondos oscuros)."""
    cajas: list[tuple[float, float, float, float]] = []
    for figura in list(pagina.rects) + list(pagina.curves):
        if figura.get("fill") and not _es_blanco(figura.get("non_stroking_color")):
            cajas.append((figura["x0"], figura["top"], figura["x1"], figura["bottom"]))
    for imagen in pagina.images:
        cajas.append((imagen["x0"], imagen["top"], imagen["x1"], imagen["bottom"]))
    return cajas


def _tiene_fondo(char: dict[str, Any], fondos: list[tuple[float, float, float, float]]) -> bool:
    cx = (char["x0"] + char["x1"]) / 2
    cy = (char["top"] + char["bottom"]) / 2
    return any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in fondos)


def _es_blanco(color: Any) -> bool:
    """Interpreta colores de pdfminer: gris (1 valor), RGB (3) o CMYK (4)."""
    if color is None:
        return False  # color por defecto: negro
    if isinstance(color, (int, float)):
        valores: tuple[float, ...] = (float(color),)
    elif isinstance(color, (tuple, list)) and color and all(isinstance(v, (int, float)) for v in color):
        valores = tuple(float(v) for v in color)
    else:
        return False  # patrones u otros espacios de color: no se puede asegurar
    if len(valores) in (1, 3):
        return all(v >= UMBRAL_BLANCO for v in valores)
    if len(valores) == 4:  # CMYK: blanco = sin tinta
        return all(v <= 1 - UMBRAL_BLANCO for v in valores)
    return False


def _truncar(texto: str, max_caracteres: int) -> str:
    """Corta en el último salto de línea anterior al límite, si está cerca."""
    recorte = texto[:max_caracteres]
    corte = recorte.rfind("\n")
    if corte > max_caracteres * 0.8:
        recorte = recorte[:corte]
    return recorte.rstrip()
