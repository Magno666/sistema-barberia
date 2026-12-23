"""Lo que importa: que el sistema CACHE la fuga que el inventario básico no vio.

Estas pruebas existen porque el dolor de Ramiro no fue "no sé cuánto tengo",
fue "todo cuadraba y aun así faltaba dinero".
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from almacen import (ErrorInventario, abrir_conteo, bajo_minimo, cerrar_conteo,
                     guardar_conteo_linea, registrar_movimiento, resumen_fugas,
                     valor_inventario_centavos)
from app import crear_app
from config import Config
from models import (AJUSTE, COMPRA, CONSUMO, MERMA, ROL_BARBERO, ROL_DUENO,
                    VENTA, Movimiento, Producto, Usuario, db)


class ConfigTest(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


@pytest.fixture
def app():
    app = crear_app(ConfigTest)
    with app.app_context():
        db.drop_all()
        db.create_all()
        yield app
        db.session.remove()


@pytest.fixture
def datos(app):
    ramiro = Usuario(nombre="Ramiro", usuario="ramiro", rol=ROL_DUENO)
    ramiro.set_password("x")
    memo = Usuario(nombre="Memo", usuario="memo", rol=ROL_BARBERO)
    memo.set_password("x")
    pomada = Producto(nombre="Pomada", stock_actual=40, stock_minimo=5,
                      precio_compra_centavos=9500, precio_venta_centavos=18000)
    shampoo = Producto(nombre="Shampoo 1L", stock_actual=37, stock_minimo=3,
                       precio_compra_centavos=18000, precio_venta_centavos=32000)
    db.session.add_all([ramiro, memo, pomada, shampoo])
    db.session.commit()
    return {"ramiro": ramiro, "memo": memo, "pomada": pomada, "shampoo": shampoo}


# --- La trazabilidad no es opcional ------------------------------------------

def test_todo_movimiento_guarda_quien_y_cuando(datos):
    m = registrar_movimiento(datos["pomada"], datos["memo"], VENTA, 2)
    db.session.commit()
    assert m.usuario.nombre == "Memo"
    assert m.creado_en is not None
    assert (m.stock_antes, m.stock_despues) == (40, 38)


def test_movimiento_sin_usuario_es_rechazado(datos):
    with pytest.raises(ErrorInventario, match="usuario"):
        registrar_movimiento(datos["pomada"], None, VENTA, 1)


def test_merma_exige_motivo(datos):
    """Si se perdió producto, alguien tiene que escribir por qué."""
    with pytest.raises(ErrorInventario, match="motivo"):
        registrar_movimiento(datos["pomada"], datos["memo"], MERMA, 1)
    ok = registrar_movimiento(datos["pomada"], datos["memo"], MERMA, 1,
                              motivo="se cayó y se rompió el frasco")
    assert ok.motivo == "se cayó y se rompió el frasco"


def test_no_se_puede_sacar_mas_de_lo_que_hay(datos):
    with pytest.raises(ErrorInventario, match="sólo hay"):
        registrar_movimiento(datos["pomada"], datos["memo"], VENTA, 999)
    assert datos["pomada"].stock_actual == 40      # no se movió nada


def test_el_costo_se_congela_al_costo_del_dia(datos):
    """Lo perdido en marzo se perdió al costo de marzo, no al de hoy."""
    m = registrar_movimiento(datos["pomada"], datos["memo"], MERMA, 2,
                             motivo="derrame")
    db.session.commit()
    datos["pomada"].precio_compra_centavos = 20000      # sube el proveedor
    db.session.commit()
    assert m.costo_unitario_centavos == 9500
    assert m.valor_centavos == 2 * 9500


# --- El escenario de Ramiro: cuadra, y aun así falta dinero ------------------

def test_operacion_normal_no_reporta_fugas(datos):
    registrar_movimiento(datos["pomada"], datos["memo"], COMPRA, 10)
    registrar_movimiento(datos["pomada"], datos["memo"], VENTA, 5)
    registrar_movimiento(datos["shampoo"], datos["memo"], CONSUMO, 3)
    db.session.commit()
    assert resumen_fugas()["total_centavos"] == 0      # todo cuadra consigo mismo


def test_el_conteo_fisico_destapa_la_fuga(datos):
    """El sistema decía que todo cuadraba. El estante dice otra cosa."""
    registrar_movimiento(datos["pomada"], datos["memo"], VENTA, 5)      # 40 -> 35
    registrar_movimiento(datos["shampoo"], datos["memo"], VENTA, 2)     # 37 -> 35
    db.session.commit()
    assert resumen_fugas()["total_centavos"] == 0

    c = abrir_conteo(datos["ramiro"], nota="conteo de fin de mes")
    db.session.commit()

    reales = {"Pomada": 21, "Shampoo 1L": 30}       # lo que HAY de verdad
    for linea in c.lineas:
        guardar_conteo_linea(linea, reales[linea.producto.nombre])
    db.session.commit()

    assert c.faltante_centavos == 14 * 9500 + 5 * 18000     # 133000 + 90000

    cerrar_conteo(c, datos["ramiro"])
    db.session.commit()

    # 1. El stock quedó igual a la realidad
    assert datos["pomada"].stock_actual == 21
    assert datos["shampoo"].stock_actual == 30
    # 2. Y la evidencia NO se borró
    assert resumen_fugas()["total_centavos"] == 223000
    assert c.cerrado and c.cerrado_por.nombre == "Ramiro"


def test_cerrar_conteo_deja_rastro_firmado(datos):
    c = abrir_conteo(datos["ramiro"])
    db.session.commit()
    for linea in c.lineas:
        guardar_conteo_linea(linea, linea.stock_sistema - 1)
    cerrar_conteo(c, datos["ramiro"])
    db.session.commit()

    ajustes = Movimiento.query.filter_by(tipo=AJUSTE).all()
    assert len(ajustes) == 2
    for m in ajustes:
        assert m.usuario.nombre == "Ramiro"
        assert "en sistema" in m.motivo          # queda el antes y el después
        assert m.conteo_id == c.id


def test_merma_y_ajuste_se_reportan_separados(datos):
    """Mezclarlas esconde lo que se investiga: una tiene explicación, la otra no."""
    registrar_movimiento(datos["pomada"], datos["memo"], MERMA, 2, motivo="rotura")
    c = abrir_conteo(datos["ramiro"])
    db.session.commit()
    for linea in c.lineas:
        faltan = 3 if linea.producto.nombre == "Pomada" else 0
        guardar_conteo_linea(linea, linea.stock_sistema - faltan)
    cerrar_conteo(c, datos["ramiro"])
    db.session.commit()

    por_tipo = resumen_fugas()["por_tipo"]
    assert por_tipo[MERMA] == 2 * 9500
    assert por_tipo[AJUSTE] == 3 * 9500
    assert MERMA in por_tipo and AJUSTE in por_tipo


def test_reporte_dice_que_producto_se_fuga_mas(datos):
    """No sólo el total: qué producto. Eso es lo accionable."""
    registrar_movimiento(datos["pomada"], datos["memo"], MERMA, 2, motivo="a")
    registrar_movimiento(datos["shampoo"], datos["memo"], MERMA, 4, motivo="b")
    db.session.commit()
    peor = resumen_fugas()["por_producto"][0]
    assert peor == ("Shampoo 1L", 4 * 18000)


def test_reporte_apunta_a_quien_registro(datos):
    registrar_movimiento(datos["pomada"], datos["memo"], MERMA, 3, motivo="a")
    registrar_movimiento(datos["pomada"], datos["ramiro"], MERMA, 1, motivo="b")
    db.session.commit()
    assert resumen_fugas()["por_usuario"][0] == ("Memo", 3 * 9500)


def test_un_sobrante_no_cuenta_como_fuga(datos):
    c = abrir_conteo(datos["ramiro"])
    db.session.commit()
    for linea in c.lineas:
        guardar_conteo_linea(linea, linea.stock_sistema + 5)     # sobra producto
    cerrar_conteo(c, datos["ramiro"])
    db.session.commit()
    assert resumen_fugas()["total_centavos"] == 0


# --- Guardas del conteo ------------------------------------------------------

def test_no_se_cierra_un_conteo_incompleto(datos):
    c = abrir_conteo(datos["ramiro"])
    db.session.commit()
    guardar_conteo_linea(c.lineas[0], 10)
    with pytest.raises(ErrorInventario, match="Faltan"):
        cerrar_conteo(c, datos["ramiro"])


def test_no_hay_dos_conteos_abiertos(datos):
    abrir_conteo(datos["ramiro"])
    db.session.commit()
    with pytest.raises(ErrorInventario, match="ya hay|Ya hay"):
        abrir_conteo(datos["ramiro"])


# --- Roles -------------------------------------------------------------------

def test_el_barbero_no_ve_dinero(datos):
    assert datos["ramiro"].ve_dinero is True
    assert datos["memo"].ve_dinero is False


def test_stock_bajo_y_valor_de_almacen(datos):
    assert bajo_minimo() == []
    registrar_movimiento(datos["shampoo"], datos["memo"], VENTA, 35)   # 37 -> 2
    db.session.commit()
    assert [p.nombre for p in bajo_minimo()] == ["Shampoo 1L"]
    assert valor_inventario_centavos() == 40 * 9500 + 2 * 18000
