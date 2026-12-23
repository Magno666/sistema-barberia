"""Que nada de lo que el dueño carga se quede sin verse.

Esta es la familia del `href="#"`: no rompe nada, no falla ninguna prueba, la
página responde 200 — y para el usuario está roto igual. Ramiro sube la foto
de su local, guarda, y no aparece en ningún lado. Guardar algo que nunca se
muestra es una promesa rota.
"""
import io
import os
import sys

import pytest
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import imagenes
from app import crear_app
from config import Config
from models import ROL_DUENO, Ajustes, Foto, Usuario, db


class ConfigTest(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(imagenes, "SUBIDAS", str(tmp_path))
    app = crear_app(ConfigTest)
    with app.app_context():
        db.drop_all()
        db.create_all()
        u = Usuario(nombre="Ramiro", usuario="ramiro", rol=ROL_DUENO)
        u.set_password("secreto123")
        db.session.add(u)
        db.session.commit()
        yield app
        db.session.remove()


def entrar(app):
    c = app.test_client()
    c.post("/entrar", data={"usuario": "ramiro", "password": "secreto123"})
    return c


def imagen():
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (30, 30, 30)).save(buf, format="JPEG")
    buf.seek(0)
    return (buf, "foto.jpg")


DATOS = {"nombre": "Barbería Demo", "eslogan": "Corte con estilo",
         "zona": "Centro, Guadalajara", "direccion": "Ejemplo 123",
         "telefono": "3312345678", "whatsapp": "523312345678",
         "rating": "5,0", "resenas": "12", "paso_agenda_min": "15"}


def cargar_todo(c):
    datos = dict(DATOS)
    datos["logo"] = imagen()
    datos["portada"] = imagen()
    c.post("/panel/negocio/", data=datos, content_type="multipart/form-data")


# --- Lo que se escribe, se ve ------------------------------------------------

@pytest.mark.parametrize("campo,valor", [
    ("nombre", "Barbería Demo"),
    ("eslogan", "Corte con estilo"),
    ("zona", "Centro, Guadalajara"),
    ("direccion", "Ejemplo 123"),
    ("telefono", "3312345678"),
    ("rating", "5,0"),
])
def test_lo_que_el_dueno_escribe_aparece_en_el_sitio_publico(app, campo, valor):
    """Si se puede escribir en el panel, el cliente tiene que poder verlo."""
    cargar_todo(entrar(app))
    publico = app.test_client().get("/").get_data(as_text=True)
    assert valor in publico, f"«{campo}» se guarda pero no se ve en la portada"


def test_el_whatsapp_se_convierte_en_un_boton_que_funciona(app):
    cargar_todo(entrar(app))
    publico = app.test_client().get("/").get_data(as_text=True)
    assert "wa.me/523312345678" in publico


def test_el_telefono_se_puede_tocar_para_llamar(app):
    """En un celular, un teléfono que no marca es un teléfono a medias."""
    cargar_todo(entrar(app))
    publico = app.test_client().get("/").get_data(as_text=True)
    assert 'href="tel:3312345678"' in publico


# --- Lo que se sube, se ve ---------------------------------------------------

def test_el_logo_aparece_en_la_portada(app):
    cargar_todo(entrar(app))
    with app.app_context():
        logo = Ajustes.obtener().logo
    assert logo in app.test_client().get("/").get_data(as_text=True)


def test_la_foto_de_portada_aparece_en_la_portada(app):
    """Se subía, se guardaba… y no salía en ningún lado."""
    cargar_todo(entrar(app))
    with app.app_context():
        portada = Ajustes.obtener().portada
    assert portada, "no se guardó la portada"
    assert portada in app.test_client().get("/").get_data(as_text=True)


def test_las_fotos_de_la_galeria_las_ve_el_cliente(app):
    """El agujero grande: Ramiro subía sus trabajos y no los veía nadie."""
    c = entrar(app)
    c.post("/panel/negocio/galeria", data={"foto": imagen(), "titulo": "Degrafilado"},
           content_type="multipart/form-data")
    with app.app_context():
        archivo = Foto.query.one().archivo

    publico = app.test_client()
    galeria = publico.get("/galeria").get_data(as_text=True)
    assert archivo in galeria and "Degrafilado" in galeria


def test_la_portada_enlaza_a_la_galeria_solo_si_hay_fotos(app):
    """Un enlace a una galería vacía es otro botón que decepciona."""
    cargar_todo(entrar(app))
    publico = app.test_client()
    assert "/galeria" not in publico.get("/").get_data(as_text=True)

    c = entrar(app)
    c.post("/panel/negocio/galeria", data={"foto": imagen()},
           content_type="multipart/form-data")
    assert "/galeria" in app.test_client().get("/").get_data(as_text=True)


def test_quitar_una_foto_la_saca_tambien_del_sitio_publico(app):
    c = entrar(app)
    c.post("/panel/negocio/galeria", data={"foto": imagen()},
           content_type="multipart/form-data")
    with app.app_context():
        f = Foto.query.one()
        fid, archivo = f.id, f.archivo
    assert archivo in app.test_client().get("/galeria").get_data(as_text=True)

    c.post(f"/panel/negocio/galeria/{fid}/borrar")
    assert archivo not in app.test_client().get("/galeria").get_data(as_text=True)


# --- La red de seguridad: que esto no vuelva a pasar --------------------------

def test_ningun_campo_de_ajustes_se_queda_sin_mostrarse(app):
    """Barre el modelo entero contra las plantillas.

    Si mañana alguien agrega un campo a `Ajustes` y lo pone en el formulario
    del panel sin enseñarlo en ningún lado, esta prueba lo caza.
    """
    import pathlib

    tecnicos = {"id", "actualizado_en", "paso_agenda_min"}   # no son de mostrar
    plantillas = "\n".join(p.read_text()
                           for p in pathlib.Path("templates").glob("*.html")
                           if p.name != "negocio.html")      # negocio.html es el form

    sin_mostrar = []
    for col in Ajustes.__table__.columns:
        if col.name in tecnicos:
            continue
        if f"ajustes.{col.name}" not in plantillas:
            sin_mostrar.append(col.name)

    assert not sin_mostrar, (
        f"estos campos se guardan pero no se muestran: {sin_mostrar}")
