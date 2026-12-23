"""Que la app quepa en un celular. Con un navegador de verdad.

Esto no lo caza ninguna prueba de HTML: la página responde 200, el HTML está
perfecto, y aun así en el celular se va de lado y se cortan los botones. Sólo
se ve midiendo lo que el navegador REALMENTE pinta.

Ya pasó dos veces en esta app:
  - `grid-template-columns: 1fr` (que es `minmax(auto, 1fr)`): el `auto`
    impide que la columna baje del ancho mínimo de su contenido.
  - Un elemento flex sin `min-width: 0`: trae `min-width: auto` y se niega a
    encogerse, así que una dirección larga con `nowrap` estiraba la tarjeta.

Necesita el navegador de Playwright. Si no está, se salta en vez de fallar:
la suite tiene que poder correr en cualquier lado.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

playwright = pytest.importorskip("playwright.sync_api",
                                 reason="playwright no instalado")

from app import crear_app
from config import Config
from models import (ROL_BARBERO, ROL_DUENO, Ajustes, Horario, Servicio,
                    Usuario, db)

# Anchos reales: 320 es un iPhone SE viejo, 360 el Android más común de México.
ANCHOS = [320, 360, 390, 414, 768, 1280]

RUTAS = ["/", "/reservar", "/reservar/profesional", "/reservar/hora",
         "/servicios-y-precios", "/galeria", "/entrar"]


@pytest.fixture(scope="module")
def servidor(tmp_path_factory):
    """Levanta la app de verdad en un puerto suelto y la apaga al terminar."""
    import socket
    import threading
    import time
    from werkzeug.serving import make_server

    ruta = tmp_path_factory.mktemp("movil") / "movil.db"

    class C(Config):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{ruta}"
        TESTING = True

    app = crear_app(C)
    with app.app_context():
        db.create_all()
        u = Usuario(nombre="Ramiro", usuario="ramiro", rol=ROL_DUENO)
        u.set_password("secreto123")
        b = Usuario(nombre="Chava Maximiliano", usuario="chava", rol=ROL_BARBERO)
        b.set_password("secreto123")
        db.session.add_all([u, b])
        # Textos largos a propósito: son los que rompen los anchos.
        db.session.add(Servicio(nombre="Corte y barba express con toalla caliente",
                                duracion_min=60, precio_centavos=37000, orden=1))
        a = Ajustes.obtener()
        a.nombre = "Barbería Demo"
        a.direccion = "Calle Ejemplo 123"
        a.zona = "Centro, Guadalajara"
        a.rating = "5,0"
        a.resenas = 12
        for d in range(7):
            db.session.add(Horario(dia=d, abre="10:00", cierra="20:00",
                                   cerrado=(d == 6)))
        db.session.commit()

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    puerto = s.getsockname()[1]
    s.close()

    srv = make_server("127.0.0.1", puerto, app, threaded=True)
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    time.sleep(0.4)
    yield f"http://127.0.0.1:{puerto}"
    srv.shutdown()


@pytest.fixture(scope="module")
def navegador():
    from playwright.sync_api import sync_playwright
    try:
        p = sync_playwright().start()
        b = p.chromium.launch()
    except Exception as e:
        pytest.skip(f"no hay navegador de Playwright: {e}")
    yield b
    b.close()
    p.stop()


@pytest.mark.parametrize("ancho", ANCHOS)
def test_la_pagina_cabe_a_lo_ancho(navegador, servidor, ancho):
    """Scroll horizontal en un celular = botones cortados y app que se siente rota."""
    pag = navegador.new_page(viewport={"width": ancho, "height": 800})
    try:
        # Con un servicio elegido: el resumen lleno es lo que rompía los anchos.
        pag.goto(f"{servidor}/reservar")
        pag.click("button.card-sel")
        for ruta in RUTAS:
            pag.goto(f"{servidor}{ruta}", wait_until="networkidle")
            real = pag.evaluate("document.documentElement.scrollWidth")
            vista = pag.evaluate("document.documentElement.clientWidth")
            assert real <= vista + 1, (
                f"{ruta} a {ancho}px se desborda {real - vista}px a la derecha")
    finally:
        pag.close()


def test_ningun_boton_queda_fuera_de_la_pantalla(navegador, servidor):
    """Un botón cortado por el borde no se puede apretar."""
    pag = navegador.new_page(viewport={"width": 360, "height": 800})
    try:
        pag.goto(f"{servidor}/reservar")
        pag.click("button.card-sel")
        for ruta in RUTAS:
            pag.goto(f"{servidor}{ruta}", wait_until="networkidle")
            fuera = pag.evaluate("""() => {
              const w = document.documentElement.clientWidth, malos = [];
              document.querySelectorAll('button, a.btn, .card-sel').forEach(e => {
                const r = e.getBoundingClientRect();
                if (r.width && (r.right > w + 1 || r.left < -1)) {
                  malos.push(e.tagName + '.' + (e.className || ''));
                }
              });
              return malos;
            }""")
            assert not fuera, f"{ruta}: elementos cortados por el borde: {fuera}"
    finally:
        pag.close()


def test_los_botones_son_lo_bastante_grandes_para_un_pulgar(navegador, servidor):
    """Menos de 40px de alto y se falla el toque. Aquí se cobra en citas perdidas."""
    pag = navegador.new_page(viewport={"width": 360, "height": 800})
    try:
        pag.goto(f"{servidor}/", wait_until="networkidle")
        chicos = pag.evaluate("""() => {
          const malos = [];
          document.querySelectorAll('a.opcion, a.btn, button.btn').forEach(e => {
            const r = e.getBoundingClientRect();
            if (r.height && r.height < 40) malos.push((e.className||'') + ' h=' + Math.round(r.height));
          });
          return malos;
        }""")
        assert not chicos, f"botones muy chicos para el pulgar: {chicos}"
    finally:
        pag.close()
