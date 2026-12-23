"""Lo que destapó la octava revisión.

Dos de los cinco eran **el mismo agujero ya cerrado en otro sitio, por otra
puerta**: la existencia se leía en el mensaje de error, y el rol no se
comprobaba al elegir profesional aunque sí al cobrar. Por eso aquí no sólo se
prueban los cinco casos, sino que se barre la CLASE (el último bloque).
"""
import os
import re
import sys
from datetime import date, datetime, time, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import almacen
from app import crear_app
from config import Config
from models import (ROL_BARBERO, ROL_DIOS, ROL_DUENO, Bloqueo, Horario,
                    Producto, Servicio, Usuario, ahora_local, db)
from util import fecha_valida, momento_valido

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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
                                   ("Admin", "admin", ROL_DIOS),
                                   ("Memo", "memo", ROL_BARBERO)]:
            u = Usuario(nombre=nombre, usuario=login, rol=rol)
            u.set_password("secreto123")
            db.session.add(u)
        db.session.add(Producto(nombre="Pomada", stock_actual=37, stock_minimo=5,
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


def avisos(respuesta):
    return [a.strip() for a in re.findall(r'aviso aviso-error">([^<]+)',
                                          respuesta.get_data(as_text=True))]


# --- La existencia, por la puerta del mensaje de error -----------------------

def test_el_error_de_stock_no_delata_la_existencia_durante_un_conteo(app):
    """MISMA FUGA, DISTINTA PUERTA. `/inventario/` ya tapaba el número, pero
    pedir 999 devolvía «sólo hay 37 pieza» en el aviso. Una defensa que se
    rodea con un clic no es una defensa."""
    with app.app_context():
        almacen.abrir_conteo(Usuario.query.filter_by(usuario="ramiro").first())
        db.session.commit()

    r = entrar(app, "memo").post("/inventario/1/mover",
                                  data={"tipo": "venta", "cantidad": "999"},
                                  follow_redirects=True)
    assert avisos(r), "no avisó de nada"
    assert "37" not in avisos(r)[0], f"delata la existencia: {avisos(r)[0]}"
    assert "No hay suficiente" in avisos(r)[0]


def test_sin_conteo_el_error_si_dice_cuanto_hay(app):
    """Fuera del conteo el dato ayuda: «sólo hay 37» le dice qué hacer."""
    r = entrar(app, "memo").post("/inventario/1/mover",
                                  data={"tipo": "venta", "cantidad": "999"},
                                  follow_redirects=True)
    assert "37" in avisos(r)[0]


# --- El rol al elegir profesional --------------------------------------------

@pytest.mark.parametrize("quien", ["ramiro", "admin"])
def test_no_se_puede_reservar_con_el_dueno_ni_con_el_dios(app, quien):
    """El mismo hueco ya cerrado en `caja.cobro_directo`: se comprobaba
    `activo` pero no el ROL, así que la cita quedaba a nombre del superadmin y
    se le ponía en su agenda."""
    with app.app_context():
        uid = Usuario.query.filter_by(usuario=quien).first().id

    c = app.test_client()
    c.post("/reservar/servicio/1")
    c.post(f"/reservar/profesional/{uid}")
    with c.session_transaction() as s:
        assert s.get("reserva", {}).get("barbero_id") is None


def test_disponibilidad_tampoco_le_da_hueco_a_quien_no_es_barbero(app):
    """La guarda tiene que estar también en la comprobación final, no sólo en
    la ruta: es la que decide justo antes de guardar."""
    import disponibilidad
    with app.app_context():
        dueno = Usuario.query.filter_by(usuario="ramiro").first()
        ini = ahora_local() + timedelta(days=1)
        assert disponibilidad.barbero_libre_en(
            ini, ini + timedelta(hours=1), dueno.id) is None


# --- Fechas fuera de rango ---------------------------------------------------

@pytest.mark.parametrize("ruta", [
    "/panel/agenda/?dia=9999-12-31", "/panel/agenda/?dia=0001-01-01",
    "/panel/agenda/?dia=basura", "/reservar/hora?dia=9999-12-31",
])
def test_una_fecha_extrema_no_da_500(app, ruta):
    """Lo que importa es que NO sea un 500. Un 302 está bien: el wizard
    redirige cuando el carrito está vacío, que es su comportamiento normal."""
    assert entrar(app).get(ruta).status_code < 500


def test_reservar_una_hora_del_ano_9999_se_rechaza(app):
    """Sin acotar, el POST llegaba hasta `ocupado_de`, donde `dia + 1 día`
    revienta: un 500 en la página pública más usada, sin estar identificado."""
    c = app.test_client()
    c.post("/reservar/servicio/1")
    c.post("/reservar/profesional/cualquiera")
    r = c.post("/reservar/hora", data={"dia": "9999-12-31", "hora": "12:00"},
               follow_redirects=True)
    assert r.status_code == 200
    with c.session_transaction() as s:
        assert s.get("reserva", {}).get("inicio") is None


def test_un_bloqueo_con_el_ano_mal_tecleado_se_rechaza(app):
    """Además de tumbar la página pública, no salía en la lista de bloqueos
    activos, así que no se podía ni borrar el que la estaba wedgeando."""
    r = entrar(app).post("/panel/agenda/bloqueos",
                         data={"inicio": "2026-09-10T10:00",
                               "fin": "9999-12-31T23:00"},
                         follow_redirects=True)
    assert "demasiado lejos" in r.get_data(as_text=True)
    with app.app_context():
        assert Bloqueo.query.count() == 0


def test_un_bloqueo_largo_no_hace_dar_millones_de_vueltas(app):
    """El bucle recorría el bloqueo ENTERO en vez de la ventana pedida."""
    import disponibilidad
    with app.app_context():
        hoy = ahora_local().date()
        db.session.add(Bloqueo(inicio=datetime.combine(hoy, time(0, 0)),
                               fin=datetime.combine(hoy + timedelta(days=3000),
                                                    time(0, 0)),
                               motivo="larguísimo"))
        db.session.commit()
        dias = [hoy + timedelta(days=i) for i in range(30)]
        # Si recorriera los 3000 días por barbero, esto tardaría lo suyo.
        ocupados = disponibilidad.ocupado_de_rango(dias[0], dias[-1], [3])
        assert len(ocupados) <= 30, f"{len(ocupados)} días apuntados de 30"


# --- El barrido de la CLASE, para que no se abra otra puerta -----------------

def test_todas_las_fechas_entran_por_la_puerta_acotada():
    """Había CUATRO sitios que parseaban una fecha y sólo uno estaba acotado.
    Una regla repetida en tres sitios y olvidada en el cuarto no es una regla:
    ahora la puerta es `util.fecha_valida` / `util.momento_valido`."""
    sueltos = []
    for archivo in ("agenda.py", "reservas.py", "negocio.py", "reportes.py",
                    "inventario.py", "caja.py"):
        for n, linea in enumerate(open(os.path.join(RAIZ, archivo)), 1):
            if "fromisoformat" in linea and not linea.strip().startswith("#"):
                # `reservas` reconstruye lo que él mismo guardó en la sesión,
                # que ya pasó por la puerta acotada al entrar.
                if archivo == "reservas.py" and "carrito[" in linea:
                    continue
                sueltos.append(f"{archivo}:{n}")
    assert not sueltos, f"fechas sin acotar: {sueltos}"


@pytest.mark.parametrize("texto", ["9999-12-31", "0001-01-01", "basura", "",
                                   None, "2026-13-45"])
def test_la_puerta_acotada_rechaza_lo_imposible(texto):
    assert fecha_valida(texto) is None
    assert momento_valido(texto) is None


def test_la_puerta_acotada_acepta_lo_razonable():
    hoy = date.today()
    assert fecha_valida(hoy.isoformat()) == hoy
    assert fecha_valida((hoy + timedelta(days=365)).isoformat())
    assert momento_valido(f"{hoy.isoformat()}T10:00")


def test_ningun_sitio_comprueba_activo_sin_comprobar_el_rol():
    """Dos veces se coló un `activo` sin `rol`: al cobrar de mostrador y al
    elegir profesional. Donde se elige a QUIÉN atiende, va el rol."""
    for archivo, marca in (("reservas.py", "elegir_profesional"),
                           ("caja.py", "cobro_directo")):
        fuente = open(os.path.join(RAIZ, archivo)).read()
        cuerpo = fuente[fuente.index(f"def {marca}"):][:1600]
        assert "ROL_BARBERO" in cuerpo, f"{archivo}:{marca} no comprueba el rol"
