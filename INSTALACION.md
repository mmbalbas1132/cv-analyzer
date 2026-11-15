# 🛠️ Guía de instalación

Guía para desarrolladores: instalar, configurar, ejecutar y probar **CV Analyzer** en local.

## Índice

1. [Requisitos previos](#1-requisitos-previos)
2. [Clonar el repositorio](#2-clonar-el-repositorio)
3. [Crear el entorno virtual](#3-crear-el-entorno-virtual)
4. [Instalar las dependencias](#4-instalar-las-dependencias)
5. [Configurar el archivo `.env`](#5-configurar-el-archivo-env)
6. [Configurar el acceso (login)](#6-configurar-el-acceso-login)
7. [Ejecutar la aplicación](#7-ejecutar-la-aplicación)
8. [Ejecutar los tests](#8-ejecutar-los-tests)
9. [Solución de problemas](#9-solución-de-problemas)
10. [Antes de publicarla](#10-antes-de-publicarla)

---

## 1. Requisitos previos

| Requisito | Detalle |
|---|---|
| **Python 3.11 o superior** | Probado con 3.13 y 3.14. La 3.10 **no** es compatible (`enum.StrEnum`). |
| **Git** | Para clonar el repositorio. |
| **API key** (opcional) | De [OpenAI](https://platform.openai.com/api-keys), [DeepSeek](https://platform.deepseek.com/api_keys) o [Google Gemini](https://aistudio.google.com/apikey). Las claves que pongas en `.env` alimentan la **prueba gratuita**. Si no pones ninguna, la app funciona solo con las claves que introduzca cada usuario (BYOK). |
| **libmagic** | Detecta el tipo real de los archivos subidos. En **Windows** viene incluida en `python-magic-bin` y no hay que hacer nada. En **Linux**: `sudo apt install libmagic1`. En **macOS**: `brew install libmagic`. |

## 2. Clonar el repositorio

```bash
git clone https://github.com/mmbalbas1132/cv-analyzer.git
cd cv-analyzer
```

## 3. Crear el entorno virtual

**Windows (PowerShell)**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

> Si PowerShell bloquea el script: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

**Linux / macOS**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

## 4. Instalar las dependencias

```bash
pip install --upgrade pip
pip install -r requirements.txt          # ejecución
pip install -r requirements-dev.txt      # + pytest y reportlab, para los tests
```

Todas las versiones están fijadas en `requirements.txt` para que la instalación sea reproducible. `requirements.txt` instala `python-magic` o `python-magic-bin` según el sistema operativo.

## 5. Configurar el archivo `.env`

```bash
cp .env.example .env          # Windows: copy .env.example .env
```

> ⚠️ `.env` está en `.gitignore`. **Nunca** lo subas al repositorio.

### Claves de API del servidor

| Variable | Por defecto | Descripción |
|---|---|---|
| `OPENAI_API_KEY` | *(vacía)* | Clave de OpenAI para la prueba gratuita. |
| `DEEPSEEK_API_KEY` | *(vacía)* | Clave de DeepSeek para la prueba gratuita. |
| `GOOGLE_API_KEY` | *(vacía)* | Clave de Google Gemini para la prueba gratuita. |

Todas son opcionales. **Un proveedor con clave aquí ofrece prueba gratuita; uno sin clave exige que el usuario introduzca la suya.** Una clave vacía o con un valor de ejemplo cuenta como no configurada.

> 💡 Usa claves **de proyecto** y configura un **límite de gasto** en el panel de cada proveedor: es tu red de seguridad si alguien abusa de la prueba gratuita.

### Proveedores y modelos

| Variable | Por defecto | Descripción |
|---|---|---|
| `PROVEEDOR_POR_DEFECTO` | `openai` | Proveedor seleccionado al abrir la app: `openai`, `deepseek` o `gemini`. |
| `OPENAI_MODEL` | `gpt-4o-mini` | Modelo de OpenAI. |
| `OPENAI_TEMPERATURE` | `0` | Temperatura (0 = respuestas más reproducibles). |
| `DEEPSEEK_MODEL` | `deepseek-flash` | Modelo de DeepSeek (`deepseek-chat` se retiró el 24/07/2026). |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | Endpoint compatible con la API de OpenAI. |
| `DEEPSEEK_TEMPERATURE` | `0` | Temperatura de DeepSeek. |
| `GEMINI_MODEL` | `gemini-3.6-flash` | Modelo de Gemini. |
| `GEMINI_TEMPERATURE` | *(vacía)* | Vacía = valor por defecto del modelo (lo que recomienda Google para Gemini 3). |
| `LLM_TIMEOUT` | `30` | Segundos máximos de espera por respuesta. |
| `LLM_MAX_RETRIES` | `2` | Reintentos automáticos ante errores de red o saturación. |

### Prueba gratuita y límites de uso

| Variable | Por defecto | Descripción |
|---|---|---|
| `FREEMIUM_ANALISIS_POR_SESION` | `2` | Análisis **completados** por sesión con claves del servidor. `0` desactiva la prueba gratuita. |
| `LIMITE_ANALISIS_POR_USUARIO` | `10` | Tope de análisis con claves del servidor por usuario y ventana de tiempo. Sin login, todos los visitantes comparten el contador, así que actúa como **tope global**. |
| `VENTANA_LIMITE_SEGUNDOS` | `3600` | Duración de esa ventana (1 hora). |

### Límites de entrada

| Variable | Por defecto | Descripción |
|---|---|---|
| `PDF_MAX_BYTES` | `5242880` | Tamaño máximo del PDF (5 MB). Debe coincidir con `maxUploadSize` de `.streamlit/config.toml`. |
| `PDF_MAX_PAGINAS` | `10` | Páginas máximas del CV. |
| `PDF_TIEMPO_MAX_SEGUNDOS` | `20` | Tiempo máximo de extracción del texto. |
| `CV_MAX_CARACTERES` | `30000` | Caracteres del CV enviados a la IA (si se supera, se trunca y se avisa). |
| `PUESTO_MIN_CARACTERES` | `50` | Longitud mínima de la descripción del puesto. |
| `PUESTO_MAX_CARACTERES` | `8000` | Longitud máxima de la descripción del puesto. |

### Acceso y logs

| Variable | Por defecto | Descripción |
|---|---|---|
| `AUTH_HABILITADA` | `true` | Activa el login OIDC. Ver la [sección 6](#6-configurar-el-acceso-login). |
| `AUTH_EMAILS_PERMITIDOS` | *(vacía)* | Emails autorizados, separados por comas. |
| `AUTH_DOMINIOS_PERMITIDOS` | *(vacía)* | Dominios autorizados, separados por comas (p. ej. `empresa.com`). |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` o `CRITICAL`. |

> ⚠️ Con `LOG_LEVEL=DEBUG`, cuando la respuesta de la IA no es válida se vuelca completa en la consola, y **contiene datos personales del CV**. Úsalo solo para depurar en local.

## 6. Configurar el acceso (login)

### Opción A · Desarrollo local sin login

```dotenv
AUTH_HABILITADA=false
```

La barra lateral mostrará el aviso «Autenticación DESACTIVADA». **No uses esta opción en un entorno accesible por terceros.**

### Opción B · Login OIDC (recomendada)

La autenticación la gestiona `st.login()` de Streamlit con cualquier proveedor OIDC: Google, Microsoft Entra ID, Auth0, Okta o Keycloak. Ejemplo con Google:

1. En [Google Cloud Console](https://console.cloud.google.com/), ve a **APIs y servicios → Credenciales → Crear credenciales → ID de cliente de OAuth → Aplicación web**.
2. En **URI de redirección autorizado** pon `http://localhost:8501/oauth2callback` (en producción, `https://tu-dominio/oauth2callback`).
3. Copia la plantilla y rellénala:

   ```bash
   cp .streamlit/secrets.toml.example .streamlit/secrets.toml
   ```

   ```toml
   [auth]
   redirect_uri = "http://localhost:8501/oauth2callback"
   cookie_secret = "…"   # python -c "import secrets; print(secrets.token_urlsafe(32))"
   client_id = "TU_CLIENT_ID.apps.googleusercontent.com"
   client_secret = "TU_CLIENT_SECRET"
   server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
   ```

4. Define quién puede entrar en `.env`:

   ```dotenv
   AUTH_HABILITADA=true
   AUTH_EMAILS_PERMITIDOS=reclutadora@gmail.com
   AUTH_DOMINIOS_PERMITIDOS=miempresa.com
   ```

> 🔒 Autenticarse no basta: **solo entran los emails o dominios de la lista**. Si ambas listas están vacías, no entra nadie (*fail-closed*). Una cuenta con el email sin verificar también queda rechazada.

## 7. Ejecutar la aplicación

```bash
streamlit run app.py
```

Abre <http://localhost:8501>.

> Tras actualizar el código, **detén Streamlit (`Ctrl+C`) y vuelve a lanzarlo**: un proceso en marcha conserva en memoria los módulos anteriores.

`.streamlit/config.toml` ya incluye ajustes de seguridad:

| Ajuste | Valor | Motivo |
|---|---|---|
| `server.maxUploadSize` | `5` | Límite de subida en MB. |
| `server.enableXsrfProtection` | `true` | Protección CSRF en las subidas. |
| `client.showErrorDetails` | `"none"` | Las trazas nunca llegan al navegador, solo a la consola. |
| `client.toolbarMode` | `"minimal"` | Oculta las opciones de desarrollador. |
| `runner.magicEnabled` | `false` | Desactiva el "magic" de Streamlit. |
| `browser.gatherUsageStats` | `false` | Sin telemetría. |

## 8. Ejecutar los tests

```bash
pip install -r requirements-dev.txt
pytest
```

Resultado esperado: `196 passed`. **Ningún test llama a las APIs reales**: los modelos se simulan y los PDFs de prueba se generan al vuelo con `reportlab`.

| Archivo | Tests | Qué cubre |
|---|---:|---|
| `tests/test_pdf_processor.py` | 17 | Firma y MIME, tamaño, páginas, PDF cifrado o corrupto, texto oculto, inyección, truncado |
| `tests/test_nucleo.py` | 62 | Modelos, puntuación y umbrales, saneamiento Unicode, límite de uso, configuración, autorización |
| `tests/test_normalizacion_llm.py` | 51 | Respuestas imperfectas del LLM pasadas por el parser real de LangChain |
| `tests/test_cv_evaluator.py` | 17 | Cálculo del resultado, reintentos, logs sin datos personales, errores de OpenAI, caché |
| `tests/test_multi_llm.py` | 35 | Credenciales BYOK, modelos por proveedor, prueba gratuita, errores de Gemini y DeepSeek, tachado de claves |
| `tests/test_ui.py` | 14 | Interfaz con `AppTest`: resultados, Limpiar, login, prueba gratuita, clave por proveedor |

Para ejecutar un solo archivo o test:

```bash
pytest tests/test_multi_llm.py -v
pytest -k "freemium"
```

## 9. Solución de problemas

| Síntoma | Causa | Solución |
|---|---|---|
| «La autenticación no está configurada. Falta la sección `[auth]`…» | `AUTH_HABILITADA=true` sin `.streamlit/secrets.toml` | Configura el login ([opción B](#opción-b--login-oidc-recomendada)) o usa `AUTH_HABILITADA=false` en local. |
| «No hay usuarios autorizados configurados» | Listas de acceso vacías | Rellena `AUTH_EMAILS_PERMITIDOS` o `AUTH_DOMINIOS_PERMITIDOS`. |
| «Configuración inválida en: LOG_LEVEL…» (u otra variable) | Valor no válido en `.env` (p. ej. `DEBUGS`) | Corrige la variable que indica el mensaje. |
| «X no tiene prueba gratuita» | No hay clave de servidor para ese proveedor | Añade su clave en `.env` o introduce una en la barra lateral. |
| Aviso en consola: `python-magic/libmagic no disponible` | Falta libmagic en el sistema | Instálala ([requisitos](#1-requisitos-previos)). Mientras tanto se valida solo la firma `%PDF-`. |
| `ModuleNotFoundError: langchain_google_genai` | Dependencias desactualizadas | `pip install -r requirements.txt` |
| Los cambios de código no se reflejan | Streamlit sigue con los módulos antiguos | Detén el proceso (`Ctrl+C`) y relánzalo. |
| «El modelo 'X' no está disponible…» | Modelo retirado o sin acceso con esa clave | Cambia `OPENAI_MODEL`, `DEEPSEEK_MODEL` o `GEMINI_MODEL`. |

## 10. Antes de publicarla

- [ ] `AUTH_HABILITADA=true` con lista de acceso, o asume que la app es pública y ajusta los límites.
- [ ] Límite de gasto configurado en cada proveedor cuya clave esté en `.env`.
- [ ] `LOG_LEVEL=INFO` (nunca `DEBUG` con CVs reales).
- [ ] Servir siempre por **HTTPS** (proxy inverso o plataforma gestionada) y actualizar `redirect_uri`.
- [ ] Ni `.env` ni `.streamlit/secrets.toml` en el repositorio.
- [ ] Aviso de privacidad a los candidatos: su CV se envía al proveedor de IA elegido.
