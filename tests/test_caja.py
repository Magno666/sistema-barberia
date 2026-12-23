"""El dinero de los servicios, que es de donde vive la barbería.

EL HUECO QUE ESTO CIERRA. El corte de caja sólo contaba venta de PRODUCTO.
Ramiro hacía veinte cortes de $250 al día —$5,000— y la app le enseñaba lo que
había vendido de cera. Se veía bien y no le servía para operar: la diferencia
exacta entre un demo y un producto terminado.
"""
import os
import sys
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import almacen
import caja
from app import crear_app
from caja import ErrorCaja
from config import Config
from models import (CITA_ATENDIDA, CITA_CANCELADA, CITA_CONFIRMADA,
                    CITA_NO_LLEGO, ROL_BARBERO, ROL_DUENO, VENTA, Cita,
                    CitaServicio, Cliente, Horario, Producto, Servicio, Usuario,
                    ahora_local, db)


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
                                   ("Chava", "chava", ROL_BARBERO),
                                   ("Memo", "memo", ROL_BARBERO)]:
            u = Usuario(nombre=nombre, usuario=login, rol=rol)
            u.set_password("secreto123")
            db.session.add(u)
        db.session.add(Servicio(nombre="Corte de cabello", duracion_min=60,
                                precio_centavos=25000, orden=1))
        db.session.add(Servicio(nombre="Barba exprés", duracion_min=30,
                                precio_centavos=20000, orden=2))
        db.session.add(Producto(nombre="Pomada", stock_actual=10, stock_minimo=2,
                                precio_compra_centavos=9500,
                                precio_venta_centavos=18000))
        for d in range(7):
            db.session.add(Horario(dia=d, abre="10:00", cierra="20:00"))
        db.session.commit()
        yield app
        db.session.remove()


def ids(app):
    with app.app_context():
        return {"corte": Servicio.query.filter_by(nombre="Corte de cabello").first().id,
                "barba": Servicio.query.filter_by(nombre="Barba exprés").first().id,
                "ramiro": Usuario.query.filter_by(usuario="ramiro").first().id,
                "chava": Usuario.query.filter_by(usuario="chava").first().id}


def cita_de(app, cuando=None, barbero="chava"):
    """Por defecto una cita QUE YA EMPEZÓ: es el único caso en que se cobra.
    Cobrar una que no ha empezado se rechaza a propósito —sellarla con la
    fecha de hoy la metía al corte de hoy y la sacaba de la agenda— así que
    los fixtures no pueden seguir modelando eso."""
    with app.app_context():
        s = Servicio.query.filter_by(nombre="Corte de cabello").first()
        b = Usuario.query.filter_by(usuario=barbero).first()
        cli = Cliente(nombre="Hector", telefono="3311112222")
        db.session.add(cli)
        db.session.flush()
        ini = cuando or (ahora_local() - timedelta(hours=1))
        c = Cita(cliente_id=cli.id, barbero_id=b.id, inicio=ini,
                 fin=ini + timedelta(minutes=60), total_centavos=s.precio_centavos)
        db.session.add(c)
        db.session.flush()
        db.session.add(CitaServicio(cita_id=c.id, servicio_id=s.id,
                                    precio_centavos=s.precio_centavos,
                                    duracion_min=60))
        db.session.commit()
        return c.id


def entrar(app, quien="ramiro"):
    c = app.test_client()
    c.post("/entrar", data={"usuario": quien, "password": "secreto123"})
    return c


# --- Lo que faltaba: el dinero de los servicios ------------------------------

def test_una_barberia_sin_cobrar_servicios_veia_cero(app):
    """El bug: veinte cortes al día y el corte de caja en ceros."""
    cita_de(app)
    with app.app_context():
        assert caja.corte()["total_centavos"] == 0      # apartada, no cobrada


def test_cobrar_una_cita_la_mete_al_corte_de_caja(app):
    cid = cita_de(app)
    with app.app_context():
        cita = db.session.get(Cita, cid)
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobrar(cita, ramiro)
        db.session.commit()

        r = caja.corte()
        assert r["servicios_centavos"] == 25000
        assert r["total_centavos"] == 25000
        assert r["citas_cobradas"] == 1


def test_el_corte_suma_servicios_Y_producto(app):
    """Los dos, no uno. Es el corte del negocio, no del almacén."""
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobrar(db.session.get(Cita, cid), ramiro)
        almacen.registrar_movimiento(Producto.query.one(), ramiro, VENTA, 1)
        db.session.commit()

        r = caja.corte()
        assert r["servicios_centavos"] == 25000
        assert r["producto_centavos"] == 18000
        assert r["total_centavos"] == 43000


# --- Se guarda lo que SE COBRÓ, no lo que costaba ----------------------------

def test_un_descuento_queda_registrado(app):
    """Si Ramiro le hace precio a un conocido, el corte tiene que cuadrar con
    la caja, no con la lista. Y el descuento es un dato: es otra vía por la que
    se va el dinero sin que nadie lo note."""
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobrar(db.session.get(Cita, cid), ramiro, cobrado_centavos=20000)
        db.session.commit()

        r = caja.corte()
        assert r["servicios_centavos"] == 20000        # lo que entró
        assert r["descuentos_centavos"] == 5000        # lo que se dejó de cobrar
        assert db.session.get(Cita, cid).descuento_centavos == 5000


def test_un_dedazo_al_cobrar_se_rechaza(app):
    """Un cero de sobra infla el corte, y eso es peor que quedarse corto."""
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorCaja, match="Revisa el monto"):
            caja.cobrar(db.session.get(Cita, cid), ramiro, cobrado_centavos=2500000)


def test_no_se_cobra_negativo(app):
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorCaja, match="negativo"):
            caja.cobrar(db.session.get(Cita, cid), ramiro, cobrado_centavos=-100)


# --- Trazabilidad del dinero, igual que la del producto ----------------------

def test_el_cobro_deja_quien_y_cuando(app):
    """Mismo principio que un movimiento de inventario, aplicado al dinero."""
    cid = cita_de(app)
    with app.app_context():
        chava = Usuario.query.filter_by(usuario="chava").first()
        caja.cobrar(db.session.get(Cita, cid), chava, metodo_pago="tarjeta")
        db.session.commit()

        c = db.session.get(Cita, cid)
        assert c.cobrado_por.nombre == "Chava"
        assert c.cobrado_en is not None
        assert c.metodo_pago == "tarjeta"
        assert c.estado == CITA_ATENDIDA


def test_no_se_cobra_dos_veces(app):
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobrar(db.session.get(Cita, cid), ramiro)
        db.session.commit()
        with pytest.raises(ErrorCaja, match="ya estaba cobrada"):
            caja.cobrar(db.session.get(Cita, cid), ramiro)


def test_no_se_cobra_una_cita_cancelada(app):
    cid = cita_de(app)
    with app.app_context():
        c = db.session.get(Cita, cid)
        c.estado = CITA_CANCELADA
        db.session.commit()
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorCaja, match="cancelada"):
            caja.cobrar(db.session.get(Cita, cid), ramiro)


def test_un_metodo_de_pago_inventado_se_rechaza(app):
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorCaja, match="método de pago"):
            caja.cobrar(db.session.get(Cita, cid), ramiro, metodo_pago="criptomonedas")


# --- Cobro de mostrador: el caso más común ----------------------------------

def test_se_puede_cobrar_sin_cita_previa(app):
    """Una barbería vive de gente que entra sin avisar. Obligar a inventar una
    reserva antes de cobrar haría que nadie registre nada."""
    i = ids(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        cita = caja.cobro_directo(ramiro, [i["corte"], i["barba"]],
                                  barbero_id=i["chava"], nombre_cliente="Toño")
        db.session.commit()
        assert cita.cobrado_centavos == 45000
        assert cita.sin_cita is True
        assert caja.corte()["servicios_centavos"] == 45000


def test_el_cobro_de_mostrador_reusa_al_cliente_por_telefono(app):
    i = ids(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobro_directo(ramiro, [i["corte"]], nombre_cliente="Toño",
                           telefono="3300000000")
        db.session.commit()
        caja.cobro_directo(ramiro, [i["corte"]], nombre_cliente="Toño Vera",
                           telefono="3300000000")
        db.session.commit()
        assert Cliente.query.count() == 1
        assert Cliente.query.one().nombre == "Toño Vera"
        assert Cita.query.count() == 2          # su historial de visitas


def test_sin_servicios_no_hay_cobro(app):
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorCaja, match="al menos un servicio"):
            caja.cobro_directo(ramiro, [])


# --- No llegó: libera el hueco y deja el dato --------------------------------

def test_marcar_no_llego_libera_el_hueco(app):
    import disponibilidad
    manana = ahora_local().date() + timedelta(days=1)
    ini = ahora_local().replace(hour=12, minute=0, second=0, microsecond=0) \
        + timedelta(days=1)
    cid = cita_de(app, cuando=ini)

    with app.app_context():
        libres = disponibilidad.horas_libres(manana, 60, ids(app)["chava"])
        assert "12:00" not in libres            # apartado

        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.marcar_no_llego(db.session.get(Cita, cid), ramiro)
        db.session.commit()

        libres = disponibilidad.horas_libres(manana, 60, ids(app)["chava"])
        assert "12:00" in libres                # liberado


def test_un_no_llego_no_entra_al_corte_pero_queda_el_dato(app):
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.marcar_no_llego(db.session.get(Cita, cid), ramiro)
        db.session.commit()
        assert caja.corte()["total_centavos"] == 0
        assert db.session.get(Cita, cid).estado == CITA_NO_LLEGO   # no se borró


def test_no_se_marca_no_llego_una_ya_cobrada(app):
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobrar(db.session.get(Cita, cid), ramiro)
        db.session.commit()
        with pytest.raises(ErrorCaja, match="ya se cobró"):
            caja.marcar_no_llego(db.session.get(Cita, cid), ramiro)


# --- Lo que se quedó sin cerrar ----------------------------------------------

def test_las_citas_que_ya_pasaron_sin_cobrar_se_listan(app):
    """Cada una es dinero que entró a la barbería y no está en ningún lado."""
    ayer = ahora_local() - timedelta(days=1)
    cita_de(app, cuando=ayer)
    cita_de(app, cuando=ahora_local() + timedelta(days=1))   # futura, no cuenta

    with app.app_context():
        pendientes = caja.pendientes_de_cobrar()
        assert len(pendientes) == 1
        assert pendientes[0].inicio.date() == ayer.date()


def test_una_cobrada_ya_no_esta_pendiente(app):
    cid = cita_de(app, cuando=ahora_local() - timedelta(days=1))
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobrar(db.session.get(Cita, cid), ramiro)
        db.session.commit()
        assert caja.pendientes_de_cobrar() == []


# --- Por las pantallas -------------------------------------------------------

def test_el_barbero_cobra_lo_suyo_pero_no_lo_ajeno(app):
    cid = cita_de(app, barbero="chava")
    memo = entrar(app, "memo")
    memo.post(f"/panel/agenda/{cid}/cobrar", data={"cobrado": "250"})
    with app.app_context():
        assert db.session.get(Cita, cid).estado == CITA_CONFIRMADA   # no la tocó

    chava = entrar(app, "chava")
    chava.post(f"/panel/agenda/{cid}/cobrar",
               data={"cobrado": "250", "metodo_pago": "efectivo"})
    with app.app_context():
        c = db.session.get(Cita, cid)
        assert c.estado == CITA_ATENDIDA and c.cobrado_por.nombre == "Chava"


def test_el_corte_del_dia_sale_en_la_agenda(app):
    cid = cita_de(app)
    ramiro = entrar(app)
    ramiro.post(f"/panel/agenda/{cid}/cobrar",
                data={"cobrado": "250", "metodo_pago": "efectivo"})
    h = ramiro.get("/panel/agenda/").get_data(as_text=True)
    assert "Cobrado hoy" in h and "250 MXN" in h


def test_los_reportes_separan_servicios_de_producto(app):
    cid = cita_de(app)
    ramiro = entrar(app)
    ramiro.post(f"/panel/agenda/{cid}/cobrar", data={"cobrado": "250"})
    with app.app_context():
        f = Usuario.query.filter_by(usuario="ramiro").first()
        almacen.registrar_movimiento(Producto.query.one(), f, VENTA, 1)
        db.session.commit()

    h = ramiro.get("/reportes/?rango=todo").get_data(as_text=True)
    assert "430 MXN" in h          # total
    assert "250 MXN" in h          # servicios
    assert "180 MXN" in h          # producto
    assert "Cuánto produjo cada quien" in h


def test_el_barbero_no_ve_el_corte_de_caja(app):
    assert entrar(app, "memo").get("/reportes/").status_code == 302
    h = entrar(app, "memo").get("/panel/agenda/").get_data(as_text=True)
    assert "Cobrado hoy" not in h


# --- Lo que encontró la revisión de código -----------------------------------

def test_no_se_cancela_una_cita_YA_COBRADA(app):
    """EL PEOR DE LOS HALLAZGOS. Cancelar una cita cobrada la sacaba del corte
    de caja dejando intactos `cobrado_centavos` y `cobrado_por`: dinero que
    entró, quedó firmado, y desaparecía del reporte sin rastro. Es exactamente
    la fuga que esta app existe para atrapar, abierta desde adentro."""
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobrar(db.session.get(Cita, cid), ramiro)
        db.session.commit()
        assert caja.corte()["total_centavos"] == 25000

        with pytest.raises(ErrorCaja, match="ya se cobró"):
            caja.cancelar(db.session.get(Cita, cid), ramiro)
        assert caja.corte()["total_centavos"] == 25000      # el dinero sigue ahí


def test_la_ruta_de_cancelar_tampoco_deja(app):
    """La guarda tiene que estar en la RUTA, no sólo en el módulo."""
    cid = cita_de(app)
    ramiro = entrar(app)
    ramiro.post(f"/panel/agenda/{cid}/cobrar", data={"cobrado": "250"})
    r = ramiro.post(f"/panel/agenda/{cid}/cancelar", follow_redirects=True)
    assert "ya se cobró" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Cita, cid).estado == CITA_ATENDIDA
        assert caja.corte()["total_centavos"] == 25000


def test_no_llego_no_pisa_una_cancelada(app):
    """Son dos cosas distintas: una la canceló el negocio, la otra la plantó
    el cliente. Pisar una con otra borra el porqué."""
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cancelar(db.session.get(Cita, cid), ramiro)
        db.session.commit()
        with pytest.raises(ErrorCaja, match="ya estaba cancelada"):
            caja.marcar_no_llego(db.session.get(Cita, cid), ramiro)
        assert db.session.get(Cita, cid).estado == CITA_CANCELADA


def test_el_dia_del_negocio_no_se_reinicia_a_media_tarde(app):
    """Los cobros se sellan en UTC pero el día es el del reloj de la pared.
    Calcular la frontera con `ahora()` corría el día de 18:00 a 18:00: a las
    seis de la tarde —dos horas antes de cerrar, justo cuando Ramiro hace el
    corte— la cifra se reiniciaba a cero."""
    from models import ahora, ahora_local, medianoche_utc

    with app.app_context():
        frontera = medianoche_utc()
        transcurrido = (ahora() - frontera).total_seconds() / 3600
        local = ahora_local()
        esperado = local.hour + local.minute / 60
        assert abs(transcurrido - esperado) < 0.05, (
            f"el día del negocio lleva {transcurrido:.1f} h pero en "
            f"Guadalajara son las {local.strftime('%H:%M')}")


def test_un_cobro_de_esta_manana_cuenta_como_de_hoy(app):
    """El caso concreto: cobrar a las 10 y hacer el corte a las 19."""
    from models import medianoche_utc
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobrar(db.session.get(Cita, cid), ramiro)
        db.session.commit()
        assert caja.corte(desde=medianoche_utc())["total_centavos"] == 25000


def test_no_se_cobra_un_servicio_oculto(app):
    """Ocultarlo lo saca de la reserva; también tiene que sacarlo del cobro."""
    with app.app_context():
        oculto = Servicio(nombre="Descontinuado", duracion_min=30,
                          precio_centavos=10000, activo=False)
        db.session.add(oculto)
        db.session.commit()
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorCaja, match="ya no está disponible"):
            caja.cobro_directo(ramiro, [oculto.id])


def test_un_servicio_inexistente_no_se_traga_en_silencio(app):
    """Cobrar sólo los que sobrevivieron cobraría de menos sin avisar."""
    i = ids(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorCaja, match="ya no está disponible"):
            caja.cobro_directo(ramiro, [i["corte"], 99999])
        assert Cita.query.count() == 0


def test_que_se_vende_mas_cuadra_con_el_total_aunque_haya_descuento(app):
    """Sumaba precio de LISTA mientras el resto suma lo cobrado: la columna
    inflaba las cifras y nunca cuadraba con el total."""
    i = ids(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.cobro_directo(ramiro, [i["corte"], i["barba"]],
                           cobrado_centavos=40000)      # lista 450, cobra 400
        db.session.commit()
        r = caja.corte()
        assert sum(v for _, v in r["por_servicio"]) == r["servicios_centavos"]
        assert r["servicios_centavos"] == 40000


def test_un_no_llego_no_sale_como_cita_del_dia_en_el_panel(app):
    """El panel filtraba por != 'cancelada' mientras el resto usa ESTADOS_VIVOS,
    así que un plantón seguía apareciendo como cita próxima."""
    import re

    ini = ahora_local().replace(hour=12, minute=0, second=0, microsecond=0)
    cid = cita_de(app, cuando=ini)
    ramiro = entrar(app)

    def citas_en_pantalla():
        """Sólo las tarjetas de cita. El flash tras el POST también dice el
        nombre del cliente, y contarlo daría un falso positivo."""
        h = ramiro.get("/panel/").get_data(as_text=True)
        cuerpo = h.split('class="aviso')[-1].split("</div>", 1)[-1] \
            if 'class="aviso' in h else h
        return re.findall(r'<strong>\d\d:\d\d</strong> · ([^<\n]+)', cuerpo)

    assert "Hector" in citas_en_pantalla()
    ramiro.post(f"/panel/agenda/{cid}/no-llego", follow_redirects=True)
    assert "Hector" not in citas_en_pantalla()


def test_cancelar_no_pisa_un_no_llego(app):
    """El espejo del guardián anterior. Marcar "No llegó" y luego darle a
    Cancelar reescribía el plantón como cancelación del negocio, perdiendo de
    quién fue la falta — el dato por el que existe ese estado."""
    cid = cita_de(app)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        caja.marcar_no_llego(db.session.get(Cita, cid), ramiro)
        db.session.commit()
        with pytest.raises(ErrorCaja, match="no llegó"):
            caja.cancelar(db.session.get(Cita, cid), ramiro)
        assert db.session.get(Cita, cid).estado == CITA_NO_LLEGO


def test_el_boton_cancelar_no_sale_en_citas_ya_cerradas(app):
    """Un botón que siempre falla al apretarlo es un botón roto — la misma
    familia que los formularios sin token."""
    cid = cita_de(app)
    ramiro = entrar(app)
    ramiro.post(f"/panel/agenda/{cid}/cobrar", data={"cobrado": "250"})
    h = ramiro.get(f"/panel/agenda/?dia={ahora_local().date().isoformat()}") \
        .get_data(as_text=True)
    assert f"/panel/agenda/{cid}/cancelar" not in h


def test_reportes_hoy_arranca_a_la_medianoche_de_guadalajara(app):
    """El arreglo llegó al panel y a la agenda pero NO a Reportes — que es la
    pantalla donde Ramiro de verdad hace el corte. Ahí el día corría de 18:00
    a 18:00 local: a las seis de la tarde se tiraba todo lo del día."""
    from datetime import timezone

    import reportes
    from models import TZ, medianoche_utc

    with app.app_context():
        frontera = reportes._desde("hoy")
        assert frontera == medianoche_utc()
        local = frontera.replace(tzinfo=timezone.utc).astimezone(TZ)
        assert (local.hour, local.minute) == (0, 0), (
            f"el día de Reportes arranca a las {local.strftime('%H:%M')} local")


def test_un_cobro_de_la_manana_sigue_contando_a_las_seis_de_la_tarde(app):
    """El caso concreto que se rompía: cobrar temprano y hacer el corte al
    cerrar. Con la frontera en UTC, la cifra ya se había reiniciado."""
    import reportes
    cid = cita_de(app)
    ramiro = entrar(app)
    ramiro.post(f"/panel/agenda/{cid}/cobrar", data={"cobrado": "250"})
    with app.app_context():
        assert caja.corte(desde=reportes._desde("hoy"))["total_centavos"] == 25000
    assert "250 MXN" in ramiro.get("/reportes/?rango=hoy").get_data(as_text=True)
