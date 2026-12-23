"""Reserva pública: agenda en línea.

El flujo, los textos y los pasos son los de la agenda de referencia a propósito — Ramiro ya la
domina y sus clientes ya la conocen.

    Servicios › Profesional › Hora › Confirmar

DIFERENCIA DELIBERADA CON OTRAS AGENDAS: en el último paso la agenda de referencia obliga a verificar
la identidad con un código por correo. Aquí se ofrecen las dos puertas — cuenta
(como la agenda de referencia) o sólo nombre y WhatsApp — porque el código de verificación es
justo donde se pierden las reservas. Se ve igual y reserva más rápido.
"""
from datetime import datetime, timedelta

from flask import (Blueprint, flash, redirect, render_template, request,
                   session, url_for)
from sqlalchemy.exc import IntegrityError

import disponibilidad
from models import (ROL_BARBERO, Cita, CitaServicio, Cliente, Foto, Servicio,
                    Usuario, ahora_local, db)
from util import ErrorDato, fecha_valida, texto_limpio

bp = Blueprint("reservas", __name__)

CLAVE_CARRITO = "reserva"
DIAS_A_MOSTRAR = 30          # cuántos días adelante ofrece el carrusel
LARGO_MINIMO_CLAVE = 6


# --- Carrito en sesión --------------------------------------------------------

def _carrito():
    return session.setdefault(CLAVE_CARRITO, {"servicios": [], "barbero_id": None,
                                              "inicio": None})


def _guardar(carrito):
    session[CLAVE_CARRITO] = carrito
    session.modified = True


def _servicios_elegidos(carrito):
    ids = carrito.get("servicios") or []
    if not ids:
        return []
    encontrados = {s.id: s for s in Servicio.query.filter(Servicio.id.in_(ids),
                                                          Servicio.activo.is_(True))}
    # Se respeta el orden en que los fue eligiendo, no el de la base.
    return [encontrados[i] for i in ids if i in encontrados]


def _resumen(carrito):
    elegidos = _servicios_elegidos(carrito)
    barbero = (db.session.get(Usuario, carrito["barbero_id"])
               if carrito.get("barbero_id") else None)
    inicio = datetime.fromisoformat(carrito["inicio"]) if carrito.get("inicio") else None
    duracion = sum(s.duracion_min for s in elegidos)
    return {
        "servicios": elegidos,
        "barbero": barbero,
        "inicio": inicio,
        "fin": inicio + timedelta(minutes=duracion) if inicio else None,
        "duracion_min": duracion,
        "total_centavos": sum(s.precio_centavos for s in elegidos),
    }


def cliente_actual():
    """Lo inyecta app.py para todas las plantillas. Público, por eso sin guion bajo."""
    cid = session.get("cliente_id")
    return db.session.get(Cliente, cid) if cid else None


# --- Portada ------------------------------------------------------------------

@bp.route("/")
def portada():
    """'Seleccionar una opción' — la primera pantalla de la agenda de referencia."""
    return render_template("reserva_portada.html", hay_fotos=Foto.query.count())


# --- Paso 1: Servicios --------------------------------------------------------

@bp.route("/reservar")
def servicios():
    carrito = _carrito()
    return render_template(
        "reserva_servicios.html",
        paso="servicios",
        servicios=Servicio.query.filter_by(activo=True)
                  .order_by(Servicio.orden, Servicio.id).all(),
        elegidos=set(carrito.get("servicios") or []),
        resumen=_resumen(carrito),
    )


@bp.route("/reservar/servicio/<int:sid>", methods=["POST"])
def alternar_servicio(sid):
    carrito = _carrito()
    ids = list(carrito.get("servicios") or [])
    if sid in ids:
        ids.remove(sid)
    else:
        if db.session.get(Servicio, sid) is None:
            flash("Ese servicio ya no está disponible.", "error")
            return redirect(url_for("reservas.servicios"))
        ids.append(sid)
    carrito["servicios"] = ids
    # Cambiar de servicios cambia la duración: la hora elegida puede ya no
    # caber, así que se suelta en vez de arrastrar una reserva imposible.
    carrito["inicio"] = None
    _guardar(carrito)
    return redirect(url_for("reservas.servicios"))


# --- Paso 2: Profesional ------------------------------------------------------

@bp.route("/reservar/profesional")
def profesional():
    carrito = _carrito()
    if not carrito.get("servicios"):
        return redirect(url_for("reservas.servicios"))
    return render_template(
        "reserva_profesional.html",
        paso="profesional",
        barberos=disponibilidad.barberos_activos(),
        elegido=carrito.get("barbero_id"),
        resumen=_resumen(carrito),
    )


@bp.route("/reservar/profesional/<barbero>", methods=["POST"])
def elegir_profesional(barbero):
    """`barbero` = 'cualquiera' o el id. 'Cualquiera' es la máxima disponibilidad."""
    carrito = _carrito()
    if barbero == "cualquiera":
        carrito["barbero_id"] = None
    else:
        # La ruta acepta texto libre: `int()` sin guardia reventaba con un 500
        # ante cualquier cosa que no fuera un número.
        try:
            barbero_id = int(barbero)
        except ValueError:
            flash("Ese profesional no existe.", "error")
            return redirect(url_for("reservas.profesional"))
        u = db.session.get(Usuario, barbero_id)
        # El ROL, no sólo `activo`: el mismo hueco que ya se cerró en
        # `caja.cobro_directo`. Sin esto, un POST con el id de Ramiro o Admin
        # guardaba la cita a nombre del dueño o del superadmin y se la ponía en
        # su agenda.
        if u is None or not u.activo or u.rol != ROL_BARBERO:
            flash("Ese profesional ya no está disponible.", "error")
            return redirect(url_for("reservas.profesional"))
        carrito["barbero_id"] = u.id
    carrito["inicio"] = None          # otro barbero, otros huecos
    _guardar(carrito)
    return redirect(url_for("reservas.hora"))


# --- Paso 3: Hora -------------------------------------------------------------

@bp.route("/reservar/hora")
def hora():
    carrito = _carrito()
    if not carrito.get("servicios"):
        return redirect(url_for("reservas.servicios"))

    resumen = _resumen(carrito)
    hoy = ahora_local().date()
    dia = fecha_valida(request.args.get("dia"), hoy) or hoy
    if dia < hoy:
        dia = hoy

    dias = [hoy + timedelta(days=i) for i in range(DIAS_A_MOSTRAR)]
    # De una sola pasada: día por día eran ~300 consultas para pintar el
    # carrusel, en la página pública más usada.
    libres_por_dia = disponibilidad.horas_libres_por_dia(
        dias, resumen["duracion_min"], carrito.get("barbero_id"))

    return render_template(
        "reserva_hora.html",
        paso="hora",
        dia=dia, dias=dias,
        libres_por_dia=libres_por_dia,
        horas=libres_por_dia.get(dia, []),
        resumen=resumen,
    )


@bp.route("/reservar/hora", methods=["POST"])
def elegir_hora():
    carrito = _carrito()
    # Sin acotar, un POST con dia=9999-12-31 llegaba hasta `ocupado_de`, donde
    # `dia + 1 día` revienta: un 500 en la página pública más usada, sin
    # necesidad de estar identificado.
    dia = fecha_valida(request.form.get("dia"), ahora_local().date())
    try:
        hh, mm = (request.form.get("hora") or "").split(":")
        inicio = datetime.combine(dia, datetime.min.time()).replace(
            hour=int(hh), minute=int(mm))
    except (TypeError, ValueError):
        dia = None
    if dia is None:
        flash("Esa hora no es válida.", "error")
        return redirect(url_for("reservas.hora"))

    carrito["inicio"] = inicio.isoformat()
    _guardar(carrito)
    return redirect(url_for("reservas.confirmar"))


# --- Paso 4: Confirmar --------------------------------------------------------

@bp.route("/reservar/confirmar")
def confirmar():
    carrito = _carrito()
    resumen = _resumen(carrito)
    if not resumen["servicios"] or not resumen["inicio"]:
        return redirect(url_for("reservas.servicios"))
    return render_template("reserva_confirmar.html", paso="confirmar",
                           resumen=resumen)


@bp.route("/reservar/confirmar", methods=["POST"])
def guardar():
    carrito = _carrito()
    resumen = _resumen(carrito)
    if not resumen["servicios"] or not resumen["inicio"]:
        return redirect(url_for("reservas.servicios"))

    try:
        cliente = _resolver_cliente(request)

        inicio, fin = resumen["inicio"], resumen["fin"]
        if inicio <= ahora_local():
            raise ErrorDato("Esa hora ya pasó. Elige otra.")
        if not disponibilidad.dentro_del_horario(inicio, fin):
            raise ErrorDato("A esa hora la barbería está cerrada.")

        # SEGUNDA COMPROBACIÓN. La lista de huecos que vio el cliente era una
        # foto de hace unos minutos; entre tanto alguien pudo tomar el lugar.
        barbero_id = disponibilidad.barbero_libre_en(
            inicio, fin, carrito.get("barbero_id"))
        if barbero_id is None:
            raise ErrorDato("Alguien acaba de tomar esa hora. Elige otra, porfa.")

        cita = Cita(cliente=cliente, barbero_id=barbero_id, inicio=inicio, fin=fin,
                    total_centavos=resumen["total_centavos"],
                    notas=(request.form.get("notas") or "").strip() or None)
        db.session.add(cita)
        db.session.flush()
        for s in resumen["servicios"]:
            db.session.add(CitaServicio(cita_id=cita.id, servicio_id=s.id,
                                        precio_centavos=s.precio_centavos,
                                        duracion_min=s.duracion_min))
        try:
            db.session.commit()
        except IntegrityError:
            # La comprobación de arriba es una foto; el índice único es la
            # decisión. Si dos confirmaron el mismo hueco a la vez, uno pierde
            # aquí y se le dice, en vez de quedar dos citas encimadas.
            db.session.rollback()
            flash("Alguien acaba de tomar esa hora. Elige otra, porfa.", "error")
            return redirect(url_for("reservas.hora"))

        session.pop(CLAVE_CARRITO, None)
        session["cliente_id"] = cliente.id
        return redirect(url_for("reservas.listo", cita_id=cita.id))

    except ErrorDato as e:
        db.session.rollback()
        flash(str(e), "error")
        return redirect(url_for("reservas.confirmar"))


def _resolver_cliente(req):
    """Las dos puertas: cuenta (como la agenda de referencia) o sólo nombre + WhatsApp.

    Quien ya reservó rápido y luego crea cuenta cae sobre el MISMO registro
    (la llave es el teléfono), así que conserva su historial de visitas.
    """
    modo = req.form.get("modo", "rapido")

    if modo == "cuenta":
        email = texto_limpio(req.form.get("email"), "El correo", 120).lower()
        clave = req.form.get("password") or ""
        existente = Cliente.query.filter_by(email=email).first()

        if existente and existente.tiene_cuenta:
            if not existente.check_password(clave):
                raise ErrorDato("Ese correo ya tiene cuenta y la contraseña no coincide.")
            return existente

        if len(clave) < LARGO_MINIMO_CLAVE:
            raise ErrorDato(
                f"La contraseña necesita al menos {LARGO_MINIMO_CLAVE} caracteres.")
        nombre = texto_limpio(req.form.get("nombre"), "Tu nombre", 120)
        telefono = texto_limpio(req.form.get("telefono"), "Tu WhatsApp", 30,
                                obligatorio=False)

        # Se reusa a quien ya existe POR CORREO. Por teléfono sólo si ese
        # registro NO tiene cuenta todavía: así nadie puede apropiarse de una
        # cuenta ajena sabiendo el WhatsApp.
        #
        # LO QUE ESTO NO PROTEGE, y es a propósito: un registro sin cuenta —los
        # que ya existen— sí lo puede adoptar quien conozca el teléfono, y se
        # queda con su historial de visitas. Es el precio de dejar reservar sin
        # registrarse. Si algún día se enseña ese historial en pantalla, aquí
        # hace falta un código por WhatsApp.
        cliente = existente
        if cliente is None and telefono:
            candidato = Cliente.query.filter_by(telefono=telefono).first()
            if candidato is not None and not candidato.tiene_cuenta:
                cliente = candidato
        if cliente is None:
            cliente = Cliente(nombre=nombre, telefono=telefono, email=email)
            db.session.add(cliente)
        else:
            cliente.nombre, cliente.email = nombre, email
            if telefono:
                cliente.telefono = telefono
        cliente.registrar_cuenta(clave)
        return cliente

    nombre = texto_limpio(req.form.get("nombre"), "Tu nombre", 120)
    telefono = texto_limpio(req.form.get("telefono"), "Tu WhatsApp", 30)
    cliente = Cliente.query.filter_by(telefono=telefono).first()
    if cliente is None:
        cliente = Cliente(nombre=nombre, telefono=telefono)
        db.session.add(cliente)
    else:
        cliente.nombre = nombre        # por si cambió cómo se llama
    return cliente


@bp.route("/reservar/listo/<int:cita_id>")
def listo(cita_id):
    cita = db.get_or_404(Cita, cita_id)
    # Sólo se enseña la cita del cliente que la acaba de hacer: sin esto,
    # cambiar el número en la URL enseñaría las citas ajenas.
    if session.get("cliente_id") != cita.cliente_id:
        return redirect(url_for("reservas.portada"))
    return render_template("reserva_listo.html", cita=cita)


@bp.route("/reservar/reiniciar", methods=["POST"])
def reiniciar():
    session.pop(CLAVE_CARRITO, None)
    return redirect(url_for("reservas.portada"))


# --- Catálogo público (lo que el QR enseña sin reservar) ---------------------

@bp.route("/galeria")
def galeria():
    """Los trabajos que Ramiro sube, vistos por el cliente.

    Sin esta pantalla, la galería del panel era un agujero: subía fotos y no
    las veía nadie. Guardar algo que nunca se muestra es una promesa rota.
    """
    return render_template("galeria_publica.html",
                           fotos=Foto.query.order_by(Foto.orden).all())


@bp.route("/servicios-y-precios")
def catalogo():
    return render_template(
        "catalogo.html",
        servicios=Servicio.query.filter_by(activo=True)
                  .order_by(Servicio.orden, Servicio.id).all(),
        barberos=disponibilidad.barberos_activos(),
    )
