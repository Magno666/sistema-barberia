"""Que el conteo no acuse a nadie de una fuga que no existe.

EL BUG QUE ESTO CIERRA, y era el peor de toda la app. Contar el almacén tarda
y la barbería no cierra mientras tanto. Ramiro abría el conteo a las 7, Memo
vendía una pomada a las 7:10 —registrada, con su nombre, todo bien— y al
cerrar el sistema comparaba contra la foto de las 7: acusaba a Memo de un
faltante de $95 que no existía, y encima dejaba el stock mal. Su venta contaba
dos veces, como venta y como faltante.

Justo al revés de lo que esta app promete. Un reporte que inventa fugas es
peor que no tener reporte: destruye la confianza en el único número que
importa, y de paso la del dueño en su gente.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import almacen
from app import crear_app
from config import Config
from models import (COMPRA, MERMA, ROL_BARBERO, ROL_DUENO, VENTA, Producto,
                    Usuario, db)


@pytest.fixture
def app(tmp_path):
    class C(Config):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 'conteo.db'}"
        TESTING = True

    app = crear_app(C)
    with app.app_context():
        db.drop_all()
        db.create_all()
        f = Usuario(nombre="Ramiro", usuario="ramiro", rol=ROL_DUENO)
        f.set_password("x")
        m = Usuario(nombre="Memo", usuario="memo", rol=ROL_BARBERO)
        m.set_password("x")
        db.session.add_all([f, m])
        db.session.add(Producto(nombre="Pomada", stock_actual=10, stock_minimo=2,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        db.session.commit()
        yield app
        db.session.remove()


def contar_y_cerrar(app, contado, movimientos=()):
    """Abre, deja que pasen cosas mientras se cuenta, cuenta y cierra."""
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        memo = Usuario.query.filter_by(usuario="memo").first()
        producto = Producto.query.one()

        conteo = almacen.abrir_conteo(ramiro)
        db.session.commit()

        for tipo, cantidad in movimientos:
            almacen.registrar_movimiento(producto, memo, tipo, cantidad,
                                         motivo="durante el conteo")
            db.session.commit()

        for linea in conteo.lineas:
            almacen.guardar_conteo_linea(linea, contado)
        db.session.commit()

        almacen.cerrar_conteo(conteo, ramiro)
        db.session.commit()

        return (Producto.query.one().stock_actual,
                almacen.resumen_fugas()["total_centavos"],
                conteo.id)


def test_sin_movimientos_y_todo_cuadra_no_hay_fuga(app):
    stock, fuga, _ = contar_y_cerrar(app, contado=10)
    assert (stock, fuga) == (10, 0)


def test_una_venta_registrada_durante_el_conteo_no_es_una_fuga(app):
    """EL CASO DEL BUG. Memo hizo todo bien: no se le puede acusar."""
    stock, fuga, _ = contar_y_cerrar(app, contado=9, movimientos=[(VENTA, 1)])
    assert fuga == 0, "una venta registrada no puede contarse como faltante"
    assert stock == 9, "y el stock tiene que quedar en lo que hay de verdad"


def test_lo_que_falta_sin_registrar_si_es_una_fuga(app):
    """Que arreglar lo anterior no haya apagado la alarma de verdad."""
    stock, fuga, _ = contar_y_cerrar(app, contado=9)
    assert fuga == 9500 and stock == 9


def test_venta_registrada_Y_fuga_real_a_la_vez(app):
    """El caso difícil: se vendió 1 con nombre y desapareció 1 sin nombre.
    Sólo el segundo es fuga."""
    stock, fuga, _ = contar_y_cerrar(app, contado=8, movimientos=[(VENTA, 1)])
    assert fuga == 9500, "no puede cobrar los dos, sólo el que nadie registró"
    assert stock == 8


def test_una_compra_durante_el_conteo_tampoco_confunde(app):
    """Llega el proveedor mientras se cuenta: 10 + 5 = 15 en el estante."""
    stock, fuga, _ = contar_y_cerrar(app, contado=15, movimientos=[(COMPRA, 5)])
    assert (stock, fuga) == (15, 0)


def test_una_merma_registrada_durante_el_conteo_no_se_cobra_dos_veces(app):
    """La merma ya se contabiliza como pérdida al registrarla. Si además
    saliera como faltante, el reporte cobraría el doble."""
    stock, fuga, _ = contar_y_cerrar(app, contado=9,
                                     movimientos=[(MERMA, 1)])
    assert fuga == 9500, f"la merma vale 95, no 190 (salió {fuga/100})"
    assert stock == 9


def test_el_conteo_guarda_lo_que_se_movio_mientras_se_contaba(app):
    """Para que Ramiro entienda de dónde salió el número."""
    _, _, cid = contar_y_cerrar(app, contado=9, movimientos=[(VENTA, 1)])
    with app.app_context():
        from models import Conteo
        linea = db.session.get(Conteo, cid).lineas[0]
        assert linea.stock_sistema == 10        # al abrir
        assert linea.stock_al_cerrar == 9       # al cerrar
        assert linea.movido_durante_el_conteo == -1
        assert linea.diferencia == 0            # y por eso no es fuga


def test_el_motivo_del_ajuste_explica_el_movimiento_intermedio(app):
    """El motivo tiene que poder leerse dentro de seis meses y entenderse."""
    contar_y_cerrar(app, contado=8, movimientos=[(VENTA, 1)])
    with app.app_context():
        from models import AJUSTE, Movimiento
        ajuste = Movimiento.query.filter_by(tipo=AJUSTE).one()
        assert "durante el conteo" in ajuste.motivo
        assert "9 en sistema, 8 real" in ajuste.motivo
