"""Jerarquía de excepciones de la aplicación.

Cada excepción tiene dos mensajes:

* ``mensaje_usuario``: texto seguro y comprensible para mostrar en la UI.
* ``detalle``: información técnica que solo debe ir a los logs.

Nunca se devuelven resultados "falsos" ante un error: siempre se lanza una
de estas excepciones para que la capa de presentación decida qué mostrar.
"""

from __future__ import annotations


class CVAnalyzerError(Exception):
    """Excepción base de la aplicación."""

    mensaje_usuario: str = "Se ha producido un error inesperado. Inténtalo de nuevo."

    def __init__(self, mensaje_usuario: str | None = None, *, detalle: str | None = None) -> None:
        if mensaje_usuario:
            self.mensaje_usuario = mensaje_usuario
        self.detalle = detalle
        super().__init__(detalle or self.mensaje_usuario)


# --------------------------------------------------------------------------- #
# Configuración y entrada
# --------------------------------------------------------------------------- #
class ConfigurationError(CVAnalyzerError):
    mensaje_usuario = "La aplicación no está bien configurada. Contacta con el administrador."


class InvalidInputError(CVAnalyzerError):
    mensaje_usuario = "Los datos introducidos no son válidos."


class ApiKeyRequiredError(CVAnalyzerError):
    """El proveedor elegido no tiene prueba gratuita y el usuario no ha dado su clave."""

    mensaje_usuario = "Introduce tu API key en la barra lateral para analizar con este proveedor."


class FreemiumExhaustedError(CVAnalyzerError):
    """Se han agotado los análisis gratuitos de la sesión."""

    def __init__(self, limite: int) -> None:
        self.limite = limite
        super().__init__(
            f"Has agotado los {limite} análisis gratuitos de esta sesión. "
            "Introduce tu propia API key en la barra lateral para seguir analizando."
        )


class RateLimitExceededError(CVAnalyzerError):
    """Se ha superado el número de análisis permitidos en la ventana de tiempo."""

    def __init__(self, segundos_espera: int, limite: int) -> None:
        self.segundos_espera = max(1, int(segundos_espera))
        self.limite = limite
        minutos = max(1, round(self.segundos_espera / 60))
        super().__init__(
            f"Se ha alcanzado el límite de {limite} análisis gratuitos del servidor. "
            f"Introduce tu propia API key o inténtalo de nuevo en unos {minutos} min."
        )


# --------------------------------------------------------------------------- #
# Procesamiento de PDF
# --------------------------------------------------------------------------- #
class PdfError(CVAnalyzerError):
    mensaje_usuario = "No se ha podido procesar el PDF."


class PdfTooLargeError(PdfError):
    mensaje_usuario = "El PDF supera el tamaño máximo permitido."


class PdfInvalidFormatError(PdfError):
    mensaje_usuario = "El archivo no es un PDF válido."


class PdfTooManyPagesError(PdfError):
    mensaje_usuario = "El PDF tiene demasiadas páginas para ser un CV."


class PdfEncryptedError(PdfError):
    mensaje_usuario = "El PDF está protegido con contraseña. Sube una versión sin protección."


class PdfCorruptError(PdfError):
    mensaje_usuario = "El PDF está dañado o tiene una estructura no válida."


class PdfNoTextError(PdfError):
    mensaje_usuario = (
        "No se ha encontrado texto en el PDF. Parece un documento escaneado o formado solo "
        "por imágenes; sube un PDF con texto seleccionable."
    )


class PdfProcessingTimeoutError(PdfError):
    mensaje_usuario = "El PDF tarda demasiado en procesarse. Prueba a exportarlo de nuevo."


# --------------------------------------------------------------------------- #
# Evaluación con el LLM
# --------------------------------------------------------------------------- #
class EvaluationError(CVAnalyzerError):
    mensaje_usuario = "No se ha podido completar la evaluación con IA. Inténtalo de nuevo."


class LLMAuthenticationError(EvaluationError):
    mensaje_usuario = "El servicio de IA ha rechazado las credenciales. Contacta con el administrador."


class LLMQuotaExceededError(EvaluationError):
    mensaje_usuario = "Se ha agotado la cuota del servicio de IA. Contacta con el administrador."


class LLMRateLimitError(EvaluationError):
    mensaje_usuario = "El servicio de IA está saturado en este momento. Espera un minuto y reinténtalo."


class LLMTimeoutError(EvaluationError):
    mensaje_usuario = "El servicio de IA ha tardado demasiado en responder. Inténtalo de nuevo."


class LLMConnectionError(EvaluationError):
    mensaje_usuario = "No se ha podido conectar con el servicio de IA. Revisa la conexión e inténtalo de nuevo."


class LLMInputTooLongError(EvaluationError):
    mensaje_usuario = "El CV o la descripción del puesto son demasiado largos para analizarlos."


class LLMModelNotFoundError(EvaluationError):
    mensaje_usuario = "El modelo de IA configurado no está disponible. Contacta con el administrador."


class LLMResponseError(EvaluationError):
    mensaje_usuario = "La IA ha devuelto una respuesta no válida. Inténtalo de nuevo."


class LLMServiceError(EvaluationError):
    mensaje_usuario = "El servicio de IA ha devuelto un error. Inténtalo de nuevo más tarde."
