"""Las validaciones que protegen el dinero y los números.

Es el código más aburrido y el que más lejos llega: por aquí pasa cada precio,
cada cantidad y cada nombre que alguien teclea. Un error aquí no revienta nada
—se guarda un número malo y ya— y aparece semanas después en un reporte que
no cuadra.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from util import (ErrorDato, a_centavos, a_entero, clave_dictable, texto_limpio)


# --- Dinero -------------------------------------------------------------------

@pytest.mark.parametrize("texto,centavos", [
    ("250", 25000), ("250.5", 25050), ("250.55", 25055),
    ("0", 0), ("0.01", 1), ("0.1", 10),
    ("$250", 25000), ("1,250", 125000), ("  $1,250.00  ", 125000),
    ("1234.567", 123457),          # redondea, no trunca
    ("0.005", 1),                  # medio centavo redondea arriba
])
def test_el_dinero_se_guarda_en_centavos_enteros(texto, centavos):
    """Con float, 0.1 + 0.2 no es 0.3 y el corte de caja se desfasa por
    centavos que nadie sabe explicar."""
    assert a_centavos(texto) == centavos


@pytest.mark.parametrize("malo", ["", "   ", None, "abc", "12abc", "1.2.3", "$"])
def test_un_precio_que_no_es_numero_se_rechaza(malo):
    with pytest.raises(ErrorDato):
        a_centavos(malo)


def test_un_precio_negativo_se_rechaza(_=None):
    """Un servicio a menos cero no existe, y en un reporte sería un agujero."""
    with pytest.raises(ErrorDato, match="negativo"):
        a_centavos("-100")


def test_el_mensaje_dice_QUE_campo_esta_mal():
    """«El precio no es válido» sirve; «error de validación» no."""
    with pytest.raises(ErrorDato, match="El costo"):
        a_centavos("abc", "El costo")


# --- Enteros ------------------------------------------------------------------

@pytest.mark.parametrize("texto,valor", [("5", 5), ("  5  ", 5), ("0", 0),
                                         ("-3", -3)])
def test_los_enteros_se_leen_bien(texto, valor):
    assert a_entero(texto) == valor


@pytest.mark.parametrize("malo", ["", None, "abc", "5.5", "5,5"])
def test_lo_que_no_es_entero_se_rechaza(malo):
    with pytest.raises(ErrorDato):
        a_entero(malo)


def test_el_minimo_se_respeta():
    assert a_entero("0", minimo=0) == 0
    with pytest.raises(ErrorDato, match="menor que 0"):
        a_entero("-1", minimo=0)


def test_un_campo_opcional_puede_venir_vacio():
    assert a_entero("", permitir_vacio=True) is None
    assert a_entero(None, permitir_vacio=True) is None
    assert a_entero("7", permitir_vacio=True) == 7


# --- Texto --------------------------------------------------------------------

def test_el_texto_se_limpia_de_espacios():
    assert texto_limpio("  Corte de cabello  ", "El nombre") == "Corte de cabello"


def test_un_nombre_obligatorio_no_puede_venir_vacio():
    for vacio in ("", "   ", None):
        with pytest.raises(ErrorDato, match="obligatorio"):
            texto_limpio(vacio, "El nombre")


def test_un_campo_opcional_vacio_devuelve_cadena_vacia():
    assert texto_limpio("", "La nota", obligatorio=False) == ""
    assert texto_limpio(None, "La nota", obligatorio=False) == ""


def test_un_texto_demasiado_largo_se_rechaza():
    """Cortarlo en silencio sería peor: el usuario cree que se guardó entero."""
    with pytest.raises(ErrorDato, match="demasiado largo"):
        texto_limpio("x" * 300, "El nombre", maximo=120)
    assert len(texto_limpio("x" * 120, "El nombre", maximo=120)) == 120


# --- Contraseñas que se puedan dictar ----------------------------------------

def test_la_clave_generada_nunca_trae_letras_que_se_confundan():
    """La `I` mayúscula y la `l` minúscula son idénticas en un celular."""
    for _ in range(300):
        clave = clave_dictable()
        assert not (set(clave) & set("Il1O0"))


def test_la_clave_generada_no_se_repite():
    assert len({clave_dictable() for _ in range(200)}) == 200


def test_la_clave_se_puede_pedir_mas_larga():
    assert len(clave_dictable(palabras=3, digitos=4)) > len(clave_dictable(1, 1))
