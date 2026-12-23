"""Que actualizar el programa no reviente la base de Ramiro.

`create_all()` crea tablas que faltan pero NUNCA altera una que ya existe. En
mi máquina siempre funciona, porque la base es nueva; en la de Ramiro, que ya
tiene meses de movimientos, agregar un campo revienta con "no such column" —
y borrarla y rehacerla no es opción.

Es el código que menos se ejecuta y el que más caro sale si falla: sólo corre
el día de la actualización, delante del cliente.
"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import migraciones
from app import crear_app
from config import Config
from models import ROL_DUENO, Producto, Usuario, db


def app_con(ruta):
    class C(Config):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{ruta}"
        TESTING = True
    return crear_app(C)


@pytest.fixture
def base_con_datos(tmp_path):
    """Una base «vieja»: creada y llena antes de que existiera el campo nuevo."""
    ruta = tmp_path / "vieja.db"
    app = app_con(ruta)
    with app.app_context():
        db.create_all()
        u = Usuario(nombre="Ramiro", usuario="ramiro", rol=ROL_DUENO)
        u.set_password("x")
        db.session.add(u)
        db.session.add(Producto(nombre="Pomada", stock_actual=42, stock_minimo=2,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        db.session.commit()
    # Se le quita la columna a mano, para simular una base anterior al cambio.
    con = sqlite3.connect(ruta)
    con.execute("ALTER TABLE productos DROP COLUMN foto")
    con.commit()
    con.close()
    return ruta


def columnas(ruta, tabla):
    con = sqlite3.connect(ruta)
    nombres = [r[1] for r in con.execute(f"PRAGMA table_info({tabla})")]
    con.close()
    return nombres


def test_una_base_vieja_arranca_y_se_actualiza_sola(base_con_datos):
    """Lo que va a pasar el día que Ramiro reciba una versión nueva."""
    assert "foto" not in columnas(base_con_datos, "productos")

    app = app_con(base_con_datos)          # crear_app aplica las migraciones

    assert "foto" in columnas(base_con_datos, "productos")
    with app.app_context():
        # Y lo que ya tenía sigue ahí, intacto.
        p = Producto.query.one()
        assert p.nombre == "Pomada" and p.stock_actual == 42
        assert Usuario.query.one().usuario == "ramiro"


def test_la_app_funciona_despues_de_migrar(base_con_datos):
    app = app_con(base_con_datos)
    c = app.test_client()
    c.post("/entrar", data={"usuario": "ramiro", "password": "x"})
    assert c.get("/inventario/").status_code == 200
    assert "Pomada" in c.get("/inventario/").get_data(as_text=True)


def test_migrar_dos_veces_no_hace_nada_la_segunda(base_con_datos):
    """Tiene que poder correr en cada arranque sin acumular daño."""
    app = app_con(base_con_datos)
    assert migraciones.aplicar(app, db) == []
    assert migraciones.aplicar(app, db) == []


def test_solo_agrega_nunca_borra(tmp_path):
    """Una columna que ya no está en el modelo se queda en la tabla.

    Borrarla perdería datos, y eso se hace a mano y a conciencia, nunca solo
    al arrancar.
    """
    ruta = tmp_path / "sobrante.db"
    app = app_con(ruta)
    with app.app_context():
        db.create_all()
    con = sqlite3.connect(ruta)
    con.execute("ALTER TABLE productos ADD COLUMN campo_viejo TEXT")
    con.commit()
    con.close()

    app_con(ruta)
    assert "campo_viejo" in columnas(ruta, "productos")


def test_agrega_varias_columnas_de_golpe(tmp_path):
    """Saltarse tres versiones de una vez también tiene que funcionar."""
    ruta = tmp_path / "atrasada.db"
    app = app_con(ruta)
    with app.app_context():
        db.create_all()
    con = sqlite3.connect(ruta)
    for tabla, col in [("productos", "foto"), ("servicios", "foto"),
                       ("conteo_lineas", "stock_al_cerrar"),
                       ("movimientos", "precio_venta_centavos")]:
        con.execute(f"ALTER TABLE {tabla} DROP COLUMN {col}")
    con.commit()
    con.close()

    app_con(ruta)
    assert "foto" in columnas(ruta, "productos")
    assert "foto" in columnas(ruta, "servicios")
    assert "stock_al_cerrar" in columnas(ruta, "conteo_lineas")
    assert "precio_venta_centavos" in columnas(ruta, "movimientos")


def test_una_tabla_que_falta_entera_la_crea_create_all(tmp_path):
    """El migrador sólo toca tablas existentes; de las nuevas se encarga
    `create_all()`. Entre los dos no puede quedar un hueco."""
    ruta = tmp_path / "sin_tabla.db"
    app = app_con(ruta)
    with app.app_context():
        db.create_all()
    con = sqlite3.connect(ruta)
    con.execute("DROP TABLE fotos")
    con.commit()
    con.close()

    app = app_con(ruta)
    with app.app_context():
        from models import Foto
        assert Foto.query.count() == 0        # existe otra vez y responde


def test_una_columna_obligatoria_no_tumba_el_arranque(tmp_path):
    """SQLite exige un default constante para añadir una columna NOT NULL a
    una tabla con filas. Si no lo hay se agrega opcional: es preferible a que
    la app de Ramiro no arranque."""
    ruta = tmp_path / "obligatoria.db"
    app = app_con(ruta)
    with app.app_context():
        db.create_all()
        u = Usuario(nombre="Ramiro", usuario="ramiro", rol=ROL_DUENO)
        u.set_password("x")
        db.session.add(u)
        db.session.commit()
    con = sqlite3.connect(ruta)
    con.execute("ALTER TABLE usuarios DROP COLUMN activo")   # NOT NULL default True
    con.commit()
    con.close()

    app = app_con(ruta)                       # no debe reventar
    assert "activo" in columnas(ruta, "usuarios")
    with app.app_context():
        assert Usuario.query.one().usuario == "ramiro"
