"""El admin que pidió Admin: subir y quitar servicios, fotos e inventario,
más horario, bloqueos y QR. Y que el barbero no pueda tocarlo.
"""
import io
import os
import sys
from datetime import datetime, timedelta

import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import imagenes
from app import crear_app
from config import Config
from models import (ROL_BARBERO, ROL_DUENO, Ajustes, Bloqueo, Cita, Cliente,
                    Foto, Horario, Servicio, Usuario, db)


class ConfigTest(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


@pytest.fixture
def app(tmp_path, monkeypatch):
    # Las fotos de la prueba no tocan static/uploads del proyecto.
    monkeypatch.setattr(imagenes, "SUBIDAS", str(tmp_path))
    app = crear_app(ConfigTest)
    with app.app_context():
        db.drop_all()
        db.create_all()
        for nombre, login, rol in [("Ramiro", "ramiro", ROL_DUENO),
                                   ("Memo", "memo", ROL_BARBERO)]:
            u = Usuario(nombre=nombre, usuario=login, rol=rol)
            u.set_password("secreto123")
            db.session.add(u)
        db.session.commit()
        yield app
        db.session.remove()


def entrar(app, quien):
    c = app.test_client()
    c.post("/entrar", data={"usuario": quien, "password": "secreto123"})
    return c


def imagen_falsa(formato="JPEG", nombre="foto.jpg", color=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", (2400, 1200), color).save(buf, format=formato)
    buf.seek(0)
    return (buf, nombre)


# --- Datos del negocio --------------------------------------------------------

def test_los_datos_del_negocio_viven_en_la_base(app):
    """Nada del nombre ni la direccion esta escrito en el codigo."""
    c = entrar(app, "ramiro")
    c.post("/panel/negocio/", data={
        "nombre": "Barbería Demo", "zona": "Centro, Guadalajara",
        "direccion": "Calle Ejemplo 123", "telefono": "3312345678",
        "whatsapp": "523312345678", "rating": "5,0", "resenas": "12",
        "paso_agenda_min": "15", "eslogan": ""})
    with app.app_context():
        a = Ajustes.obtener()
        assert a.nombre == "Barbería Demo" and a.resenas == 12

    # Y sale en el sitio publico sin tocar plantillas
    h = app.test_client().get("/").get_data(as_text=True)
    assert "Barbería Demo" in h and "Centro, Guadalajara" in h


def test_el_barbero_no_toca_los_datos_del_negocio(app):
    c = entrar(app, "memo")
    assert c.get("/panel/negocio/").status_code == 302
    c.post("/panel/negocio/", data={"nombre": "Hackeado", "paso_agenda_min": "15"})
    with app.app_context():
        assert Ajustes.obtener().nombre != "Hackeado"


# --- Fotos --------------------------------------------------------------------

def test_subir_una_foto_a_la_galeria(app, tmp_path):
    c = entrar(app, "ramiro")
    c.post("/panel/negocio/galeria",
           data={"foto": imagen_falsa(), "titulo": "Degrafilado"},
           content_type="multipart/form-data")
    with app.app_context():
        f = Foto.query.one()
        assert f.titulo == "Degrafilado" and f.subida_por.nombre == "Ramiro"
        guardada = tmp_path / f.archivo
        assert guardada.exists()
        # Se encogio: el original medía 2400 px de ancho.
        assert Image.open(guardada).width <= imagenes.LADO_MAX
        # Y el nombre NO es el que traia el archivo.
        assert "foto" not in f.archivo


def test_quitar_una_foto_la_borra_del_disco(app, tmp_path):
    c = entrar(app, "ramiro")
    c.post("/panel/negocio/galeria", data={"foto": imagen_falsa()},
           content_type="multipart/form-data")
    with app.app_context():
        f = Foto.query.one()
        fid, archivo = f.id, f.archivo
    assert (tmp_path / archivo).exists()

    c.post(f"/panel/negocio/galeria/{fid}/borrar")
    with app.app_context():
        assert Foto.query.count() == 0
    assert not (tmp_path / archivo).exists()


def test_un_archivo_que_no_es_imagen_se_rechaza(app):
    """La extension no prueba nada: un .jpg puede traer cualquier cosa."""
    c = entrar(app, "ramiro")
    r = c.post("/panel/negocio/galeria",
               data={"foto": (io.BytesIO(b"no soy una imagen"), "virus.jpg")},
               content_type="multipart/form-data", follow_redirects=True)
    assert "no es una imagen" in r.get_data(as_text=True)
    with app.app_context():
        assert Foto.query.count() == 0


def test_una_extension_no_permitida_se_rechaza(app):
    c = entrar(app, "ramiro")
    r = c.post("/panel/negocio/galeria",
               data={"foto": (io.BytesIO(b"MZ..."), "programa.exe")},
               content_type="multipart/form-data", follow_redirects=True)
    assert "Formato no permitido" in r.get_data(as_text=True)


def test_la_foto_de_un_servicio_se_ve_en_la_reserva(app):
    c = entrar(app, "ramiro")
    c.post("/servicios/nuevo",
           data={"nombre": "Corte", "duracion_min": "60", "precio": "250",
                 "categoria": "Corte", "solo_hombres": "si",
                 "foto": imagen_falsa()},
           content_type="multipart/form-data")
    with app.app_context():
        s = Servicio.query.one()
        assert s.foto
    h = app.test_client().get("/reservar").get_data(as_text=True)
    assert s.foto in h


# --- Horario ------------------------------------------------------------------

def test_el_horario_guardado_manda_en_la_reserva(app):
    import disponibilidad
    from models import ahora_local

    c = entrar(app, "ramiro")
    datos = {}
    for d in range(7):
        datos[f"abre_{d}"] = "10:00"
        datos[f"cierra_{d}"] = "20:00"
    # Se cierra el dia de manana entero.
    manana = ahora_local().date() + timedelta(days=1)
    datos[f"cerrado_{manana.weekday()}"] = "si"
    c.post("/panel/negocio/horario", data=datos)

    with app.app_context():
        assert Horario.query.filter_by(dia=manana.weekday()).first().cerrado is True
        assert disponibilidad.horas_libres(manana, 60) == []


def test_el_descanso_parte_el_dia_en_dos(app):
    import disponibilidad
    from models import ahora_local

    c = entrar(app, "ramiro")
    with app.app_context():
        u = Usuario(nombre="Barbero", usuario="b1", rol=ROL_BARBERO)
        u.set_password("x")
        db.session.add(u)
        db.session.commit()

    manana = ahora_local().date() + timedelta(days=1)
    datos = {}
    for d in range(7):
        datos[f"abre_{d}"] = "10:00"
        datos[f"cierra_{d}"] = "20:00"
    datos[f"descanso_inicio_{manana.weekday()}"] = "14:00"
    datos[f"descanso_fin_{manana.weekday()}"] = "16:00"
    c.post("/panel/negocio/horario", data=datos)

    with app.app_context():
        libres = disponibilidad.horas_libres(manana, 60)
        assert "13:00" in libres           # cabe antes del descanso
        assert "14:00" not in libres       # cae dentro
        assert "13:30" not in libres       # empieza antes pero lo pisaría
        assert "16:00" in libres           # justo al volver


# --- Bloqueos -----------------------------------------------------------------

def test_un_bloqueo_mal_puesto_se_rechaza(app):
    c = entrar(app, "ramiro")
    ahora = datetime.now().replace(microsecond=0)
    r = c.post("/panel/agenda/bloqueos",
               data={"inicio": ahora.isoformat(timespec="minutes"),
                     "fin": (ahora - timedelta(hours=2)).isoformat(timespec="minutes"),
                     "motivo": "al reves"}, follow_redirects=True)
    assert "después del inicio" in r.get_data(as_text=True)
    with app.app_context():
        assert Bloqueo.query.count() == 0


def test_el_barbero_no_crea_bloqueos(app):
    c = entrar(app, "memo")
    assert c.get("/panel/agenda/bloqueos").status_code == 302


# --- Agenda -------------------------------------------------------------------

def test_el_barbero_solo_ve_sus_citas(app):
    from models import ahora_local
    with app.app_context():
        memo = Usuario.query.filter_by(usuario="memo").first()
        otro = Usuario(nombre="Chava", usuario="chava", rol=ROL_BARBERO)
        otro.set_password("secreto123")
        cli_a = Cliente(nombre="Cliente De Memo", telefono="1")
        cli_b = Cliente(nombre="Cliente De Chava", telefono="2")
        db.session.add_all([otro, cli_a, cli_b])
        db.session.flush()
        hoy = ahora_local().replace(hour=12, minute=0, second=0, microsecond=0)
        db.session.add(Cita(cliente=cli_a, barbero_id=memo.id, inicio=hoy,
                            fin=hoy + timedelta(hours=1), total_centavos=25000))
        db.session.add(Cita(cliente=cli_b, barbero_id=otro.id,
                            inicio=hoy + timedelta(hours=2),
                            fin=hoy + timedelta(hours=3), total_centavos=25000))
        db.session.commit()

    h = entrar(app, "memo").get("/panel/agenda/").get_data(as_text=True)
    assert "Cliente De Memo" in h and "Cliente De Chava" not in h

    h2 = entrar(app, "ramiro").get("/panel/agenda/").get_data(as_text=True)
    assert "Cliente De Memo" in h2 and "Cliente De Chava" in h2


def test_cancelar_libera_el_hueco_pero_deja_constancia(app):
    from models import ahora_local
    with app.app_context():
        memo = Usuario.query.filter_by(usuario="memo").first()
        cli = Cliente(nombre="Ana", telefono="1")
        db.session.add(cli)
        db.session.flush()
        ini = ahora_local().replace(hour=12, minute=0, second=0, microsecond=0) \
            + timedelta(days=1)
        cita = Cita(cliente=cli, barbero_id=memo.id, inicio=ini,
                    fin=ini + timedelta(hours=1), total_centavos=25000)
        db.session.add(cita)
        db.session.commit()
        cid = cita.id

    entrar(app, "ramiro").post(f"/panel/agenda/{cid}/cancelar")
    with app.app_context():
        # No se borro: queda el dato de cuantas citas se caen.
        assert Cita.query.count() == 1
        assert Cita.query.one().estado == "cancelada"


# --- QR -----------------------------------------------------------------------

def test_el_qr_apunta_a_la_raiz_del_sitio_que_se_esta_sirviendo(app):
    c = entrar(app, "ramiro")
    h = c.get("/panel/negocio/qr").get_data(as_text=True)
    assert "http://localhost/" in h            # la url_root de la peticion
    r = c.get("/panel/negocio/qr.png")
    assert r.status_code == 200 and r.mimetype == "image/png"


def test_el_barbero_no_saca_el_qr(app):
    assert entrar(app, "memo").get("/panel/negocio/qr").status_code == 302
