"""Que ningún enlace lleve a la nada.

Esto salió a la luz de la peor forma: Hector abrió el sitio, le picó a
"Reserva aquí" en la pantalla de entrar y no pasó nada. Era un `href="#"`
que quedó del primer día y nunca se conectó.

Un enlace muerto no revienta ninguna prueba de lógica: la página responde 200
tan feliz. Sólo lo caza mirar los enlaces uno por uno, que es lo que hace esto.
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import crear_app
from config import Config
from models import (ROL_BARBERO, ROL_DUENO, Producto, Servicio, Usuario, db)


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
                                   ("Memo", "memo", ROL_BARBERO)]:
            u = Usuario(nombre=nombre, usuario=login, rol=rol)
            u.set_password("secreto123")
            db.session.add(u)
        db.session.add(Servicio(nombre="Corte de cabello", duracion_min=60,
                                precio_centavos=25000, orden=1))
        db.session.add(Producto(nombre="Pomada", stock_actual=10, stock_minimo=2,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        db.session.commit()
        yield app
        db.session.remove()


PUBLICAS = ["/", "/reservar", "/servicios-y-precios", "/entrar"]
INTERNAS = ["/panel/", "/panel/agenda/", "/panel/agenda/bloqueos", "/servicios/",
            "/servicios/nuevo", "/inventario/", "/inventario/nuevo",
            "/inventario/conteo", "/reportes/", "/reportes/historial", "/equipo/",
            "/equipo/nuevo", "/panel/negocio/", "/panel/negocio/horario",
            "/panel/negocio/galeria", "/panel/negocio/qr"]


def entrar(app):
    c = app.test_client()
    c.post("/entrar", data={"usuario": "ramiro", "password": "secreto123"})
    return c


def enlaces_de(html):
    """Sólo los internos: los de fuera (Google Fonts, WhatsApp) no se visitan."""
    return [h for h in re.findall(r'href="([^"]+)"', html)
            if h.startswith("/")]


@pytest.mark.parametrize("ruta", PUBLICAS + INTERNAS)
def test_ningun_enlace_apunta_a_la_nada(app, ruta):
    """`href="#"` es un botón que no hace nada. Para el usuario, está roto."""
    c = entrar(app)
    html = c.get(ruta).get_data(as_text=True)
    muertos = re.findall(r'href="(#|)"', html)
    assert not muertos, f"{ruta} tiene {len(muertos)} enlace(s) a la nada"


@pytest.mark.parametrize("ruta", PUBLICAS + INTERNAS)
def test_todos_los_enlaces_llevan_a_algun_lado(app, ruta):
    c = entrar(app)
    html = c.get(ruta).get_data(as_text=True)
    for destino in set(enlaces_de(html)):
        codigo = c.get(destino).status_code
        assert codigo in (200, 302), f"{ruta} -> {destino} responde {codigo}"


def test_un_cliente_perdido_en_la_pantalla_de_entrar_puede_llegar_a_reservar(app):
    """El caso real: le pasan /entrar y él sólo quiere agendar.

    Para un cliente esa pantalla es un muro — no tiene usuario ni contraseña.
    Tiene que haber una salida VISIBLE, no un enlace chiquito de pie de página.
    """
    c = app.test_client()
    html = c.get("/entrar").get_data(as_text=True)
    assert "agendar una cita" in html
    assert 'href="/"' in html, "no hay salida hacia la reserva"
    # Y que sea un botón de verdad, no letra chiquita perdida abajo
    assert re.search(r'class="btn[^"]*"[^>]*href="/"|href="/"[^>]*class="btn',
                     html), "la salida tiene que ser un botón visible"
    assert c.get("/").status_code == 200


def test_la_portada_lleva_a_reservar_y_al_catalogo(app):
    html = app.test_client().get("/").get_data(as_text=True)
    destinos = set(enlaces_de(html))
    assert "/reservar" in destinos
    assert "/servicios-y-precios" in destinos
