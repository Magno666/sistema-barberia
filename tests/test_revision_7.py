"""Lo que destapó la séptima revisión.

El más grave no era un fallo técnico: **el conteo a ciegas se rompía abriendo
otra pestaña**. La hoja de conteo no enseñaba los números, pero `/inventario/`
sí — bastaba copiarlos. La función central de la app quedaba anulada.
"""
import io
import json
import os
import re
import subprocess
import sys
from datetime import timedelta

import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import almacen
import caja
import imagenes
from app import crear_app
from caja import ErrorCaja
from config import Config
from models import (ROL_BARBERO, ROL_DIOS, ROL_DUENO, Ajustes, Horario,
                    Producto, Servicio, Usuario, db)

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ConfigTest(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(imagenes, "SUBIDAS", str(tmp_path))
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
        db.session.add(Producto(nombre="Pomada", stock_actual=40, stock_minimo=5,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        db.session.add(Servicio(nombre="Corte", duracion_min=60,
                                precio_centavos=25000, orden=1))
        for d in range(7):
            db.session.add(Horario(dia=d, abre="10:00", cierra="20:00"))
        db.session.commit()
        yield app
        db.session.remove()


def entrar(app, quien="ramiro"):
    c = app.test_client()
    c.post("/entrar", data={"usuario": quien, "password": "secreto123"})
    return c


def abrir_conteo(app):
    with app.app_context():
        almacen.abrir_conteo(Usuario.query.filter_by(usuario="ramiro").first())
        db.session.commit()


def existencia_visible(cliente, rutas=("/inventario/", "/inventario/1",
                                       "/inventario/1/mover", "/panel/")):
    """Sólo lo que se pinta COMO existencia. Buscar «40» en todo el HTML da
    falso positivo: la URL de Google Fonts lleva `wght@400`."""
    vistas = []
    for ruta in rutas:
        h = cliente.get(ruta).get_data(as_text=True)
        texto = re.sub(r"<[^>]+>", " ", h.split("<main")[-1])
        if re.search(r"\b40\s+(pieza|unidad)", texto) or re.search(r">\s*40\s*<", h):
            vistas.append(ruta)
    return vistas


# --- El conteo a ciegas, de verdad -------------------------------------------

def test_sin_conteo_abierto_el_barbero_ve_las_existencias(app):
    """Trabajar es lo normal: esconder los números siempre sería absurdo."""
    assert existencia_visible(entrar(app, "memo"))


def test_con_un_conteo_abierto_el_barbero_no_ve_la_existencia_en_ningun_lado(app):
    """EL BUG. La hoja de conteo no enseñaba los números pero `/inventario/`
    sí: se abría otra pestaña, se copiaban, y el conteo nunca marcaba
    diferencia. La función central de la app quedaba anulada."""
    abrir_conteo(app)
    assert existencia_visible(entrar(app, "memo")) == []


def test_el_historial_tampoco_delata_durante_el_conteo(app):
    """Cada movimiento lleva el stock antes y después: es la misma pista."""
    abrir_conteo(app)
    h = entrar(app, "memo").get("/inventario/1").get_data(as_text=True)
    assert "Historial" not in h


def test_al_dueno_no_se_le_esconde_nada(app):
    """Es quien audita y quien cierra el conteo."""
    abrir_conteo(app)
    assert existencia_visible(entrar(app, "ramiro"))


def test_a_ciegas_se_explica_y_se_puede_seguir_trabajando(app):
    """Esconder números sin decir por qué se lee como que la app está rota."""
    abrir_conteo(app)
    c = entrar(app, "memo")
    texto = " ".join(c.get("/inventario/").get_data(as_text=True).split())
    assert "no se muestran las existencias" in texto
    assert c.get("/inventario/1/mover").status_code == 200


# --- Subir dos imágenes ------------------------------------------------------

def imagen(formato="JPEG", nombre="foto.jpg"):
    buf = io.BytesIO()
    Image.new("RGB", (400, 400), (20, 20, 20)).save(buf, format=formato)
    buf.seek(0)
    return (buf, nombre)


def _ajustes(**extra):
    datos = {"nombre": "Barbería Demo", "zona": "x", "direccion": "x",
             "telefono": "", "whatsapp": "", "rating": "5,0", "resenas": "1",
             "paso_agenda_min": "15", "eslogan": ""}
    datos.update(extra)
    return datos


def test_una_segunda_imagen_mala_no_deja_el_logo_roto(app, tmp_path):
    """Se borraba la anterior en cuanto la nueva estaba en disco: si la segunda
    fallaba la validación, el rollback devolvía el nombre de la vieja —cuyo
    archivo ya no existía— y el logo quedaba roto para siempre."""
    c = entrar(app)
    c.post("/panel/negocio/", data=_ajustes(logo=imagen()),
           content_type="multipart/form-data")
    with app.app_context():
        primero = Ajustes.obtener().logo
    assert primero and (tmp_path / primero).exists()

    c.post("/panel/negocio/",
           data=_ajustes(logo=imagen(), portada=(io.BytesIO(b"no soy imagen"),
                                                 "malo.jpg")),
           content_type="multipart/form-data")

    with app.app_context():
        logo = Ajustes.obtener().logo
    assert (tmp_path / logo).exists(), "el logo apunta a un archivo que ya no está"


# --- El cobro no se atribuye a quien no es barbero ---------------------------

@pytest.mark.parametrize("quien", ["ramiro", "admin"])
def test_el_cobro_de_mostrador_no_se_atribuye_al_dueno_ni_al_dios(app, quien):
    """El guardián miraba `activo` pero no el ROL, así que un POST con el id de
    Ramiro o Admin les atribuía el cobro en «cuánto produjo cada quien»."""
    with app.app_context():
        objetivo = Usuario.query.filter_by(usuario=quien).first()
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorCaja, match="no existe o está dado de baja"):
            caja.cobro_directo(ramiro, [1], barbero_id=objetivo.id)


# --- El desglose de pagos no puede fingir que cuadra -------------------------

def test_como_pagaron_dice_que_parte_cubre(app):
    """`por_metodo` sólo sabe de citas; los movimientos de inventario no
    guardan forma de pago. Presentarlo bajo el total hacía que no cuadrara en
    cuanto había una venta de producto."""
    from models import VENTA
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobro_directo(ramiro, [1], barbero_id=3)
        almacen.registrar_movimiento(Producto.query.one(), ramiro, VENTA, 1)
        db.session.commit()
        r = caja.corte()
        assert r["metodo_cubre_centavos"] == r["servicios_centavos"]
        assert r["total_centavos"] > r["metodo_cubre_centavos"]

    h = entrar(app).get("/reportes/?rango=todo").get_data(as_text=True)
    assert "Cómo pagaron los servicios" in h
    assert "no registra forma de pago" in h


# --- La misma hora, dos veces ------------------------------------------------

def test_el_indice_unico_impide_dos_citas_en_el_mismo_hueco(app):
    """`guardar()` es leer-y-escribir, como lo era el inventario antes de
    arreglarlo: dos clientes pasaban la comprobación y ambos guardaban."""
    from sqlalchemy.exc import IntegrityError

    from models import Cita, Cliente, ahora_local
    with app.app_context():
        cli = Cliente(nombre="A", telefono="1")
        db.session.add(cli)
        db.session.flush()
        ini = ahora_local() + timedelta(days=1)
        for _ in range(2):
            db.session.add(Cita(cliente_id=cli.id, barbero_id=3, inicio=ini,
                                fin=ini + timedelta(hours=1),
                                total_centavos=25000))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_un_cobro_de_mostrador_no_choca_con_otro(app):
    """El índice no aplica a mostrador: ahí no hay carrera —el barbero tiene a
    la persona enfrente— y el `inicio` es «ahora», que se repite."""
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobro_directo(ramiro, [1], barbero_id=3)
        db.session.commit()
        caja.cobro_directo(ramiro, [1], barbero_id=3)
        db.session.commit()      # no debe reventar


# --- El migrador también crea índices ----------------------------------------

def test_el_migrador_crea_indices_que_faltan(tmp_path):
    """`create_all()` tampoco los crea sobre una tabla existente: el índice
    único no aparecía en la base de Ramiro, sólo en una recién hecha."""
    import sqlite3

    ruta = tmp_path / "vieja.db"

    class C(Config):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{ruta}"
        TESTING = True

    app = crear_app(C)
    with app.app_context():
        db.create_all()
    con = sqlite3.connect(ruta)
    con.execute("DROP INDEX ix_cita_hueco_unico")
    con.commit()
    con.close()

    crear_app(C)          # el arranque tiene que reponerlo

    con = sqlite3.connect(ruta)
    indices = {r[0] for r in con.execute(
        "select name from sqlite_master where type='index'")}
    con.close()
    assert "ix_cita_hueco_unico" in indices


# --- El resumen de la reserva no puede decir "A las 1 h" ---------------------

def test_el_resumen_pone_la_hora_no_la_duracion(app):
    """Las dos ramas del condicional imprimían lo mismo, así que al elegir hora
    el resumen decía «A las 1 h». la agenda de referencia lo escribe así por traducción
    automática; aquí se pone la hora, que es el dato que se confirma."""
    c = app.test_client()
    c.post("/reservar/servicio/1")
    c.post("/reservar/profesional/cualquiera")
    dia = hora = None
    for cand in re.findall(r'href="[^"]*?/reservar/hora\?dia=([\d-]+)"',
                           c.get("/reservar/hora").get_data(as_text=True)):
        h = c.get(f"/reservar/hora?dia={cand}").get_data(as_text=True)
        m = re.search(r'name="hora" value="([^"]+)"', h)
        if m:
            dia, hora = cand, m.group(1)
            break
    assert dia, "ningún día con huecos"
    c.post("/reservar/hora", data={"dia": dia, "hora": hora})
    texto = c.get("/reservar/confirmar").get_data(as_text=True)
    assert "A las 1 h" not in texto
    assert f"A las {hora}" in texto
