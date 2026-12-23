"""Los reportes son lo que cierra el trato: tienen que decir la verdad."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import crear_app
from config import Config
from models import (MERMA, ROL_BARBERO, ROL_DUENO, VENTA, Conteo, Producto,
                    Usuario, db)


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
        db.session.add(Producto(nombre="Pomada", stock_actual=40, stock_minimo=5,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        db.session.commit()
        yield app
        db.session.remove()


def entrar(app, quien):
    c = app.test_client()
    c.post("/entrar", data={"usuario": quien, "password": "secreto123"})
    return c


def test_el_barbero_no_entra_a_reportes(app):
    c = entrar(app, "memo")
    assert c.get("/reportes/").status_code == 302
    assert c.get("/reportes/historial").status_code == 302


def test_merma_y_ajuste_salen_separados_en_pantalla(app):
    """Si se suman en un solo numero, se esconde lo que se investiga."""
    memo = entrar(app, "memo")
    ramiro = entrar(app, "ramiro")
    with app.app_context():
        pid = Producto.query.one().id

    memo.post(f"/inventario/{pid}/mover",
               data={"tipo": MERMA, "cantidad": "2", "motivo": "rotura"})
    ramiro.post("/inventario/conteo", data={})
    with app.app_context():
        c = Conteo.query.one()
        cid, lid = c.id, c.lineas[0].id
    ramiro.post(f"/inventario/conteo/{cid}", data={f"contado_{lid}": "35"})  # faltan 3
    ramiro.post(f"/inventario/conteo/{cid}/cerrar")

    h = ramiro.get("/reportes/?rango=todo").get_data(as_text=True)
    assert "190 MXN" in h      # merma: 2 x 95
    assert "285 MXN" in h      # ajuste: 3 x 95
    assert "475 MXN" in h      # total
    assert "con explicación" in h and "sin explicación" in h


def test_el_corte_de_caja_usa_el_precio_congelado(app):
    """Si Ramiro sube el precio manana, lo vendido ayer se vendio al de ayer.

    El corte ahora suma servicios Y producto; aqui solo hay producto, asi que
    el total es el del producto.
    """
    memo = entrar(app, "memo")
    with app.app_context():
        pid = Producto.query.one().id
    memo.post(f"/inventario/{pid}/mover", data={"tipo": VENTA, "cantidad": "3"})

    with app.app_context():
        Producto.query.one().precio_venta_centavos = 99900     # sube el precio
        db.session.commit()

    h = entrar(app, "ramiro").get("/reportes/?rango=todo").get_data(as_text=True)
    assert "540 MXN" in h                 # 3 x 180, no 3 x 999
    assert "3 piezas" in h


def test_el_reporte_dice_quien_registro_cada_perdida(app):
    memo = entrar(app, "memo")
    with app.app_context():
        pid = Producto.query.one().id
    memo.post(f"/inventario/{pid}/mover",
               data={"tipo": MERMA, "cantidad": "4", "motivo": "se echo a perder"})

    h = entrar(app, "ramiro").get("/reportes/?rango=todo").get_data(as_text=True)
    assert "Memo" in h and "380 MXN" in h
    # Y se dice explicitamente que no es una acusacion
    assert "no quién la causó" in h


def test_el_historial_filtra_por_empleado(app):
    memo = entrar(app, "memo")
    ramiro = entrar(app, "ramiro")
    with app.app_context():
        pid = Producto.query.one().id
        mid = Usuario.query.filter_by(usuario="memo").first().id
    memo.post(f"/inventario/{pid}/mover", data={"tipo": VENTA, "cantidad": "1"})
    ramiro.post(f"/inventario/{pid}/mover", data={"tipo": "compra", "cantidad": "10"})

    # Se cuentan las tarjetas de la lista, no las palabras de la pagina: el
    # <select> de filtros tambien dice "Compra" y ensuciaria la asercion.
    sin_filtro = ramiro.get("/reportes/historial?rango=todo").get_data(as_text=True)
    assert sin_filtro.count('class="card linea-mov"') == 2

    solo_memo = ramiro.get(
        f"/reportes/historial?usuario={mid}&rango=todo").get_data(as_text=True)
    assert solo_memo.count('class="card linea-mov"') == 1
    assert "Memo" in solo_memo


def test_hoy_arranca_a_medianoche_de_guadalajara(app):
    """Un corte de caja que arrastra lo de ayer no es un corte de caja. Y el
    día es el del reloj de la pared, no el de UTC."""
    from datetime import timedelta

    from models import Movimiento
    memo = entrar(app, "memo")
    with app.app_context():
        pid = Producto.query.one().id
    memo.post(f"/inventario/{pid}/mover", data={"tipo": VENTA, "cantidad": "5"})

    with app.app_context():
        # Justo ANTES de que empezara el día del negocio: dentro de las últimas
        # 24 h pero fuera de hoy.
        #
        # Antes se calculaba como "00:01 UTC menos media hora", que daba por
        # hecho que el día arrancaba a medianoche UTC. Con la frontera correcta
        # —medianoche en Guadalajara— ese instante cae DENTRO del día del
        # negocio según la hora a la que se corra la prueba. Se ancla a la
        # frontera de verdad y deja de depender del reloj.
        from models import medianoche_utc
        m = Movimiento.query.one()
        m.creado_en = medianoche_utc() - timedelta(minutes=1)
        db.session.commit()

    h = entrar(app, "ramiro").get("/reportes/?rango=hoy").get_data(as_text=True)
    assert "0 piezas" in h


def test_un_rango_inventado_no_revienta(app):
    r = entrar(app, "ramiro").get("/reportes/?rango=loquesea")
    assert r.status_code == 200
