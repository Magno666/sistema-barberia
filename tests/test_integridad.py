"""Guardas de integridad y la llave maestra del servidor."""
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import crear_app
from config import Config
from models import ROL_BARBERO, ROL_DUENO, Producto, Servicio, Usuario, db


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
        db.session.add(Servicio(nombre="Corte de cabello", duracion_min=60,
                                precio_centavos=25000, orden=1))
        db.session.add(Producto(nombre="Pomada", stock_actual=10, stock_minimo=2,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        db.session.commit()
        yield app
        db.session.remove()


def entrar(app):
    c = app.test_client()
    c.post("/entrar", data={"usuario": "ramiro", "password": "secreto123"})
    return c


# --- Redirección abierta ------------------------------------------------------

@pytest.mark.parametrize("trampa", [
    "https://sitio-malo.com/robar",
    "//sitio-malo.com",
    "http://barberia.example.com.malo.com",
    "javascript:alert(1)",
    "\\\\sitio-malo.com",
])
def test_no_se_puede_mandar_a_ramiro_fuera_del_sitio(app, trampa):
    """`/entrar?next=<sitio malo>` es phishing con enlace legítimo y candado
    legítimo: Ramiro ve el dominio bueno, mete su contraseña de verdad, y
    acaba en la página del atacante ya «dentro»."""
    c = app.test_client()
    r = c.post(f"/entrar?next={trampa}",
               data={"usuario": "ramiro", "password": "secreto123"})
    destino = r.headers.get("Location", "")
    assert destino.startswith("/") and not destino.startswith("//"), \
        f"se fuga a {destino}"


def test_un_next_legitimo_si_se_respeta(app):
    """Que la guarda no rompa lo que sí debe funcionar: quien iba a Inventario
    y tuvo que entrar, tiene que acabar en Inventario."""
    c = app.test_client()
    r = c.post("/entrar?next=/inventario/",
               data={"usuario": "ramiro", "password": "secreto123"})
    assert r.headers["Location"] == "/inventario/"


def test_el_flujo_completo_de_sesion_vencida(app):
    """Toca una página, lo mandan a entrar, y al entrar vuelve a donde iba."""
    c = app.test_client()
    r = c.get("/reportes/")
    assert "next=/reportes/" in r.headers["Location"]
    c.post("/entrar?next=/reportes/",
           data={"usuario": "ramiro", "password": "secreto123"})
    assert c.get("/reportes/").status_code == 200


# --- Nombres repetidos --------------------------------------------------------

def test_no_se_pueden_crear_dos_servicios_con_el_mismo_nombre(app):
    """Indistinguibles en la reserva: el cliente no sabe cuál elegir."""
    c = entrar(app)
    r = c.post("/servicios/nuevo",
               data={"nombre": "corte de cabello", "duracion_min": "60",
                     "precio": "300", "categoria": "Corte"},
               follow_redirects=True)
    assert "Ya existe un servicio" in r.get_data(as_text=True)
    with app.app_context():
        assert Servicio.query.count() == 1


def test_no_se_pueden_crear_dos_productos_con_el_mismo_nombre(app):
    """Parten el inventario en dos y la fuga queda repartida entre ambos."""
    c = entrar(app)
    r = c.post("/inventario/nuevo",
               data={"nombre": "POMADA", "categoria": "x", "unidad": "pieza",
                     "stock_minimo": "1", "precio_compra": "90",
                     "precio_venta": "180"},
               follow_redirects=True)
    assert "Ya existe un producto" in r.get_data(as_text=True)
    with app.app_context():
        assert Producto.query.count() == 1


def test_editar_sin_cambiar_el_nombre_no_se_bloquea_a_si_mismo(app):
    """La guarda no puede confundir el registro consigo mismo."""
    c = entrar(app)
    with app.app_context():
        pid = Producto.query.one().id
    r = c.post(f"/inventario/{pid}/editar",
               data={"nombre": "Pomada", "categoria": "Styling", "unidad": "pieza",
                     "stock_minimo": "3", "precio_compra": "95",
                     "precio_venta": "180"}, follow_redirects=True)
    assert "Ya existe" not in r.get_data(as_text=True)
    with app.app_context():
        assert Producto.query.one().stock_minimo == 3


# --- La llave maestra del servidor -------------------------------------------

def test_la_herramienta_de_rescate_existe_y_se_explica_sola():
    """Si Ramiro olvida su contraseña —y va a pasar— tiene que haber salida."""
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, os.path.join(raiz, "gestionar.py"), "--help"],
                       capture_output=True, text=True, cwd=raiz)
    assert r.returncode == 0
    for orden in ("usuarios", "clave", "activar", "baja", "crear"):
        assert orden in r.stdout, f"falta la orden «{orden}»"


def test_la_clave_de_rescate_se_puede_dictar():
    from util import clave_dictable
    for _ in range(50):
        clave = clave_dictable()
        assert not (set(clave) & set("Il1O0")), f"«{clave}» tiene letras ambiguas"


# --- Avisos que evitan un problema en la calle -------------------------------

def test_dar_de_baja_a_un_barbero_avisa_de_sus_citas_pendientes(app):
    """Sin el aviso, el cliente llega el sábado y no hay quién lo atienda.

    Las citas NO se cancelan solas —Ramiro puede cubrirlas él o reasignarlas—
    pero tiene que enterarse.
    """
    from datetime import timedelta

    from models import Cita, Cliente, ahora_local

    with app.app_context():
        memo = Usuario.query.filter_by(usuario="memo").first()
        cli = Cliente(nombre="Hector", telefono="33")
        db.session.add(cli)
        db.session.flush()
        ini = ahora_local() + timedelta(days=2)
        db.session.add(Cita(cliente_id=cli.id, barbero_id=memo.id, inicio=ini,
                            fin=ini + timedelta(hours=1), total_centavos=25000))
        db.session.commit()
        uid = memo.id

    r = entrar(app).post(f"/equipo/{uid}/acceso", follow_redirects=True)
    texto = r.get_data(as_text=True)
    assert "1 cita" in texto and "Hector" in texto
    assert "Reasígnalas o cancélalas" in texto

    with app.app_context():
        # Y la cita sigue ahí: el aviso informa, no destruye.
        assert Cita.query.count() == 1


def test_sin_citas_pendientes_la_baja_no_alarma(app):
    """El aviso tiene que aparecer sólo cuando hace falta, o se vuelve ruido."""
    with app.app_context():
        uid = Usuario.query.filter_by(usuario="memo").first().id
    r = entrar(app).post(f"/equipo/{uid}/acceso", follow_redirects=True)
    assert "OJO" not in r.get_data(as_text=True)


def test_un_servicio_que_no_cabe_en_la_jornada_avisa(app):
    """Nunca ofrecería horas y el cliente vería una lista vacía sin saber por qué."""
    from models import Horario

    with app.app_context():
        for d in range(7):
            db.session.add(Horario(dia=d, abre="10:00", cierra="20:00",
                                   cerrado=False))
        db.session.commit()

    r = entrar(app).post("/servicios/nuevo",
                         data={"nombre": "Maratón", "duracion_min": "700",
                               "precio": "1000", "categoria": "x"},
                         follow_redirects=True)
    texto = r.get_data(as_text=True)
    assert "Nunca va a aparecer con horas libres" in texto
    with app.app_context():
        # Se guarda igual: quizá va a ampliar el horario. Pero queda avisado.
        assert Servicio.query.filter_by(nombre="Maratón").first() is not None


def test_un_servicio_normal_no_dispara_el_aviso(app):
    from models import Horario

    with app.app_context():
        for d in range(7):
            db.session.add(Horario(dia=d, abre="10:00", cierra="20:00",
                                   cerrado=False))
        db.session.commit()

    r = entrar(app).post("/servicios/nuevo",
                         data={"nombre": "Barba", "duracion_min": "30",
                               "precio": "200", "categoria": "x"},
                         follow_redirects=True)
    assert "Nunca va a aparecer" not in r.get_data(as_text=True)


# --- Una sola forma de leer el horario ---------------------------------------

@pytest.mark.parametrize("texto,esperado", [
    ("10:00", 600), ("00:00", 0), ("23:59", 1439), ("9:30", 570),
    ("", None), (None, None), ("1430", None), ("25:00", None),
    ("10:60", None), ("abc", None), ("10:", None),
])
def test_el_horario_se_lee_de_una_sola_forma_y_es_estricta(texto, esperado):
    """Antes se leía de dos maneras distintas en dos archivos, y la de las
    rebanadas de texto se tragaba «1430» sin quejarse."""
    from models import Horario
    assert Horario.a_minutos(texto) == esperado


def test_el_descanso_parte_el_dia_en_dos(app):
    from models import Horario
    h = Horario(dia=0, abre="10:00", cierra="20:00",
                descanso_inicio="14:00", descanso_fin="16:00")
    assert h.tramos_en_minutos == [(600, 840), (960, 1200)]
    assert h.tramo_mas_largo_min == 240      # el pedazo de la tarde


def test_un_descanso_fuera_del_horario_se_ignora(app):
    """En vez de devolver tramos invertidos y dejar el día sin huecos."""
    from models import Horario
    h = Horario(dia=0, abre="10:00", cierra="14:00",
                descanso_inicio="18:00", descanso_fin="19:00")
    assert h.tramos_en_minutos == [(600, 840)]


def test_un_dia_cerrado_no_tiene_tramos(app):
    from models import Horario
    assert Horario(dia=6, abre="10:00", cierra="20:00",
                   cerrado=True).tramos_en_minutos == []


def test_un_horario_al_reves_no_genera_tramos(app):
    """Cierra antes de abrir: dato imposible, no se inventa nada."""
    from models import Horario
    assert Horario(dia=0, abre="20:00", cierra="10:00").tramos_en_minutos == []


def test_el_mensaje_de_merma_habla_en_espanol_no_en_constantes(app):
    """Al usuario se le habla en su idioma, no con el nombre de la variable."""
    from almacen import ErrorInventario, registrar_movimiento
    from models import MERMA, Producto, Usuario

    with app.app_context():
        p = Producto.query.one()
        u = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorInventario) as e:
            registrar_movimiento(p, u, MERMA, 1)
        assert "«Merma»" in str(e.value)
        assert "'merma'" not in str(e.value)
