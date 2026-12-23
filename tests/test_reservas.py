"""Agenda en línea: que reserve de verdad y que no deje reservar de más."""
import os
import re
import sys
from datetime import datetime, time, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import disponibilidad
from app import crear_app
from config import Config
from models import (ROL_BARBERO, Bloqueo, Cita, CitaServicio, Cliente, Horario,
                    Servicio, Usuario, ahora_local, db)


class ConfigTest(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


@pytest.fixture
def app():
    app = crear_app(ConfigTest)
    with app.app_context():
        db.drop_all()
        db.create_all()
        for nombre, login in [("Chava", "chava"), ("Memo", "memo")]:
            u = Usuario(nombre=nombre, usuario=login, rol=ROL_BARBERO)
            u.set_password("secreto123")
            db.session.add(u)
        db.session.add(Servicio(nombre="Corte de cabello", duracion_min=60,
                                precio_centavos=25000, solo_hombres=True, orden=1))
        db.session.add(Servicio(nombre="Barba exprés", duracion_min=30,
                                precio_centavos=20000, solo_hombres=True, orden=2))
        for d in range(7):
            db.session.add(Horario(dia=d, abre="10:00", cierra="20:00",
                                   cerrado=(d == 6)))
        db.session.commit()
        yield app
        db.session.remove()


def manana():
    """Siempre un día futuro y abierto: evita que la prueba dependa de la hora."""
    d = ahora_local().date() + timedelta(days=1)
    return d + timedelta(days=1) if d.weekday() == 6 else d


def ids(app):
    with app.app_context():
        return {"corte": Servicio.query.filter_by(nombre="Corte de cabello").first().id,
                "barba": Servicio.query.filter_by(nombre="Barba exprés").first().id,
                "chava": Usuario.query.filter_by(usuario="chava").first().id,
                "memo": Usuario.query.filter_by(usuario="memo").first().id}


def horas_de(cliente, dia):
    h = cliente.get(f"/reservar/hora?dia={dia.isoformat()}").get_data(as_text=True)
    return re.findall(r'name="hora" value="(\d\d:\d\d)"', h)


def reservar(cliente, app, dia, hora, servicio="corte", barbero="cualquiera",
             nombre="Hector", telefono="3311112222", **extra):
    i = ids(app)
    cliente.post(f"/reservar/servicio/{i[servicio]}")
    cliente.post(f"/reservar/profesional/{barbero if barbero == 'cualquiera' else i[barbero]}")
    cliente.post("/reservar/hora", data={"dia": dia.isoformat(), "hora": hora})
    datos = {"modo": "rapido", "nombre": nombre, "telefono": telefono}
    datos.update(extra)
    return cliente.post("/reservar/confirmar", data=datos, follow_redirects=True)


# --- El flujo completo --------------------------------------------------------

def test_reserva_de_punta_a_punta(app):
    c = app.test_client()
    r = reservar(c, app, manana(), "12:00")
    assert "Listo, Hector" in r.get_data(as_text=True)
    with app.app_context():
        cita = Cita.query.one()
        assert cita.total_centavos == 25000
        assert cita.fin - cita.inicio == timedelta(hours=1)
        assert cita.cliente.telefono == "3311112222"
        assert cita.cliente.tiene_cuenta is False       # reservó sin cuenta
        assert CitaServicio.query.count() == 1


def test_dos_servicios_suman_precio_y_duracion(app):
    c = app.test_client()
    i = ids(app)
    c.post(f"/reservar/servicio/{i['corte']}")
    c.post(f"/reservar/servicio/{i['barba']}")
    c.post("/reservar/profesional/cualquiera")
    c.post("/reservar/hora", data={"dia": manana().isoformat(), "hora": "12:00"})
    c.post("/reservar/confirmar", data={"modo": "rapido", "nombre": "Ana",
                                        "telefono": "3300000000"})
    with app.app_context():
        cita = Cita.query.one()
        assert cita.total_centavos == 45000
        assert cita.fin - cita.inicio == timedelta(minutes=90)


def test_quitar_un_servicio_lo_saca_del_total(app):
    c = app.test_client()
    i = ids(app)
    c.post(f"/reservar/servicio/{i['corte']}")
    c.post(f"/reservar/servicio/{i['corte']}")      # segundo toque = lo quita
    h = c.get("/reservar").get_data(as_text=True)
    assert "No hay servicios seleccionados" in h


# --- Que no se pueda reservar de más -----------------------------------------

def test_una_cita_tapa_su_hueco_para_ese_barbero(app):
    c1, c2 = app.test_client(), app.test_client()
    d = manana()
    reservar(c1, app, d, "12:00", barbero="chava")
    assert "12:00" not in horas_de(_con_chava(c2, app), d)


def _con_chava(cliente, app):
    i = ids(app)
    cliente.post(f"/reservar/servicio/{i['corte']}")
    cliente.post(f"/reservar/profesional/{i['chava']}")
    return cliente


def test_el_hueco_sigue_libre_con_el_otro_barbero(app):
    """Ocupar a Chava no ocupa a Memo: la agenda es por profesional."""
    c1, c2 = app.test_client(), app.test_client()
    d = manana()
    reservar(c1, app, d, "12:00", barbero="chava")
    i = ids(app)
    c2.post(f"/reservar/servicio/{i['corte']}")
    c2.post(f"/reservar/profesional/{i['memo']}")
    assert "12:00" in horas_de(c2, d)


def test_cualquier_profesional_solo_se_agota_cuando_no_queda_nadie(app):
    d = manana()
    reservar(app.test_client(), app, d, "12:00", barbero="chava")
    c = app.test_client()
    i = ids(app)
    c.post(f"/reservar/servicio/{i['corte']}")
    c.post("/reservar/profesional/cualquiera")
    assert "12:00" in horas_de(c, d)          # queda Memo

    reservar(app.test_client(), app, d, "12:00", barbero="memo",
             telefono="3399999999")
    c2 = app.test_client()
    c2.post(f"/reservar/servicio/{i['corte']}")
    c2.post("/reservar/profesional/cualquiera")
    assert "12:00" not in horas_de(c2, d)     # ya no queda nadie


def test_la_carrera_por_el_mismo_hueco_la_gana_uno_solo(app):
    """Dos clientes con la MISMA foto de huecos. El segundo debe rebotar."""
    d = manana()
    c1, c2 = app.test_client(), app.test_client()
    i = ids(app)
    for c in (c1, c2):
        c.post(f"/reservar/servicio/{i['corte']}")
        c.post(f"/reservar/profesional/{i['chava']}")
        c.post("/reservar/hora", data={"dia": d.isoformat(), "hora": "12:00"})

    c1.post("/reservar/confirmar", data={"modo": "rapido", "nombre": "Uno",
                                         "telefono": "3311111111"})
    r = c2.post("/reservar/confirmar", data={"modo": "rapido", "nombre": "Dos",
                                             "telefono": "3322222222"},
                follow_redirects=True)
    assert "acaba de tomar esa hora" in r.get_data(as_text=True)
    with app.app_context():
        assert Cita.query.count() == 1


def test_no_se_reserva_fuera_del_horario(app):
    d = manana()
    c = app.test_client()
    r = reservar(c, app, d, "23:00")
    assert "cerrada" in r.get_data(as_text=True)
    with app.app_context():
        assert Cita.query.count() == 0


def test_no_se_reserva_en_el_pasado(app):
    ayer = ahora_local().date() - timedelta(days=1)
    r = reservar(app.test_client(), app, ayer, "12:00")
    assert "ya pasó" in r.get_data(as_text=True)
    with app.app_context():
        assert Cita.query.count() == 0


def test_el_domingo_cerrado_no_ofrece_huecos(app):
    d = ahora_local().date()
    domingo = d + timedelta(days=(6 - d.weekday()) % 7 or 7)
    c = app.test_client()
    i = ids(app)
    c.post(f"/reservar/servicio/{i['corte']}")
    c.post("/reservar/profesional/cualquiera")
    assert horas_de(c, domingo) == []


def test_un_bloqueo_tapa_el_hueco(app):
    d = manana()
    with app.app_context():
        # Bloqueo de toda la barberia: sin barbero_id.
        db.session.add(Bloqueo(inicio=datetime.combine(d, time(12, 0)),
                               fin=datetime.combine(d, time(14, 0)),
                               motivo="junta"))
        db.session.commit()
    c = app.test_client()
    i = ids(app)
    c.post(f"/reservar/servicio/{i['corte']}")
    c.post("/reservar/profesional/cualquiera")
    libres = horas_de(c, d)
    assert "12:00" not in libres and "13:00" not in libres
    assert "14:00" in libres


def test_una_cita_que_termina_a_las_12_no_choca_con_una_que_empieza_a_las_12(app):
    """El caso límite: fin == inicio NO es solape."""
    d = manana()
    reservar(app.test_client(), app, d, "11:00", barbero="chava")   # 11:00-12:00
    c = app.test_client()
    r = reservar(c, app, d, "12:00", barbero="chava", telefono="3344444444")
    assert "Listo" in r.get_data(as_text=True)
    with app.app_context():
        assert Cita.query.count() == 2


# --- Las dos puertas del cliente ---------------------------------------------

def test_el_mismo_telefono_reusa_al_cliente_y_conserva_su_historial(app):
    d = manana()
    reservar(app.test_client(), app, d, "11:00", nombre="Hector", telefono="3311112222")
    reservar(app.test_client(), app, d, "13:00", nombre="Hector T.", telefono="3311112222")
    with app.app_context():
        assert Cliente.query.count() == 1
        assert Cliente.query.one().nombre == "Hector T."     # se actualiza el nombre
        assert Cita.query.count() == 2


def test_reservar_con_cuenta_guarda_contrasena(app):
    c = app.test_client()
    r = reservar(c, app, manana(), "12:00", modo="cuenta",
                 email="hector@example.com", password="secreto123")
    assert "Listo" in r.get_data(as_text=True)
    with app.app_context():
        cli = Cliente.query.one()
        assert cli.tiene_cuenta and cli.check_password("secreto123")


def test_una_cuenta_existente_exige_su_contrasena(app):
    d = manana()
    reservar(app.test_client(), app, d, "11:00", modo="cuenta",
             email="hector@example.com", password="secreto123")
    r = reservar(app.test_client(), app, d, "13:00", modo="cuenta",
                 email="hector@example.com", password="otraclave")
    assert "no coincide" in r.get_data(as_text=True)
    with app.app_context():
        assert Cita.query.count() == 1


def test_la_contrasena_corta_se_rechaza(app):
    r = reservar(app.test_client(), app, manana(), "12:00", modo="cuenta",
                 email="x@example.com", password="123")
    assert "6 caracteres" in r.get_data(as_text=True)


# --- Que no se filtren citas ajenas ------------------------------------------

def test_no_se_ve_la_cita_de_otro_cambiando_el_numero_en_la_url(app):
    c1 = app.test_client()
    reservar(c1, app, manana(), "12:00", nombre="Hector")
    with app.app_context():
        cid = Cita.query.one().id
    ajeno = app.test_client()
    r = ajeno.get(f"/reservar/listo/{cid}", follow_redirects=True)
    assert "Hector" not in r.get_data(as_text=True)


# --- Coherencia de relojes ----------------------------------------------------

def test_la_agenda_usa_hora_local_no_utc(app):
    """Si se comparara contra UTC, hoy se perderian seis horas de huecos."""
    with app.app_context():
        hoy = ahora_local().date()
        if hoy.weekday() == 6:
            pytest.skip("domingo cerrado")
        libres = disponibilidad.horas_libres(hoy, 60)
        ahora_txt = ahora_local().strftime("%H:%M")
        # Todo lo ofrecido hoy tiene que ser posterior a la hora LOCAL.
        assert all(h > ahora_txt for h in libres)
        if ahora_local().hour < 18:
            assert libres, "a media tarde tiene que quedar algún hueco"
