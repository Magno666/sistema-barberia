"""Los tres fallos de login que ya se pagaron caros en barberia-qr.

Ahí el cliente falló CUATRO veces seguidas desde su celular, con la contraseña
correcta, y tardó diez horas en decirlo. Estas pruebas existen para que eso no
se repita con Ramiro.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import crear_app
from config import Config
from models import ROL_DUENO, Usuario, db
from util import ALFABETO_DICTABLE, DIGITOS_DICTABLES, clave_dictable


class ConfigTest(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


@pytest.fixture
def app():
    app = crear_app(ConfigTest)
    with app.app_context():
        db.drop_all()
        db.create_all()
        u = Usuario(nombre="Ramiro", usuario="ramiro", rol=ROL_DUENO)
        u.set_password("ramiro2026")
        db.session.add(u)
        db.session.commit()
        yield app
        db.session.remove()


def intentar(app, usuario, password):
    """302 es login correcto; 200 es fallo (vuelve a pintar el formulario)."""
    c = app.test_client()
    r = c.post("/entrar", data={"usuario": usuario, "password": password})
    return r.status_code == 302, c


# --- El bug del celular: capitaliza la primera letra -------------------------

@pytest.mark.parametrize("tecleado", [
    "ramiro",     # como lo escribe en la computadora
    "Ramiro",     # lo que MANDA el celular: capitaliza la primera letra
    "RAMIRO",     # con el bloqueo de mayúsculas puesto
    " ramiro",    # un espacio de más al teclear con el pulgar
    "ramiro ",    # el espacio que agrega el autocompletado
    "  Ramiro  ",
])
def test_el_usuario_entra_aunque_el_celular_le_cambie_las_mayusculas(app, tecleado):
    entro, _ = intentar(app, tecleado, "ramiro2026")
    assert entro, f"«{tecleado}» debería entrar y no entró"


def test_la_plantilla_le_dice_al_celular_que_no_capitalice(app):
    """Cortesía de la vista. No sustituye al servidor, lo acompaña."""
    h = app.test_client().get("/entrar").get_data(as_text=True)
    campo = h.split('name="usuario"')[0].split("<input")[-1] + \
        h.split('name="usuario"')[1].split(">")[0]
    for atributo in ("autocapitalize", "autocorrect", "spellcheck"):
        assert atributo in campo, f"falta {atributo} en el campo de usuario"


# --- La contraseña pegada de WhatsApp ---------------------------------------

@pytest.mark.parametrize("pegada", ["ramiro2026 ", " ramiro2026", "ramiro2026\n",
                                    "ramiro2026\r\n", "  ramiro2026  "])
def test_la_contrasena_pegada_de_whatsapp_entra(app, pegada):
    """Copiar de un mensaje arrastra un espacio o un salto de línea."""
    entro, _ = intentar(app, "ramiro", pegada)
    assert entro, f"«{pegada!r}» debería entrar"


def test_la_contrasena_NO_se_normaliza_de_mas(app):
    """Recortar el borde rescata un caso real; tolerar más debilitaría.

    Ni mayúsculas, ni acentos, ni espacios de EN MEDIO.
    """
    for mala in ["RAMIRO2026", "Ramiro2026", "ramiro 2026", "ramiro2026x",
                 "ramiro202", ""]:
        entro, _ = intentar(app, "ramiro", mala)
        assert not entro, f"«{mala}» NO debería entrar"


def test_una_contrasena_que_de_verdad_termina_en_espacio_sigue_siendo_la_suya(app):
    """Se prueba tal cual PRIMERO; el recorte es sólo el plan B.

    Y el plan B sólo QUITA lo que el usuario mandó de más — nunca AGREGA lo
    que no mandó. Si la contraseña de alguien de verdad termina en espacio,
    escribirla sin él sigue siendo un fallo, como debe ser.
    """
    with app.app_context():
        u = Usuario.query.one()
        u.set_password("con espacio ")
        db.session.commit()
    assert intentar(app, "ramiro", "con espacio ")[0] is True
    assert intentar(app, "ramiro", "con espacio")[0] is False


# --- Que quede rastro cuando alguien no puede entrar -------------------------

def test_un_intento_fallido_queda_registrado(app, caplog):
    """Nadie reporta "me capitalizó la primera letra": reportan "no sirve"."""
    import logging
    with caplog.at_level(logging.WARNING):
        intentar(app, "ramiro", "la-que-no-es")
    assert "LOGIN FALLIDO" in caplog.text
    assert "ramiro" in caplog.text


def test_tambien_se_registra_quien_esta_de_baja(app, caplog):
    import logging
    with app.app_context():
        Usuario.query.one().activo = False
        db.session.commit()
    with caplog.at_level(logging.WARNING):
        intentar(app, "ramiro", "ramiro2026")
    assert "dada de baja" in caplog.text


def test_no_se_registra_la_contrasena_en_el_log(app, caplog):
    """Un log con contraseñas dentro es una filtración esperando a pasar."""
    import logging
    with caplog.at_level(logging.WARNING):
        intentar(app, "ramiro", "SuperSecreta123")
    assert "SuperSecreta123" not in caplog.text


# --- Contraseñas que se puedan dictar por teléfono ---------------------------

def test_la_clave_sugerida_no_trae_letras_que_se_confundan(app):
    """La `I` mayúscula junto a la `l` minúscula son idénticas en un celular."""
    permitidas = set(ALFABETO_DICTABLE + DIGITOS_DICTABLES + "-")
    for _ in range(200):
        clave = clave_dictable()
        assert set(clave) <= permitidas, f"«{clave}» trae un carácter ambiguo"
        for prohibido in "Il1O0":
            assert prohibido not in clave


def test_la_clave_sugerida_es_lo_bastante_larga(app):
    assert len(clave_dictable()) >= 6
    assert len({clave_dictable() for _ in range(50)}) == 50   # no se repite


def test_el_formulario_de_alta_ofrece_una_clave_dictable(app):
    c = app.test_client()
    c.post("/entrar", data={"usuario": "ramiro", "password": "ramiro2026"})
    h = c.get("/equipo/nuevo").get_data(as_text=True)
    assert "se confundan" in h and "usar <code>" in h
