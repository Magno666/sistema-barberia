"""Dos personas a la vez. Con hilos de verdad y una base en disco de verdad.

EL CASO REAL: dos barberos venden la última pomada al mismo tiempo desde sus
celulares. Leyendo-a-memoria-y-escribiendo, los dos leen "queda 1", los dos
escriben "queda 0", y quedan DOS ventas de un producto que sólo había uno. El
stock final cuadra por casualidad y el historial —que es lo único que esta app
vende— miente.

Pasa cuando el negocio está lleno, que es justo cuando importa.
"""
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import almacen
from app import crear_app
from config import Config
from models import (COMPRA, MERMA, ROL_BARBERO, ROL_DUENO, VENTA, Movimiento,
                    Producto, Usuario, db)


@pytest.fixture
def app(tmp_path):
    # En DISCO, no en memoria: con `:memory:` cada hilo tendría su propia base
    # y la prueba pasaría sin probar nada.
    class C(Config):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 'concurrencia.db'}"
        TESTING = True

    app = crear_app(C)
    with app.app_context():
        db.drop_all()
        db.create_all()
        for nombre, login, rol in [("Chava", "chava", ROL_BARBERO),
                                   ("Memo", "memo", ROL_BARBERO),
                                   ("Beto", "beto", ROL_BARBERO),
                                   ("Ramiro", "ramiro", ROL_DUENO)]:
            u = Usuario(nombre=nombre, usuario=login, rol=rol)
            u.set_password("x")
            db.session.add(u)
        db.session.commit()
    yield app


def con_producto(app, stock):
    with app.app_context():
        db.session.add(Producto(nombre="Pomada", stock_actual=stock, stock_minimo=0,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        db.session.commit()


def a_la_vez(app, quienes, tipo, cantidad, motivo=None):
    """Todos empujan en el mismo instante gracias a la barrera."""
    resultados = []
    barrera = threading.Barrier(len(quienes))
    cerrojo = threading.Lock()

    def trabajo(login):
        with app.app_context():
            u = Usuario.query.filter_by(usuario=login).first()
            p = Producto.query.first()
            barrera.wait()
            try:
                almacen.registrar_movimiento(p, u, tipo, cantidad, motivo=motivo)
                db.session.commit()
                ok = True
            except Exception:
                db.session.rollback()
                ok = False
            with cerrojo:
                resultados.append(ok)

    hilos = [threading.Thread(target=trabajo, args=(q,)) for q in quienes]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    return resultados


def estado(app):
    with app.app_context():
        return Producto.query.first().stock_actual, Movimiento.query.count()


# --- La carrera por la última pieza ------------------------------------------

def test_dos_barberos_no_pueden_vender_la_misma_ultima_pieza(app):
    con_producto(app, 1)
    resultados = a_la_vez(app, ["chava", "memo"], VENTA, 1)
    stock, movimientos = estado(app)

    assert sum(resultados) == 1, "sólo uno debería lograrlo"
    assert stock == 0
    assert movimientos == 1, "un movimiento de más es un historial que miente"


def test_con_tres_piezas_y_cuatro_compradores_sobra_uno(app):
    con_producto(app, 3)
    resultados = a_la_vez(app, ["chava", "memo", "beto", "ramiro"], VENTA, 1)
    stock, movimientos = estado(app)

    assert sum(resultados) == 3
    assert stock == 0 and movimientos == 3


def test_el_stock_nunca_queda_en_negativo(app):
    con_producto(app, 2)
    a_la_vez(app, ["chava", "memo", "beto", "ramiro"], VENTA, 1)
    stock, _ = estado(app)
    assert stock >= 0, "vender lo que no hay deja el almacén en números rojos"


# --- Que el historial siga cuadrando con el stock ----------------------------

def test_la_cadena_de_movimientos_reconstruye_el_stock(app):
    """La prueba de fuego de la trazabilidad: sumar el historial tiene que dar
    exactamente lo que dice el producto. Si no, el reporte de fugas miente."""
    con_producto(app, 10)
    a_la_vez(app, ["chava", "memo", "beto", "ramiro"], VENTA, 2)
    a_la_vez(app, ["chava", "memo"], MERMA, 1, motivo="se cayó")
    a_la_vez(app, ["ramiro", "beto"], COMPRA, 5)

    with app.app_context():
        p = Producto.query.first()
        suma = sum(m.stock_despues - m.stock_antes for m in Movimiento.query.all())
        assert 10 + suma == p.stock_actual, (
            f"el historial suma {suma} sobre 10 = {10 + suma}, "
            f"pero el producto dice {p.stock_actual}")


def test_ningun_movimiento_se_pisa_con_otro(app):
    """stock_antes y stock_despues no se pueden repetir entre movimientos:
    si dos dicen «de 5 pasé a 4», uno de los dos es mentira."""
    con_producto(app, 20)
    for _ in range(4):
        a_la_vez(app, ["chava", "memo", "beto", "ramiro"], VENTA, 1)

    with app.app_context():
        pares = [(m.stock_antes, m.stock_despues) for m in Movimiento.query.all()]
        assert len(pares) == len(set(pares)), f"movimientos duplicados: {pares}"
