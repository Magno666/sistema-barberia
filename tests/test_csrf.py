"""CSRF encendido a propósito: aquí se comprueba que de verdad bloquea.

Sin esto, una página cualquiera puede hacer que el navegador de Ramiro —con su
sesión de dueño abierta— dé de baja a un empleado o mueva inventario.
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import url_for

from app import crear_app
from config import Config
from models import ROL_BARBERO, ROL_DUENO, Producto, Usuario, db


class ConfigCSRF(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True
    CSRF_ACTIVO = True          # justo lo que se quiere probar


@pytest.fixture
def app():
    app = crear_app(ConfigCSRF)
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
        # Uno de CADA cosa: si no existe, su pantalla de detalle da 404 y la
        # barrida se la salta en silencio — que es justo como se escapó el
        # formulario de cobrar.
        from datetime import timedelta

        from models import (Cita, CitaServicio, Cliente, Conteo, ConteoLinea,
                            Foto, Horario, Servicio, ahora_local)
        serv = Servicio(nombre="Corte", duracion_min=60, precio_centavos=25000,
                        orden=1)
        cli = Cliente(nombre="Hector", telefono="3311112222")
        db.session.add_all([serv, cli])
        for d in range(7):
            db.session.add(Horario(dia=d, abre="10:00", cierra="20:00"))
        db.session.flush()

        ini = ahora_local() + timedelta(hours=2)
        cita = Cita(cliente_id=cli.id, barbero_id=1, inicio=ini,
                    fin=ini + timedelta(hours=1), total_centavos=25000)
        conteo = Conteo(abierto_por_id=1)
        foto = Foto(archivo="x.jpg", titulo="prueba")
        db.session.add_all([cita, conteo, foto])
        db.session.flush()
        db.session.add(CitaServicio(cita_id=cita.id, servicio_id=serv.id,
                                    precio_centavos=25000, duracion_min=60))
        db.session.add(ConteoLinea(conteo_id=conteo.id, producto_id=1,
                                   stock_sistema=40, costo_unitario_centavos=9500))
        db.session.commit()
        yield app
        db.session.remove()


def token_de(cliente, ruta="/entrar"):
    h = cliente.get(ruta).get_data(as_text=True)
    m = re.search(r'name="_csrf" value="([^"]+)"', h)
    return m.group(1) if m else None


def entrar(app, quien):
    c = app.test_client()
    t = token_de(c)
    c.post("/entrar", data={"usuario": quien, "password": "secreto123", "_csrf": t})
    return c


# --- Que el token exista y sirva ---------------------------------------------

def test_el_formulario_de_entrar_trae_token(app):
    assert token_de(app.test_client()) is not None


def test_con_token_valido_se_entra(app):
    c = entrar(app, "ramiro")
    assert c.get("/panel/").status_code == 200


def test_sin_token_no_se_entra(app):
    c = app.test_client()
    c.get("/entrar")
    r = c.post("/entrar", data={"usuario": "ramiro", "password": "secreto123"})
    assert r.status_code == 400
    assert c.get("/panel/").status_code == 302        # nunca hubo sesión


def test_con_token_inventado_se_rechaza(app):
    c = app.test_client()
    c.get("/entrar")
    r = c.post("/entrar", data={"usuario": "ramiro", "password": "secreto123",
                                "_csrf": "me-lo-invente"})
    assert r.status_code == 400


# --- El ataque real que esto evita -------------------------------------------

def test_una_pagina_ajena_no_puede_dar_de_baja_a_un_empleado(app):
    """El navegador de Ramiro manda la cookie solo; el token no lo tiene nadie más."""
    c = entrar(app, "ramiro")
    with app.app_context():
        uid = Usuario.query.filter_by(usuario="memo").first().id

    r = c.post(f"/equipo/{uid}/acceso")               # sin token, como haría el atacante
    assert r.status_code == 400
    with app.app_context():
        assert Usuario.query.filter_by(usuario="memo").first().activo is True


def test_una_pagina_ajena_no_puede_mover_inventario(app):
    c = entrar(app, "memo")
    with app.app_context():
        pid = Producto.query.one().id

    r = c.post(f"/inventario/{pid}/mover", data={"tipo": "venta", "cantidad": "40"})
    assert r.status_code == 400
    with app.app_context():
        assert Producto.query.one().stock_actual == 40


def test_una_pagina_ajena_no_puede_reservar(app):
    """La reserva publica tambien va protegida: si no, se llena la agenda de basura."""
    c = app.test_client()
    r = c.post("/reservar/servicio/1")
    assert r.status_code == 400


# --- Que el token esté en TODOS los formularios ------------------------------

def rutas_con_pantalla(app):
    """TODAS las rutas GET de la app, con los parametros ya rellenos.

    Antes esto era una lista escrita a mano y se quedo vieja: se agregaron las
    pantallas de cobro, nadie las anadio, y sus formularios salieron a
    produccion SIN TOKEN — el boton de cobrar devolvia 400. Una lista a mano
    solo prueba lo que alguien se acordo de escribir.

    Y descartar las rutas CON parametros dejaba fuera ocho pantallas de
    detalle y edicion, incluida `/panel/agenda/<id>/cobrar`, que es
    justamente la que se habia quedado sin token. Aqui se rellenan con los
    ids que existen en el fixture.
    """
    # Ids REALES de la base, no un 1 inventado: con un id que no existe la
    # pantalla da 404 y la barrida se la salta sin decir nada.
    from models import (Cita, Conteo, Foto, Producto, Servicio, Usuario)
    primero = lambda M: (M.query.order_by(M.id).first() or None)
    def id_de(M):
        x = primero(M)
        return x.id if x else None
    valores = {"pid": id_de(Producto), "sid": id_de(Servicio),
               "uid": id_de(Usuario), "cid": id_de(Conteo),
               "cita_id": id_de(Cita), "fid": id_de(Foto), "bid": None}
    valores = {k: v for k, v in valores.items() if v is not None}
    rutas = []
    for r in app.url_map.iter_rules():
        if "GET" not in r.methods or r.endpoint in ("static", "auth.logout"):
            continue
        if not r.arguments:
            rutas.append(str(r.rule))
            continue
        if not r.arguments <= set(valores):
            continue                     # un parametro que no sabemos rellenar
        try:
            rutas.append(url_for(r.endpoint, **{a: valores[a] for a in r.arguments}))
        except Exception:
            pass
    return sorted(set(rutas))


def test_la_barrida_alcanza_todas_las_pantallas(app):
    """Si manana se agrega una pantalla, esta prueba la incluye sola."""
    with app.app_context(), app.test_request_context():
        rutas = rutas_con_pantalla(app)
    assert len(rutas) >= 24, f"solo se descubrieron {len(rutas)} rutas"
    for parte in ("/panel/agenda/mostrador", "/inventario/conteo",
                  "/panel/negocio/horario", "/cobrar", "/mover", "/equipo/",
                  "/servicios/"):
        assert any(parte in r for r in rutas), f"la barrida no alcanza {parte}"


def formularios_sin_token(html):
    return [cuerpo for cuerpo in
            re.findall(r'<form[^>]*method="post"[^>]*>(.*?)</form>', html,
                       re.DOTALL | re.IGNORECASE)
            if 'name="_csrf"' not in cuerpo]


def test_ningun_formulario_post_se_quedo_sin_token(app):
    """Un formulario sin token no es un hueco de seguridad: es un boton roto.

    Peor aun, uno que falla solo cuando el usuario lo usa y solo en produccion
    (en pruebas el CSRF va apagado). Asi salio muerto el cobro entero.
    """
    c = entrar(app, "ramiro")
    with app.app_context(), app.test_request_context():
        rutas = rutas_con_pantalla(app)

    sin_token, vistas, saltadas = [], 0, []
    for ruta in rutas:
        r = c.get(ruta)
        # El QR sale en PNG: no es texto y no lleva formularios.
        if r.status_code != 200 or not r.mimetype.startswith("text/"):
            if r.mimetype.startswith("text/") or r.status_code != 200:
                saltadas.append(f"{ruta}={r.status_code}")
            continue
        vistas += 1
        if formularios_sin_token(r.get_data(as_text=True)):
            sin_token.append(ruta)

    # Sin esto, la barrida podia quedarse en cero pantallas y seguir en verde:
    # saltarse en silencio lo que no da 200 es la forma mas facil de que una
    # prueba deje de probar sin que nadie se entere.
    assert vistas >= 24, (
        f"solo se miraron {vistas} pantallas de {len(rutas)}. "
        f"Saltadas: {saltadas}")
    assert not sin_token, f"formularios sin token en: {sorted(set(sin_token))}"


def test_la_pantalla_de_entrar_tambien_se_barre(app):
    """`/entrar` redirige si ya hay sesion, asi que la barrida logueada se lo
    saltaba EN SILENCIO — y es el formulario que toca todo el mundo."""
    c = app.test_client()                      # sin sesion
    r = c.get("/entrar")
    assert r.status_code == 200
    assert not formularios_sin_token(r.get_data(as_text=True))


def test_el_wizard_de_reserva_tambien_se_barre(app):
    """Sus pantallas redirigen sin carrito, asi que la barrida las saltaba.
    Quitarle el token a la reserva entera y esta prueba seguia en verde."""
    from models import Servicio

    with app.app_context():
        sid = Servicio.query.first().id

    c = app.test_client()
    t = token_de(c, "/reservar")
    c.post(f"/reservar/servicio/{sid}", data={"_csrf": t})
    t = token_de(c, "/reservar/profesional")
    c.post("/reservar/profesional/cualquiera", data={"_csrf": t})

    # Y hasta el ÚLTIMO paso: `/reservar/confirmar` redirige mientras no haya
    # hora elegida, así que sin llegar hasta aquí su formulario —el que de
    # verdad crea la cita— nunca se miraba.
    #
    # Se busca el PRIMER día con huecos en vez de mirar sólo el de hoy: a las
    # siete de la tarde, con servicios de una hora y cierre a las ocho, hoy ya
    # no queda ninguno y la prueba fallaba según la hora a la que se corriera.
    dia = hora = None
    for candidato in re.findall(r'href="[^"]*?/reservar/hora\?dia=([\d-]+)"',
                                c.get("/reservar/hora").get_data(as_text=True)):
        h = c.get(f"/reservar/hora?dia={candidato}").get_data(as_text=True)
        encontrada = re.search(r'name="hora" value="([^"]+)"', h)
        if encontrada:
            dia, hora = candidato, encontrada.group(1)
            break
    assert dia and hora, "ningún día de los 30 tiene huecos libres"
    t = token_de(c, f"/reservar/hora?dia={dia}")
    c.post("/reservar/hora", data={"dia": dia, "hora": hora, "_csrf": t})

    for ruta in ("/reservar", "/reservar/profesional", "/reservar/hora",
                 "/reservar/confirmar"):
        r = c.get(ruta)
        assert r.status_code == 200, f"{ruta} -> {r.status_code}"
        assert not formularios_sin_token(r.get_data(as_text=True)), \
            f"formulario sin token en {ruta}"


def test_las_pantallas_con_datos_tambien_se_barren(app):
    """Un formulario que solo aparece cuando hay datos tambien tiene que
    llevar token. El de "No llego" vivia dentro de un bloque que la prueba
    nunca renderizaba porque el fixture no tenia citas pendientes."""
    from datetime import timedelta

    from models import Cita, Cliente, Servicio, ahora_local

    with app.app_context():
        s = Servicio(nombre="Corte", duracion_min=60, precio_centavos=25000)
        cli = Cliente(nombre="Hector", telefono="33")
        db.session.add_all([s, cli])
        db.session.flush()
        ini = ahora_local() - timedelta(hours=3)
        db.session.add(Cita(cliente_id=cli.id, barbero_id=1, inicio=ini,
                            fin=ini + timedelta(hours=1), total_centavos=25000))
        db.session.commit()

    c = entrar(app, "ramiro")
    for ruta in ("/panel/", "/panel/agenda/"):
        h = c.get(ruta).get_data(as_text=True)
        assert "sin cobrar" in h or "sin cerrar" in h, f"{ruta} no muestra pendientes"
        for cuerpo in re.findall(r'<form[^>]*method="post"[^>]*>(.*?)</form>',
                                 h, re.DOTALL | re.IGNORECASE):
            assert 'name="_csrf"' in cuerpo, f"formulario sin token en {ruta}"


def test_cobrar_sin_token_se_rechaza_pero_con_token_funciona(app):
    """La prueba que faltaba: el cobro entero estaba muerto en produccion."""
    from datetime import timedelta

    from models import Cita, Cliente, Servicio, ahora_local

    with app.app_context():
        s = Servicio(nombre="Corte", duracion_min=60, precio_centavos=25000)
        cli = Cliente(nombre="Hector", telefono="33")
        db.session.add_all([s, cli])
        db.session.flush()
        ini = ahora_local() - timedelta(hours=2)
        cita = Cita(cliente_id=cli.id, barbero_id=1, inicio=ini,
                    fin=ini + timedelta(hours=1), total_centavos=25000)
        db.session.add(cita)
        db.session.commit()
        cid = cita.id

    c = entrar(app, "ramiro")
    assert c.post(f"/panel/agenda/{cid}/cobrar",
                  data={"cobrado": "250"}).status_code == 400

    t = token_de(c, f"/panel/agenda/{cid}/cobrar")
    assert t, "la pantalla de cobrar no trae token"
    r = c.post(f"/panel/agenda/{cid}/cobrar",
               data={"cobrado": "250", "metodo_pago": "efectivo", "_csrf": t})
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Cita, cid).cobrado_centavos == 25000
