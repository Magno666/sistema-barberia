"""Producto terminado: que TODO funcione, no que todo responda 200.

Dos barridos que ninguna prueba de lógica hace:

  1. INSTALACIÓN EN BLANCO — sin servicios, sin productos, sin horario. Es lo
     que va a tener Ramiro el lunes cuando se borre el demo, y lo que se
     entrega si esto se le vende a otra barbería. Una pantalla que revienta
     sin datos falla justo el primer día.

  2. ENVIAR CADA FORMULARIO de cada pantalla, con cada rol. Un formulario que
     truena al mandarlo no lo caza mirar la página: hay que apretarle.
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import crear_app
from config import Config
from models import (ROL_BARBERO, ROL_DUENO, Horario, Producto, Servicio,
                    Usuario, db)


class ConfigTest(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


PUBLICAS = ["/", "/reservar", "/reservar/profesional", "/reservar/hora",
            "/reservar/confirmar", "/galeria", "/servicios-y-precios", "/entrar"]
DE_BARBERO = ["/panel/", "/panel/agenda/", "/servicios/", "/inventario/",
              "/inventario/conteo"]
DE_DUENO = DE_BARBERO + ["/panel/agenda/bloqueos", "/servicios/nuevo",
                         "/inventario/nuevo", "/reportes/", "/reportes/historial",
                         "/equipo/", "/equipo/nuevo", "/panel/negocio/",
                         "/panel/negocio/horario", "/panel/negocio/galeria",
                         "/panel/negocio/qr"]


# --- 1. Instalación en blanco -------------------------------------------------

@pytest.fixture
def app_en_blanco():
    """Sólo un dueño. Ni un servicio, ni un producto, ni un horario."""
    app = crear_app(ConfigTest)
    with app.app_context():
        db.drop_all()
        db.create_all()
        u = Usuario(nombre="Dueño", usuario="dueno", rol=ROL_DUENO)
        u.set_password("secreto123")
        db.session.add(u)
        db.session.commit()
        yield app
        db.session.remove()


@pytest.mark.parametrize("ruta", PUBLICAS)
def test_el_sitio_publico_aguanta_sin_datos(app_en_blanco, ruta):
    r = app_en_blanco.test_client().get(ruta, follow_redirects=True)
    assert r.status_code == 200, f"{ruta} revienta en una instalación nueva"


@pytest.mark.parametrize("ruta", DE_DUENO)
def test_el_panel_aguanta_sin_datos(app_en_blanco, ruta):
    c = app_en_blanco.test_client()
    c.post("/entrar", data={"usuario": "dueno", "password": "secreto123"})
    assert c.get(ruta).status_code == 200, f"{ruta} revienta en blanco"


def test_sin_servicios_la_reserva_lo_dice_en_vez_de_quedarse_muda(app_en_blanco):
    """Una lista vacía sin explicación se lee como 'está roto'."""
    h = app_en_blanco.test_client().get("/reservar").get_data(as_text=True)
    assert "Todavía no hay servicios" in h


def test_el_panel_en_blanco_guia_en_vez_de_abandonar(app_en_blanco):
    c = app_en_blanco.test_client()
    c.post("/entrar", data={"usuario": "dueno", "password": "secreto123"})
    h = c.get("/panel/").get_data(as_text=True)
    assert "Falta tu logo" in h          # le dice qué hacer primero
    assert "Mi negocio" in h and "Equipo" in h


# --- 2. Apretarle a todos los botones ----------------------------------------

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
        db.session.add(Servicio(nombre="Corte", duracion_min=60,
                                precio_centavos=25000, orden=1))
        db.session.add(Producto(nombre="Pomada", stock_actual=10, stock_minimo=2,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        for d in range(7):
            db.session.add(Horario(dia=d, abre="10:00", cierra="20:00",
                                   cerrado=(d == 6)))
        db.session.commit()
        yield app
        db.session.remove()


# Valores plausibles por nombre de campo, para poder enviar cualquier formulario.
RELLENO = {
    "usuario": "ramiro", "password": "secreto123", "nombre": "Prueba",
    "telefono": "3312345678", "whatsapp": "523312345678", "email": "a@b.com",
    "precio": "100", "precio_compra": "50", "precio_venta": "100",
    "duracion_min": "30", "stock_minimo": "1", "cantidad": "1",
    "categoria": "General", "unidad": "pieza", "motivo": "prueba",
    "descripcion": "x", "notas": "x", "titulo": "x", "nota": "x",
    "eslogan": "x", "zona": "x", "direccion": "x", "rating": "5,0",
    "resenas": "1", "paso_agenda_min": "15", "solo_hombres": "si",
    "puesto": "Peluquero-barbero", "rol": ROL_BARBERO, "modo": "rapido",
    "inicio": "2030-01-01T10:00", "fin": "2030-01-01T12:00", "hora": "12:00",
    "dia": "2030-01-01",
}


def formularios_de(html):
    """(action, {campo: valor}) de cada <form method=post> de la página."""
    salida = []
    for bloque in re.findall(r'<form[^>]*method="post"[^>]*>.*?</form>', html,
                             re.DOTALL | re.IGNORECASE):
        m = re.search(r'action="([^"]*)"', bloque)
        accion = m.group(1) if m else None
        campos = {}
        for nombre in re.findall(r'name="([^"]+)"', bloque):
            base = re.sub(r'_\d+$', "", nombre)      # abre_0, contado_3…
            campos[nombre] = RELLENO.get(nombre, RELLENO.get(base, "1"))
        for nombre, valor in re.findall(r'name="([^"]+)"\s+value="([^"]*)"', bloque):
            campos[nombre] = valor                   # los hidden mandan lo suyo
        salida.append((accion, campos))
    return salida


@pytest.mark.parametrize("rol,rutas", [("ramiro", DE_DUENO), ("memo", DE_BARBERO)])
def test_ningun_formulario_del_panel_revienta_al_enviarlo(app, rol, rutas):
    """Se le aprieta a todo. Lo que importa es que nada devuelva un 500."""
    for ruta in rutas:
        c = app.test_client()
        c.post("/entrar", data={"usuario": rol, "password": "secreto123"})
        html = c.get(ruta).get_data(as_text=True)
        for accion, campos in formularios_de(html):
            destino = accion or ruta
            r = c.post(destino, data=campos, follow_redirects=True)
            assert r.status_code < 500, \
                f"[{rol}] {ruta} -> POST {destino} devolvió {r.status_code}"


def test_ningun_formulario_publico_revienta_al_enviarlo(app):
    for ruta in PUBLICAS:
        c = app.test_client()
        html = c.get(ruta, follow_redirects=True).get_data(as_text=True)
        for accion, campos in formularios_de(html):
            destino = accion or ruta
            r = c.post(destino, data=campos, follow_redirects=True)
            assert r.status_code < 500, \
                f"[público] {ruta} -> POST {destino} devolvió {r.status_code}"


def test_ninguna_pantalla_deja_variables_de_jinja_sin_resolver(app):
    """`{{ algo }}` sin resolver en pantalla es texto crudo que el usuario ve."""
    c = app.test_client()
    c.post("/entrar", data={"usuario": "ramiro", "password": "secreto123"})
    for ruta in PUBLICAS + DE_DUENO:
        html = c.get(ruta, follow_redirects=True).get_data(as_text=True)
        assert "{{" not in html and "{%" not in html, f"{ruta} tiene Jinja sin resolver"
        assert "Undefined" not in html, f"{ruta} muestra un valor indefinido"
