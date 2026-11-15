"""Tests de la interfaz con streamlit.testing (sin navegador ni llamadas a OpenAI)."""

from datetime import datetime, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from config.settings import get_settings
from models.cv_model import MetadatosAnalisis, ResultadoAnalisis
from tests.conftest import analisis_ejemplo
from services.freemium import CLAVE_USOS
from ui.streamlit_ui import CLAVE_ERROR, CLAVE_ERROR_API_KEY, CLAVE_ID_FORMULARIO, CLAVE_RESULTADO

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-ui-servidor-123456")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("AUTH_HABILITADA", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _resultado(**cambios) -> ResultadoAnalisis:
    return ResultadoAnalisis(
        analisis=analisis_ejemplo(**cambios),
        porcentaje_ajuste=75,
        nivel="BUENO",
        avisos=["Se han detectado 40 caracteres con tamaño inferior a 4 pt"],
        metadatos=MetadatosAnalisis(
            fecha_utc=datetime(2026, 11, 15, 10, 0, tzinfo=timezone.utc),
            modelo="gpt-4o-mini",
            version_prompt="2.0.0",
            sha256_cv="b" * 64,
            paginas_cv=2,
            tokens_entrada=1000,
            tokens_salida=200,
        ),
    )


def _app() -> AppTest:
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    return at


def test_pantalla_inicial():
    at = _app()
    assert at.title[0].value == "📄 Evaluación de CVs con IA"
    assert any("Cómo usarlo" in i.value for i in at.info)
    assert any("DESACTIVADA" in w.value for w in at.sidebar.warning)
    assert at.sidebar.selectbox[0].options == ["OpenAI", "DeepSeek", "Google Gemini"]
    assert any("te quedan 2 de 2" in i.value for i in at.sidebar.info)
    assert not at.button[0].disabled


def test_analizar_sin_archivo_muestra_error():
    at = _app()
    at.text_area[0].input("Desarrollador backend con Python, Django y PostgreSQL. 5 años de experiencia.")
    at.button[0].click().run()  # "Analizar candidato"
    assert not at.exception
    assert any("Sube el CV" in e.value for e in at.error)
    assert any("te quedan 2 de 2" in i.value for i in at.sidebar.info)  # no se consume la prueba


def test_resultados_se_muestran_y_son_coherentes():
    at = _app()
    at.session_state[CLAVE_RESULTADO] = _resultado(
        posible_manipulacion=True,
        detalle_manipulacion="Instrucciones ocultas [pincha](https://evil.example)",
        nombre_candidato="Ana **García**",
    )
    at.run()
    assert not at.exception, at.exception

    assert at.metric[0].value == "75 %"
    assert not at.metric[0].delta  # sin delta engañoso (antes: flecha verde con "🔴 BAJO")
    markdown = " ".join(m.value for m in at.markdown)
    assert ":blue[Buen ajuste]" in markdown
    # Un único nivel en toda la pantalla: la sugerencia coincide con la métrica
    assert any("Buen ajuste (75 %)" in i.value for i in at.info)
    assert not any("Ajuste excelente" in s.value or "Ajuste bajo" in s.value for s in [*at.success, *at.error])
    # Avisos de manipulación y del documento
    avisos = " ".join(w.value for w in at.warning)
    assert "posible intento de manipulación" in avisos
    assert "4 pt" in avisos
    # El texto del LLM se escapa: el enlace no es Markdown activo
    assert r"\[pincha\]\(https\:" in avisos
    assert any(r"Ana \*\*García\*\*" in i.value for i in at.info)


def test_resultado_persiste_tras_rerun():
    at = _app()
    at.session_state[CLAVE_RESULTADO] = _resultado()
    at.run()
    at.run()  # cualquier interacción provoca un rerun
    assert at.metric[0].value == "75 %"


def test_limpiar_resetea_estado_e_inputs():
    at = _app()
    at.text_area[0].input("Texto de prueba para el puesto con más de cincuenta caracteres de longitud.")
    at.session_state[CLAVE_RESULTADO] = _resultado()
    at.session_state[CLAVE_ERROR] = "error previo"
    at.run()
    id_antes = at.session_state[CLAVE_ID_FORMULARIO]

    at.button[1].click().run()  # "Limpiar"
    assert not at.exception
    assert at.session_state[CLAVE_ID_FORMULARIO] == id_antes + 1
    assert CLAVE_RESULTADO not in at.session_state
    assert CLAVE_ERROR not in at.session_state
    assert at.text_area[0].value == ""
    assert not at.main.metric


def test_configuracion_invalida_muestra_error(monkeypatch, tmp_path):
    from config.settings import Settings

    monkeypatch.setenv("LOG_LEVEL", "DEBUGS")
    monkeypatch.setitem(Settings.model_config, "env_file", tmp_path / "no_existe.env")
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    assert not at.exception
    assert "LOG_LEVEL" in at.error[0].value
    assert not at.text_area  # la app no continúa


# --- Multi-LLM (BYOK) y prueba gratuita -------------------------------------
def test_prueba_gratuita_agotada_bloquea_el_boton():
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state[CLAVE_USOS] = 2
    at.run()
    assert not at.exception
    assert at.button[0].disabled  # "Analizar candidato"
    assert any("agotado los análisis gratuitos" in w.value for w in at.sidebar.warning)
    assert not at.button[1].disabled  # "Limpiar" sigue disponible


def test_con_clave_propia_se_desbloquea_sin_limite():
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state[CLAVE_USOS] = 2
    at.run()
    at.sidebar.text_input(key="api_key_openai").input("sk-clave-del-usuario-1234567890").run()
    assert not at.exception
    assert not at.button[0].disabled
    assert any("Usando tu API key" in s.value for s in at.sidebar.success)
    assert not any("agotado" in w.value for w in at.sidebar.warning)


def test_proveedor_sin_prueba_gratuita_exige_clave():
    at = _app()
    at.sidebar.selectbox(key="proveedor_ia").select("deepseek").run()
    assert not at.exception
    assert at.button[0].disabled
    assert any("DeepSeek no tiene prueba gratuita" in w.value for w in at.sidebar.warning)
    assert at.sidebar.text_input(key="api_key_deepseek").label == "Tu API key de DeepSeek (opcional)"


def test_cada_proveedor_tiene_su_propio_campo_de_clave():
    """Cambiar de proveedor nunca envía la clave de OpenAI a DeepSeek o Gemini."""
    at = _app()
    at.sidebar.text_input(key="api_key_openai").input("sk-clave-del-usuario-1234567890").run()
    at.sidebar.selectbox(key="proveedor_ia").select("gemini").run()
    assert not at.exception
    assert at.sidebar.text_input(key="api_key_gemini").value == ""


def test_aviso_si_la_clave_parece_de_otro_proveedor():
    at = _app()
    at.sidebar.text_input(key="api_key_openai").input("AIzaSyClaveDeGoogle1234567890abc").run()
    assert any("formato habitual de OpenAI" in c.value for c in at.sidebar.caption)


def test_error_de_clave_se_muestra_en_la_barra_lateral_y_se_borra_al_editar():
    at = AppTest.from_file(APP, default_timeout=30)
    at.session_state[CLAVE_ERROR_API_KEY] = "Clave rechazada por el proveedor."
    at.run()
    assert any("Clave rechazada" in e.value for e in at.sidebar.error)
    at.sidebar.text_input(key="api_key_openai").input("sk-otra-clave-del-usuario-123456").run()
    assert not at.sidebar.error


def test_auth_activada_sin_configurar_bloquea(monkeypatch):
    monkeypatch.setenv("AUTH_HABILITADA", "true")
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    assert not at.exception
    assert "[auth]" in at.error[0].value or "auth" in at.error[0].value
    assert not at.text_area


def test_auth_activada_muestra_login(monkeypatch):
    monkeypatch.setenv("AUTH_HABILITADA", "true")
    monkeypatch.setenv("AUTH_EMAILS_PERMITIDOS", "ana@empresa.com")
    at = AppTest.from_file(APP, default_timeout=30)
    at.secrets["auth"] = {
        "redirect_uri": "http://localhost:8501/oauth2callback",
        "cookie_secret": "x" * 40,
        "client_id": "id",
        "client_secret": "secret",
        "server_metadata_url": "https://accounts.google.com/.well-known/openid-configuration",
    }
    at.run()
    assert not at.exception, at.exception
    assert any("Iniciar sesión" in b.label for b in at.button)
    assert not at.text_area  # el formulario no se muestra sin sesión
