"""Autenticación con ``st.login()`` (OIDC) y autorización por lista de acceso.

* Autenticación: la delega Streamlit en un proveedor OIDC (Google, Microsoft
  Entra ID, Auth0, Keycloak…) configurado en ``.streamlit/secrets.toml``.
* Autorización: autenticarse NO basta. Solo entran los emails o dominios
  listados en ``AUTH_EMAILS_PERMITIDOS`` / ``AUTH_DOMINIOS_PERMITIDOS``.
  Si ambas listas están vacías, no entra nadie (fail-closed).
"""

from __future__ import annotations

import logging

import streamlit as st

from config.settings import Settings

logger = logging.getLogger(__name__)

USUARIO_DESARROLLO = "desarrollo@localhost"


def esta_autorizado(email: str | None, settings: Settings) -> bool:
    """Comprueba si un email está en la lista de acceso."""
    if not email or "@" not in email:
        return False
    email = email.strip().lower()
    if email in settings.emails_permitidos:
        return True
    return email.rpartition("@")[2] in settings.dominios_permitidos


def _auth_configurada() -> bool:
    try:
        return "auth" in st.secrets
    except Exception:  # no existe secrets.toml o es inválido
        return False


def requerir_autenticacion(settings: Settings) -> str:
    """Bloquea la app hasta que haya un usuario autenticado y autorizado.

    Returns:
        Email del usuario (se usa como clave del límite de uso y en los logs).
    """
    if not settings.auth_habilitada:
        st.sidebar.warning("🔓 Autenticación DESACTIVADA. Úsalo solo en desarrollo local.", icon="⚠️")
        return USUARIO_DESARROLLO

    if not _auth_configurada():
        logger.error("AUTH_HABILITADA=true pero falta la sección [auth] en .streamlit/secrets.toml")
        st.error(
            "🔒 La autenticación no está configurada. Falta la sección `[auth]` en "
            "`.streamlit/secrets.toml` (consulta `secrets.toml.example`)."
        )
        st.stop()

    if not settings.emails_permitidos and not settings.dominios_permitidos:
        logger.error("Lista de acceso vacía: define AUTH_EMAILS_PERMITIDOS o AUTH_DOMINIOS_PERMITIDOS")
        st.error("🔒 No hay usuarios autorizados configurados. Contacta con el administrador.")
        st.stop()

    if not st.user.get("is_logged_in"):  # .get: fail-closed si falta el campo
        _pantalla_login()
        st.stop()

    email = (st.user.get("email") or "").strip().lower()
    email_verificado = st.user.get("email_verified")

    if email_verificado is False or not esta_autorizado(email, settings):
        logger.warning("Acceso denegado para %s (verificado=%s)", email or "<sin email>", email_verificado)
        st.error(f"🚫 La cuenta **{email or 'desconocida'}** no tiene acceso a esta aplicación.")
        st.button("Cerrar sesión", on_click=st.logout)
        st.stop()

    return email


def _pantalla_login() -> None:
    _, centro, _ = st.columns([1, 2, 1])
    with centro:
        st.title("📄 Evaluación de CVs con IA")
        st.markdown("Acceso restringido a usuarios autorizados. Inicia sesión con tu cuenta corporativa.")
        st.button("🔐 Iniciar sesión", type="primary", on_click=st.login, width="stretch")
