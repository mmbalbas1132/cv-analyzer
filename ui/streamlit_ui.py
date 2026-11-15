"""Interfaz Streamlit del analizador de CVs.

Principios:
* La UI solo presenta: los umbrales y niveles vienen de ``services.scoring``.
* El resultado se guarda en ``st.session_state``: sobrevive a los reruns
  (descargar, cambiar inputs…) y nunca se vuelve a llamar a la IA sin pulsar
  "Analizar".
* Todo texto generado por el LLM se escapa antes de renderizarlo como Markdown.
* Los errores se muestran con mensajes seguros; el detalle va a los logs.

Multi-LLM (BYOK) y prueba gratuita:
* El usuario elige proveedor (OpenAI, DeepSeek, Gemini) y puede introducir su
  propia API key. La clave vive solo en la sesión del navegador: no se guarda
  en disco, no se cachea entre sesiones y no se escribe en los logs.
* Sin clave propia se usa la del servidor (``.env``) con un máximo de
  ``FREEMIUM_ANALISIS_POR_SESION`` análisis completados por sesión.
"""

from __future__ import annotations

import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any

import streamlit as st

from config.logging_config import configurar_logging
from config.settings import Settings, get_settings
from core.exceptions import ConfigurationError, CVAnalyzerError, LLMAuthenticationError
from core.proveedores import PROVEEDORES, Proveedor, nombre_proveedor
from models.cv_model import ResultadoAnalisis
from services import freemium
from services.cv_evaluator import evaluar_candidato
from services.llm_providers import parece_clave_de_otro_proveedor, resolver_credenciales
from services.pdf_processor import LimitesPdf, extraer_texto_pdf
from services.rate_limiter import LimitadorUso
from services.scoring import clasificar_nivel, desglosar_puntuaciones
from ui.auth import requerir_autenticacion

logger = logging.getLogger(__name__)

CLAVE_RESULTADO = "resultado_analisis"
CLAVE_ERROR = "error_analisis"
CLAVE_ID_FORMULARIO = "id_formulario"
CLAVE_PROVEEDOR = "proveedor_ia"
CLAVE_ERROR_API_KEY = "error_api_key"
PREFIJO_CLAVE_API = "api_key_"  # un campo por proveedor: una clave nunca se envía a otro proveedor

_PLACEHOLDER_PUESTO = """Ejemplo:

Puesto: Desarrollador Frontend Senior

Requisitos obligatorios:
- 3+ años de experiencia en desarrollo frontend
- Dominio de React.js y JavaScript/TypeScript
- HTML5, CSS3 y frameworks CSS (Bootstrap, Tailwind)
- Herramientas de build (Webpack, Vite)

Requisitos deseables:
- Next.js o similares
- Testing (Jest, Cypress)
- Metodologías ágiles
- Inglés intermedio-alto

Responsabilidades:
- Desarrollo de interfaces responsivas
- Colaboración con diseño y backend
- Optimización de rendimiento"""

_ESCAPE_MARKDOWN = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~:$])")


@dataclass(frozen=True)
class EstadoAcceso:
    """Qué puede hacer el usuario ahora mismo con el proveedor elegido."""

    puede_analizar: bool
    usa_clave_propia: bool
    restantes: int | None  # análisis gratuitos restantes (None si usa su clave)
    motivo_bloqueo: str | None = None


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
def md(texto: Any) -> str:
    """Escapa Markdown (y la sintaxis propia de Streamlit) en texto no confiable."""
    return _ESCAPE_MARKDOWN.sub(r"\\\1", str(texto))


@st.cache_resource(show_spinner=False)
def _obtener_limitador(max_peticiones: int, ventana_segundos: int) -> LimitadorUso:
    """Un único limitador compartido por todas las sesiones del proceso."""
    return LimitadorUso(max_peticiones, ventana_segundos)


def _inicializar_estado() -> None:
    st.session_state.setdefault(CLAVE_ID_FORMULARIO, 0)


def _limpiar() -> None:
    """Callback de "Limpiar": nuevas claves de widget = inputs vacíos."""
    st.session_state[CLAVE_ID_FORMULARIO] += 1
    st.session_state.pop(CLAVE_RESULTADO, None)
    st.session_state.pop(CLAVE_ERROR, None)


def _borrar_error_api_key() -> None:
    st.session_state.pop(CLAVE_ERROR_API_KEY, None)


def calcular_estado_acceso(proveedor: Proveedor, clave_usuario: str, settings: Settings) -> EstadoAcceso:
    """Decide si se puede analizar y por qué no (función pura salvo la lectura de la sesión)."""
    if clave_usuario.strip():
        return EstadoAcceso(puede_analizar=True, usa_clave_propia=True, restantes=None)
    nombre = nombre_proveedor(proveedor)
    if not settings.tiene_prueba_gratuita(proveedor):
        return EstadoAcceso(
            puede_analizar=False,
            usa_clave_propia=False,
            restantes=None,
            motivo_bloqueo=f"{nombre} no tiene prueba gratuita. Introduce tu API key para analizar.",
        )
    restantes = freemium.usos_restantes(st.session_state, settings.freemium_analisis_por_sesion)
    if restantes <= 0:
        return EstadoAcceso(
            puede_analizar=False,
            usa_clave_propia=False,
            restantes=0,
            motivo_bloqueo="Has agotado los análisis gratuitos. Introduce tu API key para continuar.",
        )
    return EstadoAcceso(puede_analizar=True, usa_clave_propia=False, restantes=restantes)


# --------------------------------------------------------------------------- #
# Página principal
# --------------------------------------------------------------------------- #
def main() -> None:
    st.set_page_config(
        page_title="Evaluación de CVs con IA",
        page_icon="📄",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    try:
        settings = get_settings()
    except ConfigurationError as exc:
        st.error(f"⚙️ {exc.mensaje_usuario}")
        st.stop()

    configurar_logging(settings.log_level)
    usuario = requerir_autenticacion(settings)
    _inicializar_estado()
    limitador = _obtener_limitador(settings.limite_analisis_por_usuario, settings.ventana_limite_segundos)

    proveedor, clave_usuario = _barra_lateral(usuario, settings)
    acceso = calcular_estado_acceso(proveedor, clave_usuario, settings)
    _estado_en_barra_lateral(acceso, settings)

    _mostrar_cabecera()
    col_entrada, col_resultado = st.columns([1, 1], gap="large")

    with col_entrada:
        archivo, descripcion, analizar = _formulario_entrada(settings, acceso)

    with col_resultado:
        st.header("📊 Resultado del análisis")
        if analizar and acceso.puede_analizar:
            if _ejecutar_analisis(archivo, descripcion, usuario, limitador, settings, proveedor, clave_usuario):
                st.rerun()  # refresca contador gratuito y estado del botón
        _mostrar_estado_resultados()


def _mostrar_cabecera() -> None:
    st.title("📄 Evaluación de CVs con IA")
    st.markdown(
        "Analiza el ajuste de un currículum a un puesto concreto. La IA puntúa cada criterio "
        "y la aplicación calcula el porcentaje de forma transparente. "
        "**La evaluación es orientativa: la decisión final corresponde siempre a una persona.**"
    )
    st.divider()


# --------------------------------------------------------------------------- #
# Barra lateral: usuario, proveedor, API key y prueba gratuita
# --------------------------------------------------------------------------- #
def _barra_lateral(usuario: str, settings: Settings) -> tuple[Proveedor, str]:
    with st.sidebar:
        st.markdown(f"👤 **{md(usuario)}**")
        if settings.auth_habilitada:
            st.button("Cerrar sesión", on_click=st.logout, width="stretch")
        st.divider()

        st.subheader("🤖 Proveedor de IA")
        opciones = list(Proveedor)
        proveedor = st.selectbox(
            "Proveedor",
            opciones,
            index=opciones.index(settings.proveedor_por_defecto),
            format_func=nombre_proveedor,
            key=CLAVE_PROVEEDOR,
            on_change=_borrar_error_api_key,
        )
        info = PROVEEDORES[proveedor]
        clave_usuario = (
            st.text_input(
                f"Tu API key de {info.nombre} (opcional)",
                type="password",
                key=f"{PREFIJO_CLAVE_API}{proveedor.value}",
                placeholder="Déjala vacía para usar la prueba gratuita",
                help="Se usa solo durante esta sesión: no se guarda en disco ni aparece en los logs.",
                on_change=_borrar_error_api_key,
            )
            or ""
        )
        st.caption(f"[Conseguir una API key de {info.nombre}]({info.url_claves}) · Modelo: `{settings.modelo(proveedor)}`")

        if clave_usuario and parece_clave_de_otro_proveedor(clave_usuario, proveedor):
            st.caption(f"⚠️ Esta clave no tiene el formato habitual de {info.nombre}. Comprueba el proveedor elegido.")
        if error_clave := st.session_state.get(CLAVE_ERROR_API_KEY):
            st.error(error_clave, icon="🔑")

    return proveedor, clave_usuario


def _estado_en_barra_lateral(acceso: EstadoAcceso, settings: Settings) -> None:
    with st.sidebar:
        if acceso.usa_clave_propia:
            st.success("Usando tu API key: sin límite de prueba.", icon="🔑")
        elif acceso.restantes is not None and acceso.restantes > 0:
            limite = settings.freemium_analisis_por_sesion
            st.info(f"**Prueba gratuita:** te quedan {acceso.restantes} de {limite} análisis.", icon="🎁")
            st.progress(acceso.restantes / limite)
        if acceso.motivo_bloqueo:
            st.warning(acceso.motivo_bloqueo, icon="🔒")

        st.divider()
        st.caption(
            "🔐 **Privacidad:** el texto del CV se envía al proveedor de IA elegido para su análisis y no se "
            "almacena en esta aplicación. Informa a los candidatos del uso de IA en el proceso."
        )


# --------------------------------------------------------------------------- #
# Entrada
# --------------------------------------------------------------------------- #
def _formulario_entrada(settings: Settings, acceso: EstadoAcceso) -> tuple[Any, str, bool]:
    st.header("📋 Datos de entrada")
    id_form = st.session_state[CLAVE_ID_FORMULARIO]
    max_mb = settings.pdf_max_bytes / (1024 * 1024)

    with st.form(key="formulario_analisis", border=False):
        archivo = st.file_uploader(
            "**1. CV del candidato (PDF)**",
            type=["pdf"],
            key=f"cv_{id_form}",
            help=f"PDF con texto seleccionable (no escaneado). Máximo {max_mb:g} MB y "
            f"{settings.pdf_max_paginas} páginas.",
        )
        descripcion = st.text_area(
            "**2. Descripción del puesto**",
            key=f"puesto_{id_form}",
            height=280,
            max_chars=settings.puesto_max_caracteres,
            placeholder=_PLACEHOLDER_PUESTO,
            help="Incluye requisitos obligatorios y deseables, responsabilidades y tecnologías.",
        )
        col_analizar, col_limpiar = st.columns(2)
        analizar = col_analizar.form_submit_button(
            "🔍 Analizar candidato",
            type="primary",
            width="stretch",
            disabled=not acceso.puede_analizar,
        )
        col_limpiar.form_submit_button("🗑️ Limpiar", on_click=_limpiar, width="stretch")

    if acceso.motivo_bloqueo:
        st.caption(f"🔒 {acceso.motivo_bloqueo}")
    return archivo, descripcion or "", analizar


def _ejecutar_analisis(
    archivo: Any,
    descripcion: str,
    usuario: str,
    limitador: LimitadorUso,
    settings: Settings,
    proveedor: Proveedor,
    clave_usuario: str,
) -> bool:
    """Ejecuta el análisis y guarda el resultado (o el error) en la sesión.

    Returns:
        ``True`` si el análisis se completó (la página debe refrescarse).
    """
    st.session_state.pop(CLAVE_RESULTADO, None)
    st.session_state.pop(CLAVE_ERROR, None)
    _borrar_error_api_key()

    if archivo is None:
        st.session_state[CLAVE_ERROR] = "Sube el CV del candidato en formato PDF."
        return False
    if len(descripcion.strip()) < settings.puesto_min_caracteres:
        st.session_state[CLAVE_ERROR] = (
            f"Describe el puesto con al menos {settings.puesto_min_caracteres} caracteres "
            "(requisitos, responsabilidades y tecnologías)."
        )
        return False

    estado = st.status("Analizando candidato…", expanded=True)
    credenciales = None
    try:
        with estado:
            credenciales = resolver_credenciales(proveedor, clave_usuario, settings)
            if credenciales.es_prueba_gratuita:
                freemium.comprobar_disponible(st.session_state, settings.freemium_analisis_por_sesion)

            st.write("📄 Validando el PDF y extrayendo el texto…")
            documento = extraer_texto_pdf(archivo, LimitesPdf.desde_settings(settings))
            st.write(f"✅ {documento.num_paginas} página(s) · {documento.num_caracteres:,} caracteres")

            if credenciales.es_prueba_gratuita:
                limitador.consumir(usuario)  # tope por usuario/global de la clave del servidor
            st.write(f"🤖 Evaluando con {credenciales.nombre_proveedor} (puede tardar unos segundos)…")
            resultado = evaluar_candidato(documento, descripcion, settings, credenciales)

            if credenciales.es_prueba_gratuita:
                freemium.registrar_uso(st.session_state)  # solo cuentan los análisis completados
        estado.update(label="Análisis completado", state="complete", expanded=False)
        st.session_state[CLAVE_RESULTADO] = resultado
        logger.info(
            "Análisis realizado por %s (proveedor=%s, origen_clave=%s, sha256=%s)",
            usuario,
            credenciales.proveedor.value,
            credenciales.origen,
            documento.sha256[:12],
        )
        return True

    except CVAnalyzerError as exc:
        logger.info("Análisis no completado: %s (%s)", type(exc).__name__, exc.detalle or "-")
        estado.update(label="No se ha podido completar el análisis", state="error", expanded=False)
        st.session_state[CLAVE_ERROR] = exc.mensaje_usuario
        if isinstance(exc, LLMAuthenticationError) and credenciales is not None and not credenciales.es_prueba_gratuita:
            st.session_state[CLAVE_ERROR_API_KEY] = "Clave rechazada por el proveedor."
        return False

    except Exception:
        referencia = uuid.uuid4().hex[:8]
        logger.exception("Error inesperado durante el análisis [ref=%s]", referencia)
        estado.update(label="Error inesperado", state="error", expanded=False)
        st.session_state[CLAVE_ERROR] = (
            f"Se ha producido un error inesperado. Si persiste, indica esta referencia: {referencia}"
        )
        return False


# --------------------------------------------------------------------------- #
# Resultados
# --------------------------------------------------------------------------- #
def _mostrar_estado_resultados() -> None:
    error = st.session_state.get(CLAVE_ERROR)
    resultado: ResultadoAnalisis | None = st.session_state.get(CLAVE_RESULTADO)

    if error:
        st.error(f"❌ {error}")
    if resultado is not None:
        mostrar_resultados(resultado)
    elif not error:
        st.info(
            "👈 **Cómo usarlo**\n\n"
            "1. Elige el proveedor de IA en la barra lateral (y, si quieres, tu API key).\n"
            "2. Sube un CV en PDF.\n"
            "3. Describe el puesto con detalle.\n"
            "4. Pulsa **Analizar candidato**.\n\n"
            "**Consejos:** usa PDFs con texto seleccionable e incluye requisitos obligatorios y deseables."
        )


def mostrar_resultados(resultado: ResultadoAnalisis) -> None:
    """Muestra el resultado de forma estructurada (escapando el texto del LLM)."""
    analisis = resultado.analisis
    nivel = clasificar_nivel(resultado.porcentaje_ajuste)

    # --- Avisos de seguridad ---------------------------------------------------
    if analisis.posible_manipulacion:
        detalle = f" {md(analisis.detalle_manipulacion)}" if analisis.detalle_manipulacion else ""
        st.warning(
            f"**La IA ha detectado un posible intento de manipulación.**{detalle}\n\n"
            "Revisa el CV original antes de tomar cualquier decisión.",
            icon="⚠️",
        )
    for aviso in resultado.avisos:
        st.warning(aviso, icon="🔎")

    # --- Puntuación global -----------------------------------------------------
    st.subheader("🎯 Evaluación principal")
    col_metrica, col_nivel = st.columns([1, 2], vertical_alignment="center")
    col_metrica.metric("Ajuste al puesto", f"{resultado.porcentaje_ajuste} %", border=True)
    with col_nivel:
        st.markdown(f"### :{nivel.color}[{nivel.etiqueta}]")
        st.caption(nivel.resumen)

    with st.expander("🧮 Desglose de la puntuación", expanded=True):
        for fila in desglosar_puntuaciones(analisis.puntuaciones):
            st.markdown(
                f"**{fila.etiqueta}** · peso {fila.peso} % · **{fila.puntuacion}/10** "
                f"→ {fila.aportacion:.1f} puntos"
            )
            st.progress(fila.puntuacion / 10)
            st.caption(md(fila.justificacion))
        st.caption(
            "Porcentaje = Σ(peso × puntuación) / 10. Lo calcula la aplicación a partir de las "
            "puntuaciones de la IA, no la IA directamente."
        )

    st.divider()

    # --- Perfil ----------------------------------------------------------------
    st.subheader("👤 Perfil del candidato")
    col1, col2 = st.columns(2)
    with col1:
        st.info(f"**👨‍💼 Nombre:** {md(analisis.nombre_candidato)}")
        st.info(f"**⏱️ Experiencia relevante:** {analisis.experiencia_anios} años")
    with col2:
        st.info(f"**🎓 Formación:** {md(analisis.educacion)}")

    st.subheader("💼 Experiencia relevante")
    st.markdown(md(analisis.experiencia_relevante))

    st.subheader("🛠️ Habilidades clave")
    columnas = st.columns(3)
    for indice, habilidad in enumerate(analisis.habilidades_clave):
        columnas[indice % 3].success(md(habilidad), icon="✅")

    st.divider()

    col_fortalezas, col_mejoras = st.columns(2)
    with col_fortalezas:
        st.subheader("💪 Fortalezas")
        for indice, fortaleza in enumerate(analisis.fortalezas, 1):
            st.markdown(f"**{indice}\\.** {md(fortaleza)}")
    with col_mejoras:
        st.subheader("📈 Áreas de desarrollo")
        for indice, area in enumerate(analisis.areas_mejora, 1):
            st.markdown(f"**{indice}\\.** {md(area)}")

    st.divider()

    # --- Sugerencia (no decisión) ---------------------------------------------
    st.subheader("📋 Sugerencia")
    alerta = getattr(st, nivel.tipo_alerta)
    alerta(f"**{nivel.etiqueta} ({resultado.porcentaje_ajuste} %)**\n\n{nivel.sugerencia}")
    st.caption(
        "⚖️ Esta evaluación automatizada es orientativa y puede contener errores o sesgos. "
        "No debe usarse como única base para descartar a un candidato: la decisión corresponde "
        "a una persona que revise el CV."
    )

    # --- Exportación y metadatos ----------------------------------------------
    st.download_button(
        "💾 Descargar análisis (JSON)",
        data=resultado.model_dump_json(indent=2),
        file_name=_nombre_archivo_exportacion(resultado),
        mime="application/json",
        on_click="ignore",  # no provoca rerun
        width="stretch",
    )
    meta = resultado.metadatos
    origen = "tu API key" if meta.origen_clave == "usuario" else "prueba gratuita"
    with st.expander("ℹ️ Detalles técnicos"):
        st.caption(
            f"Proveedor: {nombre_proveedor(meta.proveedor)} ({origen}) · Modelo: `{meta.modelo}` · "
            f"Prompt v{meta.version_prompt} · Intentos: {meta.intentos_llm} · "
            f"Tokens: {meta.tokens_entrada or '-'} entrada / {meta.tokens_salida or '-'} salida · "
            f"Páginas: {meta.paginas_cv} · SHA-256: `{meta.sha256_cv[:16]}…` · "
            f"Fecha (UTC): {meta.fecha_utc:%Y-%m-%d %H:%M}"
        )


def _nombre_archivo_exportacion(resultado: ResultadoAnalisis) -> str:
    """Nombre de archivo seguro: solo ASCII alfanumérico y guiones."""
    nombre = unicodedata.normalize("NFKD", resultado.analisis.nombre_candidato)
    nombre = nombre.encode("ascii", "ignore").decode("ascii")
    nombre = re.sub(r"[^A-Za-z0-9]+", "_", nombre).strip("_")[:40] or "candidato"
    return f"analisis_cv_{nombre}_{resultado.metadatos.fecha_utc:%Y%m%d_%H%M}.json"
