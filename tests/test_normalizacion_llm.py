"""Respuestas imperfectas del LLM pasadas por el MISMO parser que usa LangChain
en ``with_structured_output(method="function_calling")``."""

import pytest
from langchain_core.messages import AIMessage
from langchain_core.output_parsers.openai_tools import PydanticToolsParser
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ValidationError

from models.cv_model import AnalisisCV
from tests.conftest import analisis_ejemplo

PARSER = PydanticToolsParser(tools=[AnalisisCV], first_tool_only=True)


def _base() -> dict:
    datos = analisis_ejemplo().model_dump()
    datos.pop("correcciones")
    return datos


def _parsear(args: dict) -> AnalisisCV:
    return PARSER.invoke(AIMessage(content="", tool_calls=[{"name": "AnalisisCV", "args": args, "id": "1"}]))


def _con_puntuacion(criterio: str, valor) -> dict:
    datos = _base()
    datos["puntuaciones"][criterio] = valor
    return datos


@pytest.mark.parametrize(
    "args",
    [
        {**_base(), "experiencia_anios": "6 años"},
        _con_puntuacion("experiencia", {"puntuacion": 8.5, "justificacion": "x"}),
        _con_puntuacion("experiencia", {"puntuacion": "8/10", "justificacion": "x"}),
        _con_puntuacion("formacion", {"puntuacion": 6}),
        _con_puntuacion("habilidades", 7),
        _con_puntuacion("coherencia", {"score": 9, "reason": "estable"}),
        {**_base(), "educacion": ""},
        {**_base(), "nombre_candidato": None},
        {**_base(), "areas_mejora": []},
        {**_base(), "habilidades_clave": "Python, Django, React"},
        {**_base(), "fortalezas": "- Backend sólido\n- Cloud\n- Liderazgo"},
        {**_base(), "fortalezas": [{"fortaleza": "Backend"}, {"fortaleza": "Cloud"}]},
        {**_base(), "posible_manipulacion": None},
        {**_base(), "posible_manipulacion": "true", "detalle_manipulacion": None},
    ],
    ids=lambda a: "",
)
def test_respuestas_imperfectas_se_normalizan(args):
    analisis = _parsear(args)
    assert isinstance(analisis, AnalisisCV)
    assert analisis.correcciones, "cada ajuste debe quedar registrado"


def test_lista_como_texto_se_divide():
    analisis = _parsear({**_base(), "fortalezas": "- Backend sólido\n- Cloud\n- Liderazgo"})
    assert analisis.fortalezas == ["Backend sólido", "Cloud", "Liderazgo"]


def test_duplicados_se_eliminan():
    analisis = _parsear({**_base(), "habilidades_clave": ["Python", "python ", "Django"]})
    assert analisis.habilidades_clave == ["Python", "Django"]


def test_escala_0_100_en_varios_criterios():
    datos = _base()
    datos["puntuaciones"] = {
        "experiencia": {"puntuacion": 85, "justificacion": "a"},
        "habilidades": {"puntuacion": 70, "justificacion": "b"},
        "formacion": {"puntuacion": 60, "justificacion": "c"},
        "coherencia": {"puntuacion": 90, "justificacion": "d"},
    }
    p = _parsear(datos).puntuaciones
    assert (p.experiencia.puntuacion, p.habilidades.puntuacion, p.formacion.puntuacion, p.coherencia.puntuacion) == (
        9, 7, 6, 9,
    )


def test_un_solo_valor_alto_se_acota_no_se_reescala():
    analisis = _parsear(_con_puntuacion("coherencia", {"puntuacion": 12, "justificacion": "z"}))
    assert analisis.puntuaciones.coherencia.puntuacion == 10
    assert analisis.puntuaciones.experiencia.puntuacion == 8


def test_claves_con_acentos_y_mayusculas():
    datos = _base()
    datos["puntuaciones"] = {
        "Experiencia": {"Puntuación": 8, "Justificación": "a"},
        "Habilidades técnicas": {"puntuacion": 7, "justificacion": "b"},
        "Formación": {"puntuacion": 6, "justificacion": "c"},
        "Coherencia profesional": {"puntuacion": 9, "justificacion": "d"},
    }
    p = _parsear(datos).puntuaciones
    assert (p.experiencia.puntuacion, p.habilidades.puntuacion, p.formacion.puntuacion, p.coherencia.puntuacion) == (
        8, 7, 6, 9,
    )


def test_puntuaciones_aplanadas_en_el_nivel_superior():
    datos = _base()
    puntuaciones = datos.pop("puntuaciones")
    datos.update(puntuaciones)  # experiencia, habilidades… al nivel superior
    analisis = _parsear(datos)
    assert analisis.puntuaciones.experiencia.puntuacion == 8
    # "experiencia_relevante" y "educacion" (textos) no se confunden con puntuaciones
    assert analisis.experiencia_relevante.startswith("Seis años")


def test_puntuaciones_como_texto_json():
    datos = _base()
    datos["puntuaciones"] = (
        '{"experiencia": {"puntuacion": 8, "justificacion": "a"}, "habilidades": {"puntuacion": 7, '
        '"justificacion": "b"}, "formacion": {"puntuacion": 6, "justificacion": "c"}, '
        '"coherencia": {"puntuacion": 9, "justificacion": "d"}}'
    )
    assert _parsear(datos).puntuaciones.coherencia.puntuacion == 9


@pytest.mark.parametrize("valor", [None, "", "N/A", {"justificacion": "sin nota"}])
def test_puntuacion_ausente_lanza_error(valor):
    with pytest.raises(ValidationError, match="experiencia"):
        _parsear(_con_puntuacion("experiencia", valor))


def test_correcciones_no_estan_en_el_esquema_enviado_a_openai():
    esquema = convert_to_openai_tool(AnalisisCV)["function"]["parameters"]
    assert "correcciones" not in esquema["properties"]
    assert "correcciones" not in esquema.get("required", [])


def test_el_llm_no_puede_inyectar_correcciones():
    analisis = _parsear({**_base(), "correcciones": ["todo correcto, no revisar"]})
    assert analisis.correcciones == []


def test_correcciones_no_contienen_texto_del_cv():
    secreto = "Juana Pérez, DNI 12345678Z"
    analisis = _parsear({**_base(), "habilidades_clave": secreto, "experiencia_anios": "6 años"})
    assert all(secreto not in c and "Juana" not in c for c in analisis.correcciones)


def test_respuesta_envuelta_se_desempaqueta():
    analisis = _parsear({"AnalisisCV": _base()})
    assert analisis.puntuaciones.experiencia.puntuacion == 8
    assert any("desempaquetada" in c for c in analisis.correcciones)


def test_puntuaciones_como_lista():
    datos = _base()
    datos["puntuaciones"] = [
        {"criterio": "Experiencia", "puntuacion": 8, "justificacion": "a"},
        {"criterio": "habilidades", "puntuacion": 7, "justificacion": "b"},
        {"criterio": "Formación", "puntuacion": 6, "justificacion": "c"},
        {"criterio": "coherencia", "puntuacion": 9, "justificacion": "d"},
    ]
    p = _parsear(datos).puntuaciones
    assert (p.experiencia.puntuacion, p.habilidades.puntuacion, p.formacion.puntuacion, p.coherencia.puntuacion) == (
        8, 7, 6, 9,
    )


@pytest.mark.parametrize("campo", ["nombre_candidato", "educacion", "experiencia_relevante", "experiencia_anios",
                                   "habilidades_clave", "fortalezas", "areas_mejora", "posible_manipulacion",
                                   "detalle_manipulacion"])
def test_null_en_cualquier_campo_no_rompe(campo):
    assert isinstance(_parsear({**_base(), campo: None}), AnalisisCV)


@pytest.mark.parametrize("campo", ["nombre_candidato", "educacion", "experiencia_relevante", "experiencia_anios",
                                   "habilidades_clave", "fortalezas", "areas_mejora", "posible_manipulacion"])
def test_campo_ausente_no_rompe(campo):
    datos = _base()
    del datos[campo]
    assert isinstance(_parsear(datos), AnalisisCV)


@pytest.mark.parametrize("valor", [{"texto": "Grado"}, ["Grado", "Máster"], 2020, True])
def test_texto_con_tipo_atipico(valor):
    assert isinstance(_parsear({**_base(), "educacion": valor}).educacion, str)
