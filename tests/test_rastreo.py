"""Aprieta TODO con un navegador de verdad: cada enlace, cada botón, cada menú.

Las demás pruebas comprueban lo que YO decidí comprobar. Esta descubre sola lo
que hay —siguiendo enlaces como haría una persona— y le aprieta a todo. Lo que
encuentra es justo lo que a mí se me pasa: un `href="#"`, un botón que revienta
sólo con cierto dato, una pantalla a la que no se llega haciendo clic.

Se acota por PANTALLA y no por URL. La agenda enlaza a ayer y a mañana, y el
carrusel de días a 26 fechas: siguiendo cada URL literal esto no terminaría
nunca. Lo que se prueba es la pantalla, no cada fecha.

Necesita el navegador de Playwright; si no está, se salta en vez de fallar.
Es lenta a propósito, así que va marcada como `lenta`:

    pytest tests/                     # todo
    pytest tests/ -m "not lenta"      # sin el rastreo
"""
import os
import re
import socket
import sys
import threading
import time
from collections import deque
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

pytest.importorskip("playwright.sync_api", reason="playwright no instalado")

from app import crear_app
from config import Config
from models import (ROL_BARBERO, ROL_DIOS, ROL_DUENO, Ajustes, Horario,
                    Producto, Servicio, Usuario, db)

CLAVE = "secreto123"
CUENTAS = {"barbero": "memo", "dueno": "ramiro", "dios": "admin"}

# No se aprietan a mitad del rastreo: cortan la sesión o reinician el carrito.
EVITAR = ("/salir", "/reservar/reiniciar")
VARIANTES_POR_PANTALLA = 2
MAX_PAGINAS = 60

RELLENO = {
    "nombre": "Prueba", "usuario": "auditoria", "password": CLAVE,
    "telefono": "3311112222", "email": "a@example.com", "precio": "100",
    "precio_compra": "50", "precio_venta": "100", "duracion_min": "30",
    "stock_minimo": "1", "cantidad": "1", "categoria": "Auditoría",
    "unidad": "pieza", "motivo": "prueba", "titulo": "prueba", "nota": "prueba",
    "descripcion": "prueba", "notas": "prueba", "eslogan": "prueba",
    "zona": "prueba", "direccion": "prueba", "rating": "5,0", "resenas": "1",
    "paso_agenda_min": "15",
}


@pytest.fixture(scope="module")
def servidor(tmp_path_factory):
    from werkzeug.serving import make_server

    ruta = tmp_path_factory.mktemp("rastreo") / "rastreo.db"

    class C(Config):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{ruta}"
        TESTING = True          # sin CSRF, para poder apretar todo

    app = crear_app(C)
    with app.app_context():
        db.create_all()
        for nombre, login, rol in [("Admin", "admin", ROL_DIOS),
                                   ("Ramiro", "ramiro", ROL_DUENO),
                                   ("Memo", "memo", ROL_BARBERO),
                                   ("Chava", "chava", ROL_BARBERO)]:
            u = Usuario(nombre=nombre, usuario=login, rol=rol)
            u.set_password(CLAVE)
            db.session.add(u)
        db.session.add(Servicio(nombre="Corte de cabello", duracion_min=60,
                                precio_centavos=25000, orden=1))
        db.session.add(Servicio(nombre="Barba exprés", duracion_min=30,
                                precio_centavos=20000, orden=2))
        db.session.add(Producto(nombre="Pomada", stock_actual=20, stock_minimo=2,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        db.session.add(Producto(nombre="Shampoo", stock_actual=8, stock_minimo=3,
                                precio_compra_centavos=18000,
                                precio_venta_centavos=32000))
        a = Ajustes.obtener()
        a.nombre, a.zona = "Barbería Demo", "Centro, Guadalajara"
        a.direccion, a.rating, a.resenas = "Ejemplo 123", "5,0", 12
        a.telefono, a.whatsapp = "3312345678", "523312345678"
        for d in range(7):
            db.session.add(Horario(dia=d, abre="10:00", cierra="20:00",
                                   cerrado=(d == 6)))
        db.session.commit()

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    puerto = s.getsockname()[1]
    s.close()
    srv = make_server("127.0.0.1", puerto, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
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


def _pantalla(url):
    u = urlparse(url)
    return f"{u.path}?{','.join(sorted(parse_qs(u.query)))}"


def _rellenar(pag):
    for campo in pag.query_selector_all("input, textarea"):
        try:
            tipo = (campo.get_attribute("type") or "text").lower()
            if tipo in ("hidden", "file", "checkbox", "radio", "submit"):
                continue
            if not campo.is_editable():
                continue
            base = re.sub(r"_\d+$", "", campo.get_attribute("name") or "")
            if tipo == "number":
                campo.fill(RELLENO.get(base, "1"))
            elif tipo == "date":
                campo.fill("2030-01-01")
            elif tipo == "time":
                campo.fill("10:00")
            elif tipo == "datetime-local":
                campo.fill("2030-01-01T10:00")
            else:
                campo.fill(RELLENO.get(base, "prueba"))
        except Exception:
            pass


def rastrear(navegador, base, rol):
    """Devuelve (fallos, cuentas). Aprieta todo lo que encuentra."""
    fallos = []
    cuentas = {"pantallas": 0, "enlaces": 0, "botones": 0, "opciones": 0,
               "descargas": 0}

    pag = navegador.new_page(viewport={"width": 390, "height": 844})
    anota = lambda q, d, x: fallos.append(f"[{q}] {d[:70]} :: {x[:100]}")
    pag.on("pageerror", lambda e: anota("JS", pag.url, str(e)))
    pag.on("console",
           lambda m: anota("CONSOLA", pag.url, m.text) if m.type == "error" else None)
    pag.on("response",
           lambda r: anota("HTTP500", r.url, str(r.status)) if r.status >= 500 else None)

    def entrar():
        pag.goto(f"{base}/entrar")
        pag.fill("#usuario", CUENTAS[rol])
        pag.fill("#password", CLAVE)
        pag.click("main button[type=submit]")
        pag.wait_for_load_state("networkidle")

    try:
        if rol != "publico":
            entrar()
            assert "/entrar" not in pag.url, f"no pudo entrar como {CUENTAS[rol]}"

        vistas, pantallas = set(), {}
        cola = deque([f"{base}/", f"{base}/panel/", f"{base}/reservar"])

        while cola and len(vistas) < MAX_PAGINAS:
            url = cola.popleft()
            if url in vistas:
                continue
            p = _pantalla(url)
            if pantallas.get(p, 0) >= VARIANTES_POR_PANTALLA:
                continue
            pantallas[p] = pantallas.get(p, 0) + 1
            vistas.add(url)

            try:
                r = pag.goto(url, wait_until="networkidle", timeout=20000)
            except Exception as e:
                # Un enlace de DESCARGA (el QR en PNG) no navega: el navegador
                # se lo baja. Playwright lo reporta como error de navegación y
                # no lo es — es justo lo que ese enlace debe hacer. Se
                # comprueba aparte que responda bien.
                if "Download is starting" in str(e):
                    resp = pag.request.get(url)
                    if resp.status != 200:
                        anota("DESCARGA", url, f"responde {resp.status}")
                    elif not resp.body():
                        anota("DESCARGA", url, "el archivo viene vacío")
                    else:
                        cuentas["descargas"] = cuentas.get("descargas", 0) + 1
                    continue
                anota("NAVEGACIÓN", url, str(e))
                continue
            if r and r.status >= 500:
                continue

            cuerpo = pag.content()
            if "{{" in cuerpo or "{%" in cuerpo or "Undefined" in cuerpo:
                anota("PLANTILLA", url, "Jinja sin resolver")

            for href in pag.eval_on_selector_all("a[href]", "e => e.map(x => x.href)"):
                if (href.startswith(base) and "/static/" not in href
                        and href not in vistas
                        and not any(x in href for x in EVITAR)):
                    cola.append(href)
                    cuentas["enlaces"] += 1

            for sel in pag.query_selector_all("select"):
                try:
                    for v in sel.eval_on_selector_all("option",
                                                      "o => o.map(x => x.value)"):
                        sel.select_option(v)
                        cuentas["opciones"] += 1
                except Exception as e:
                    anota("MENÚ", url, str(e))

            for i in range(len(pag.query_selector_all("form"))):
                try:
                    pag.goto(url, wait_until="networkidle", timeout=20000)
                    formularios = pag.query_selector_all("form")
                    if i >= len(formularios):
                        break
                    f = formularios[i]
                    accion = f.get_attribute("action") or url
                    if any(x in accion for x in EVITAR):
                        continue
                    boton = f.query_selector("button[type=submit], button:not([type])")
                    if boton is None:
                        continue
                    _rellenar(pag)
                    boton.click()
                    pag.wait_for_load_state("networkidle", timeout=20000)
                    cuentas["botones"] += 1
                    despues = pag.content()
                    if "Traceback" in despues or "Internal Server Error" in despues:
                        anota("500", accion, "error del servidor en pantalla")
                    if "{{" in despues or "Undefined" in despues:
                        anota("PLANTILLA", pag.url, "Jinja sin resolver tras enviar")
                    if rol != "publico" and pag.url.endswith("/entrar"):
                        anota("SESIÓN", accion, "el envío expulsó a /entrar")
                        entrar()
                except Exception as e:
                    anota("BOTÓN", f"{url} form#{i}", str(e))

        cuentas["pantallas"] = len(pantallas)
        return fallos, cuentas
    finally:
        pag.close()


@pytest.mark.lenta
@pytest.mark.parametrize("rol", ["publico", "barbero", "dueno", "dios"])
def test_todo_lo_que_se_puede_apretar_funciona(navegador, servidor, rol):
    """Ni un 500, ni un error de JavaScript, ni una plantilla a medio pintar."""
    fallos, cuentas = rastrear(navegador, servidor, rol)
    assert cuentas["botones"] > 0, "no apretó ningún botón: el rastreo no sirvió"
    assert not fallos, (
        f"rol {rol}: {len(fallos)} fallo(s) tras apretar {cuentas['botones']} "
        f"botones en {cuentas['pantallas']} pantallas\n  " + "\n  ".join(fallos))
