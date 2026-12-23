"""Lo que destapó la sexta revisión.

Tres de estos estaban en código escrito para arreglar rondas anteriores: el
`Decimal` del dinero, la guarda de la redirección abierta, y la página de error
—que fallaba justo en el caso para el que existe—.
"""
import os
import sys
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import disponibilidad
from app import crear_app
from config import Config
from models import (ROL_BARBERO, ROL_DUENO, Horario, Producto, Servicio,
                    Usuario, ahora_local, db)
from util import ErrorDato, a_centavos, a_entero

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ConfigTest(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


@pytest.fixture
def app():
    app = crear_app(ConfigTest)
    with app.app_context():
        db.drop_all()
        db.create_all()
        for nombre, login, rol in [("Ramiro", "ramiro", ROL_DUENO),
                                   ("Chava", "chava", ROL_BARBERO)]:
            u = Usuario(nombre=nombre, usuario=login, rol=rol)
            u.set_password("secreto123")
            db.session.add(u)
        db.session.add(Servicio(nombre="Corte", duracion_min=60,
                                precio_centavos=25000, orden=1))
        db.session.add(Producto(nombre="Pomada", stock_actual=10, stock_minimo=2,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        for d in range(7):
            db.session.add(Horario(dia=d, abre="10:00", cierra="20:00"))
        db.session.commit()
        yield app
        db.session.remove()


def entrar(app, quien="ramiro"):
    c = app.test_client()
    c.post("/entrar", data={"usuario": quien, "password": "secreto123"})
    return c


# --- Números que no son números ----------------------------------------------

@pytest.mark.parametrize("veneno", ["nan", "NaN", "-nan", "inf", "-inf",
                                    "Infinity", "snan"])
def test_nan_e_infinitos_se_rechazan_como_dato_malo(veneno):
    """`Decimal("nan")` se construye sin quejarse, y luego CUALQUIER
    comparación con él lanza InvalidOperation — que no es ErrorDato y acababa
    en un 500. Llegó con el cambio a Decimal, hecho para arreglar el dinero."""
    with pytest.raises(ErrorDato):
        a_centavos(veneno)


@pytest.mark.parametrize("enorme", ["99999999999999999999999",
                                    "1" + "0" * 30, "9" * 25])
def test_un_numero_gigante_se_rechaza_antes_de_llegar_a_la_base(enorme):
    """Sin tope llegaba hasta SQLite y reventaba al guardar con OverflowError,
    dejando además la sesión inservible."""
    with pytest.raises(ErrorDato, match="demasiado grande"):
        a_centavos(enorme)
    with pytest.raises(ErrorDato, match="demasiado grande"):
        a_entero(enorme)


@pytest.mark.parametrize("ruta,datos", [
    ("/servicios/nuevo", {"nombre": "X", "duracion_min": "60",
                          "precio": "nan", "categoria": "x"}),
    ("/inventario/nuevo", {"nombre": "X", "categoria": "x", "unidad": "pieza",
                           "stock_minimo": "1", "precio_compra": "nan",
                           "precio_venta": "1"}),
    ("/inventario/nuevo", {"nombre": "Y", "categoria": "x", "unidad": "pieza",
                           "stock_minimo": "99999999999999999999999",
                           "precio_compra": "1", "precio_venta": "1"}),
])
def test_ningun_formulario_de_dinero_da_500_con_basura(app, ruta, datos):
    r = entrar(app).post(ruta, data=datos, follow_redirects=True)
    assert r.status_code == 200


# --- La página de error tiene que poder pintarse ------------------------------

def test_la_pagina_de_error_sobrevive_a_una_sesion_rota():
    """Tras un fallo de base la sesión queda en "needs rollback", y el contexto
    de las plantillas consulta `Ajustes`: el propio manejador de 500 reventaba
    con PendingRollbackError y salía la página cruda de Werkzeug. La página
    amable fallaba exactamente en el caso para el que existe."""
    class C(Config):
        SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
        TESTING = False

    app = crear_app(C)
    app.config["CSRF_ACTIVO"] = False
    with app.app_context():
        db.drop_all()
        db.create_all()
        u = Usuario(nombre="Ramiro", usuario="ramiro", rol=ROL_DUENO)
        u.set_password("x")
        db.session.add(u)
        db.session.commit()

    c = app.test_client()
    c.post("/entrar", data={"usuario": "ramiro", "password": "x"})
    # Se fuerza un fallo a nivel de base saltándose la validación de util.
    with app.app_context():
        db.session.add(Producto(nombre="Roto", stock_actual=2**80,
                                stock_minimo=0, precio_compra_centavos=1,
                                precio_venta_centavos=1))
        try:
            db.session.commit()
        except Exception:
            pass
    r = c.get("/inventario/")
    assert "Internal Server Error" not in r.get_data(as_text=True), \
        "salió la página cruda de Werkzeug"


# --- La redirección abierta, otra vez ----------------------------------------

@pytest.mark.parametrize("trampa", [
    "/\\evil.com", "/\\/evil.com", "/\\\\evil.com", "\\evil.com",
    "//evil.com", "https://evil.com", "http://barberia.example.com.evil.com",
])
def test_la_contrabarra_no_saca_a_nadie_del_sitio(app, trampa):
    """`urlparse("/\\evil.com")` no ve dominio ninguno y lo daba por bueno,
    pero el navegador normaliza `\\` a `/` y lo lee como otro sitio. La guarda
    llevaba abierta por ahí desde que se escribió para cerrar justo esto."""
    from auth import destino_seguro
    with app.test_request_context():
        destino = destino_seguro(trampa)
    assert destino.startswith("/") and not destino.startswith(("//", "/\\"))


def test_un_destino_legitimo_sigue_funcionando(app):
    from auth import destino_seguro
    with app.test_request_context():
        assert destino_seguro("/reportes/?rango=hoy") == "/reportes/?rango=hoy"


# --- Fechas e ids de los extremos --------------------------------------------

@pytest.mark.parametrize("dia", ["9999-12-31", "0001-01-01", "no-es-fecha",
                                 "2026-13-45"])
def test_una_fecha_extrema_en_la_agenda_no_da_500(app, dia):
    """`date.fromisoformat` acepta los extremos del calendario, y las flechas
    de ayer/mañana revientan ahí con OverflowError."""
    assert entrar(app).get(f"/panel/agenda/?dia={dia}").status_code == 200


@pytest.mark.parametrize("ruta", ["/panel/agenda/?barbero=99999999999999999999",
                                  "/reportes/historial?usuario=99999999999999999999"])
def test_un_id_gigante_no_da_500(app, ruta):
    """El valor iba directo a `filter_by` y reventaba en SQLite."""
    assert entrar(app).get(ruta).status_code == 200


# --- La página pública más usada ---------------------------------------------

def test_el_calendario_no_hace_una_consulta_por_dia(app):
    """Pintar los 30 días llamaba a `ocupado_de` una vez por día y por barbero:
    con cuatro barberos eran ~300 consultas en la página pública más usada."""
    from sqlalchemy import event

    with app.app_context():
        cuenta = [0]

        @event.listens_for(db.engine, "before_cursor_execute")
        def _contar(*a, **k):
            cuenta[0] += 1

        c = app.test_client()
        c.post("/reservar/servicio/1")
        c.post("/reservar/profesional/cualquiera")
        cuenta[0] = 0
        r = c.get("/reservar/hora")
        event.remove(db.engine, "before_cursor_execute", _contar)

    assert r.status_code == 200
    assert cuenta[0] < 30, f"{cuenta[0]} consultas para pintar el calendario"


def test_la_version_rapida_da_exactamente_los_mismos_huecos(app):
    """Una optimización que cambia el resultado es un bug. Se compara contra la
    de un día, incluidos bloqueos que cruzan la medianoche."""
    from datetime import datetime, time

    from models import Bloqueo, Cita, Cliente

    with app.app_context():
        cli = Cliente(nombre="X")
        db.session.add(cli)
        db.session.flush()
        hoy = ahora_local().date()
        ini = datetime.combine(hoy + timedelta(days=2), time(12, 0))
        db.session.add(Cita(cliente_id=cli.id, barbero_id=2, inicio=ini,
                            fin=ini + timedelta(hours=1), total_centavos=25000))
        db.session.add(Bloqueo(
            inicio=datetime.combine(hoy + timedelta(days=3), time(23, 0)),
            fin=datetime.combine(hoy + timedelta(days=4), time(2, 0)),
            motivo="cruza medianoche"))
        db.session.commit()

        dias = [hoy + timedelta(days=i) for i in range(30)]
        for bid in (None, 2):
            rapido = disponibilidad.horas_libres_por_dia(dias, 60, bid)
            lento = {d: disponibilidad.horas_libres(d, 60, bid) for d in dias}
            assert rapido == lento, f"difieren con barbero={bid}"


# --- Lo que decían los textos ------------------------------------------------

def test_el_demo_ya_no_publica_la_contrasena_filtrada():
    """Esa constante se quitó del seed y las cuentas se rotaron: quien siguiera
    la salida del demo recibía una clave que no abre nada."""
    assert "ramiro2026" not in open(os.path.join(RAIZ, "demo.py")).read()


def test_el_comentario_del_almacen_no_promete_lo_que_no_hay():
    """Decía que BEGIN IMMEDIATE ya serializaba a los que escriben, pero eso se
    intentó y se descartó. Un comentario así invita a apoyarse en una garantía
    inexistente."""
    fuente = open(os.path.join(RAIZ, "almacen.py")).read()
    assert "Aunque BEGIN IMMEDIATE ya serializa" not in fuente
    assert "es lo único que la evita" in fuente
