"""La jerarquía tiene que aguantar que alguien la empuje.

Un rol que sólo esconde botones no protege nada: lo que se prueba aquí es que
la ruta rechace la petición aunque el botón no esté.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import crear_app
from config import Config
from models import ROL_BARBERO, ROL_DIOS, ROL_DUENO, Usuario, db


class ConfigTest(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True
    WTF_CSRF_ENABLED = False


@pytest.fixture
def app():
    app = crear_app(ConfigTest)
    with app.app_context():
        db.drop_all()
        db.create_all()
        for nombre, login, rol in [("Admin", "admin", ROL_DIOS),
                                   ("Ramiro", "ramiro", ROL_DUENO),
                                   ("Memo", "memo", ROL_BARBERO)]:
            u = Usuario(nombre=nombre, usuario=login, rol=rol)
            u.set_password("secreto123")
            db.session.add(u)
        db.session.commit()
        yield app
        db.session.remove()


def entrar(app, quien):
    c = app.test_client()
    c.post("/entrar", data={"usuario": quien, "password": "secreto123"})
    return c


# --- Quién entra a dónde ------------------------------------------------------

@pytest.mark.parametrize("quien,esperado", [("admin", 200), ("ramiro", 200),
                                            ("memo", 302)])
def test_solo_el_mando_entra_a_equipo(app, quien, esperado):
    assert entrar(app, quien).get("/equipo/").status_code == esperado


def test_sin_sesion_no_se_entra_al_panel(app):
    """La raiz SI es publica (es la reserva); el panel no."""
    c = app.test_client()
    assert c.get("/").status_code == 200
    for ruta in ("/panel/", "/servicios/", "/equipo/", "/servicios/nuevo",
                 "/inventario/", "/reportes/"):
        assert c.get(ruta).status_code == 302, ruta


# --- Nadie crea a alguien por encima de sí mismo -----------------------------

def test_el_dueno_no_puede_crear_un_dios(app):
    """Aunque mande el POST a mano: la regla vive en la ruta, no en el <select>."""
    c = entrar(app, "ramiro")
    c.post("/equipo/nuevo", data={"nombre": "Intruso", "usuario": "intruso",
                                  "password": "secreto123", "rol": ROL_DIOS})
    with app.app_context():
        assert Usuario.query.filter_by(usuario="intruso").first() is None


def test_el_dios_si_puede_crear_un_dueno(app):
    c = entrar(app, "admin")
    c.post("/equipo/nuevo", data={"nombre": "Otro Dueño", "usuario": "otro",
                                  "password": "secreto123", "rol": ROL_DUENO})
    with app.app_context():
        assert Usuario.query.filter_by(usuario="otro").first().rol == ROL_DUENO


def test_el_dueno_no_puede_editar_al_dios(app):
    c = entrar(app, "ramiro")
    with app.app_context():
        uid = Usuario.query.filter_by(usuario="admin").first().id
    c.post(f"/equipo/{uid}/editar", data={"nombre": "Hackeado", "puesto": "x"})
    with app.app_context():
        assert Usuario.query.filter_by(usuario="admin").first().nombre == "Admin"


def test_nadie_se_cambia_el_rol_a_si_mismo(app):
    c = entrar(app, "admin")
    with app.app_context():
        uid = Usuario.query.filter_by(usuario="admin").first().id
    c.post(f"/equipo/{uid}/editar", data={"nombre": "Admin", "rol": ROL_BARBERO})
    with app.app_context():
        assert Usuario.query.filter_by(usuario="admin").first().rol == ROL_DIOS


# --- La baja no borra ---------------------------------------------------------

def test_la_baja_desactiva_pero_conserva_al_usuario(app):
    c = entrar(app, "ramiro")
    with app.app_context():
        uid = Usuario.query.filter_by(usuario="memo").first().id
    c.post(f"/equipo/{uid}/acceso")
    with app.app_context():
        memo = Usuario.query.filter_by(usuario="memo").first()
        assert memo is not None and memo.activo is False


def test_un_usuario_de_baja_ya_no_entra(app):
    c = entrar(app, "ramiro")
    with app.app_context():
        uid = Usuario.query.filter_by(usuario="memo").first().id
    c.post(f"/equipo/{uid}/acceso")
    assert entrar(app, "memo").get("/panel/").status_code == 302


def test_nadie_se_da_de_baja_a_si_mismo(app):
    c = entrar(app, "ramiro")
    with app.app_context():
        uid = Usuario.query.filter_by(usuario="ramiro").first().id
    c.post(f"/equipo/{uid}/acceso")
    with app.app_context():
        assert Usuario.query.filter_by(usuario="ramiro").first().activo is True


def test_no_se_puede_dejar_al_sistema_sin_mando(app):
    """Bajar al último dueño/dios dejaría la barbería sin quien administre."""
    c = entrar(app, "admin")
    with app.app_context():
        fid = Usuario.query.filter_by(usuario="ramiro").first().id
        lid = Usuario.query.filter_by(usuario="admin").first().id
    c.post(f"/equipo/{fid}/acceso")           # queda sólo Admin con mando
    c2 = entrar(app, "ramiro")                 # ramiro ya no entra
    assert c2.get("/equipo/").status_code == 302
    c.post(f"/equipo/{lid}/acceso")            # y Admin no puede bajarse solo
    with app.app_context():
        assert Usuario.query.filter_by(usuario="admin").first().activo is True


# --- Servicios: el barbero mira, no toca -------------------------------------

def test_el_barbero_no_puede_crear_servicios_ni_por_post(app):
    from models import Servicio
    c = entrar(app, "memo")
    c.post("/servicios/nuevo", data={"nombre": "Gratis", "duracion_min": 30,
                                     "precio": "0", "categoria": "x"})
    with app.app_context():
        assert Servicio.query.filter_by(nombre="Gratis").first() is None


def test_el_dueno_crea_servicio_y_queda_con_el_precio_en_centavos(app):
    from models import Servicio
    c = entrar(app, "ramiro")
    c.post("/servicios/nuevo", data={"nombre": "Corte", "duracion_min": 60,
                                     "precio": "250", "categoria": "Corte",
                                     "solo_hombres": "si"})
    with app.app_context():
        s = Servicio.query.filter_by(nombre="Corte").first()
        assert s.precio_centavos == 25000 and s.duracion_min == 60
