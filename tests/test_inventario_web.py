"""El recorrido completo tal como lo hará Ramiro el sábado, por HTTP.

No basta con que la lógica funcione: lo que se demuestra es la pantalla.
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import crear_app
from config import Config
from models import (AJUSTE, MERMA, ROL_BARBERO, ROL_DUENO, Conteo, Movimiento,
                    Producto, Usuario, db)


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
        db.session.add(Producto(nombre="Pomada", categoria="Styling", unidad="pieza",
                                stock_actual=40, stock_minimo=5,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        db.session.commit()
        yield app
        db.session.remove()


def entrar(app, quien):
    c = app.test_client()
    c.post("/entrar", data={"usuario": quien, "password": "secreto123"})
    return c


def pid(app):
    with app.app_context():
        return Producto.query.filter_by(nombre="Pomada").first().id


# --- Lo que ve cada quien -----------------------------------------------------

def test_el_barbero_no_ve_el_valor_del_almacen(app):
    h = entrar(app, "memo").get("/inventario/").get_data(as_text=True)
    assert "Valor del almacén" not in h
    assert "Pomada" in h                       # pero sí ve el producto y su stock


def test_el_dueno_si_ve_el_valor_del_almacen(app):
    h = entrar(app, "ramiro").get("/inventario/").get_data(as_text=True)
    assert "Valor del almacén" in h and "3,800 MXN" in h     # 40 x 95


def test_el_barbero_no_puede_dar_de_alta_productos(app):
    c = entrar(app, "memo")
    assert c.get("/inventario/nuevo").status_code == 302
    c.post("/inventario/nuevo", data={"nombre": "Fantasma", "precio_compra": "1",
                                      "precio_venta": "1", "stock_minimo": "0"})
    with app.app_context():
        assert Producto.query.filter_by(nombre="Fantasma").first() is None


# --- Registrar movimientos ----------------------------------------------------

def test_registrar_una_venta_deja_firma(app):
    c = entrar(app, "memo")
    c.post(f"/inventario/{pid(app)}/mover",
           data={"tipo": "venta", "cantidad": "3", "motivo": ""})
    with app.app_context():
        m = Movimiento.query.one()
        assert (m.tipo, m.cantidad, m.usuario.nombre) == ("venta", 3, "Memo")
        assert Producto.query.one().stock_actual == 37


def test_la_merma_sin_motivo_se_rechaza_en_la_ruta(app):
    c = entrar(app, "memo")
    r = c.post(f"/inventario/{pid(app)}/mover",
               data={"tipo": "merma", "cantidad": "2", "motivo": "   "},
               follow_redirects=True)
    assert "motivo" in r.get_data(as_text=True)
    with app.app_context():
        assert Movimiento.query.count() == 0
        assert Producto.query.one().stock_actual == 40


def test_el_barbero_no_puede_capturar_una_compra(app):
    """La compra es dinero saliendo: la captura el dueño. Ni con POST a mano."""
    c = entrar(app, "memo")
    c.post(f"/inventario/{pid(app)}/mover", data={"tipo": "compra", "cantidad": "50"})
    with app.app_context():
        assert Movimiento.query.count() == 0
        assert Producto.query.one().stock_actual == 40


def test_el_barbero_no_puede_ajustar_a_mano(app):
    """Un ajuste libre sería el boton exacto para tapar su propio faltante."""
    c = entrar(app, "memo")
    c.post(f"/inventario/{pid(app)}/mover", data={"tipo": AJUSTE, "cantidad": "-10"})
    with app.app_context():
        assert Movimiento.query.count() == 0


def test_no_se_saca_mas_de_lo_que_hay(app):
    c = entrar(app, "memo")
    r = c.post(f"/inventario/{pid(app)}/mover",
               data={"tipo": "venta", "cantidad": "999"}, follow_redirects=True)
    assert "sólo hay" in r.get_data(as_text=True)
    with app.app_context():
        assert Producto.query.one().stock_actual == 40


def test_el_stock_no_se_puede_editar_a_mano(app):
    """La puerta trasera clásica: cuadrar el número sin dejar rastro."""
    c = entrar(app, "ramiro")
    c.post(f"/inventario/{pid(app)}/editar",
           data={"nombre": "Pomada", "categoria": "Styling", "unidad": "pieza",
                 "stock_minimo": "5", "precio_compra": "95", "precio_venta": "180",
                 "stock_actual": "999", "stock": "999"})
    with app.app_context():
        assert Producto.query.one().stock_actual == 40      # ignorado


# --- El conteo, de principio a fin -------------------------------------------

def test_el_barbero_no_abre_conteos(app):
    c = entrar(app, "memo")
    c.post("/inventario/conteo", data={"nota": "mio"})
    with app.app_context():
        assert Conteo.query.count() == 0


def test_conteo_a_ciegas_no_ensena_el_numero_del_sistema(app):
    """Si ve 40 junto a la casilla, teclea 40 — sobre todo si es el que se lo lleva."""
    c = entrar(app, "ramiro")
    c.post("/inventario/conteo", data={"nota": "fin de mes"})
    with app.app_context():
        cid = Conteo.query.one().id
    h = entrar(app, "memo").get(f"/inventario/conteo/{cid}").get_data(as_text=True)
    assert "Pomada" in h
    assert "sistema 40" not in h
    assert not re.search(r'value="40"', h)


def test_recorrido_completo_destapa_la_fuga(app):
    """Todo cuadra... hasta que alguien cuenta el estante."""
    ramiro = entrar(app, "ramiro")
    memo = entrar(app, "memo")

    memo.post(f"/inventario/{pid(app)}/mover", data={"tipo": "venta", "cantidad": "5"})
    ramiro.post("/inventario/conteo", data={"nota": "fin de mes"})
    with app.app_context():
        c = Conteo.query.one()
        cid, lid = c.id, c.lineas[0].id

    # El estante dice 21, el sistema creía 35: faltan 14.
    memo.post(f"/inventario/conteo/{cid}", data={f"contado_{lid}": "21"})
    r = ramiro.post(f"/inventario/conteo/{cid}/cerrar", follow_redirects=True)
    h = r.get_data(as_text=True)

    assert "1,330 MXN" in h                      # 14 x 95, el faltante en pesos
    with app.app_context():
        assert Producto.query.one().stock_actual == 21          # ajustado a la realidad
        aj = Movimiento.query.filter_by(tipo=AJUSTE).one()
        assert aj.usuario.nombre == "Ramiro" and "en sistema" in aj.motivo
        assert Conteo.query.one().cerrado is True


def test_el_barbero_no_ve_el_faltante_en_pesos(app):
    ramiro = entrar(app, "ramiro")
    ramiro.post("/inventario/conteo", data={})
    with app.app_context():
        c = Conteo.query.one()
        cid, lid = c.id, c.lineas[0].id
    ramiro.post(f"/inventario/conteo/{cid}", data={f"contado_{lid}": "21"})
    ramiro.post(f"/inventario/conteo/{cid}/cerrar")

    h = entrar(app, "memo").get(f"/inventario/conteo/{cid}").get_data(as_text=True)
    assert "Faltante detectado" not in h and "1,330 MXN" not in h
    assert "sistema 40" in h              # ya cerrado: la comparación sí se ve


def test_no_se_cierra_un_conteo_a_medias(app):
    ramiro = entrar(app, "ramiro")
    ramiro.post("/inventario/conteo", data={})
    with app.app_context():
        cid = Conteo.query.one().id
    r = ramiro.post(f"/inventario/conteo/{cid}/cerrar", follow_redirects=True)
    assert "Faltan" in r.get_data(as_text=True)
    with app.app_context():
        assert Conteo.query.one().cerrado is False


def test_el_historial_muestra_quien_y_cuando(app):
    memo = entrar(app, "memo")
    memo.post(f"/inventario/{pid(app)}/mover",
               data={"tipo": MERMA, "cantidad": "2", "motivo": "se cayó el frasco"})
    h = memo.get(f"/inventario/{pid(app)}").get_data(as_text=True)
    assert "Memo" in h and "se cayó el frasco" in h and "Merma" in h
    assert "40" in h and "38" in h                  # el antes y el después
