"""La agenda vista desde adentro: qué citas hay y quién las atiende.

El barbero ve SU día (es lo que necesita para trabajar); el dueño ve el de
todos. Cancelar libera el hueco de inmediato, porque el hueco ocupado por una
cita muerta es dinero que no entra.
"""
from datetime import datetime, time, timedelta

from flask import Blueprint, flash, redirect, render_template, request, url_for

import caja
import disponibilidad
from auth import login_required, solo_dueno, usuario_actual
from caja import ErrorCaja
from models import (ETIQUETA_PAGO, METODOS_PAGO,
                    Bloqueo, Cita, Servicio, ahora_local, medianoche_utc, db)
from util import (ErrorDato, a_centavos, fecha_valida, momento_valido,
                  texto_limpio)

bp = Blueprint("agenda", __name__, url_prefix="/panel/agenda")


@bp.route("/")
@login_required
def inicio():
    u = usuario_actual()
    dia = fecha_valida(request.args.get("dia"), ahora_local().date()) \
        or ahora_local().date()

    # El barbero mira lo suyo; el dueño puede mirar a cualquiera o a todos.
    barbero_id = request.args.get("barbero", type=int)
    # Un id gigante llega hasta SQLite y revienta con OverflowError; además
    # deja la sesión inservible. Nada por encima de esto es un id real.
    if barbero_id is not None and not (0 < barbero_id < 2**31):
        barbero_id = None
    if not u.es_dueno:
        barbero_id = u.id

    q = Cita.query.filter(
        Cita.inicio >= datetime.combine(dia, time.min),
        Cita.inicio < datetime.combine(dia + timedelta(days=1), time.min),
    )
    if barbero_id:
        q = q.filter_by(barbero_id=barbero_id)

    citas = q.order_by(Cita.inicio).all()

    # Lo que ya pasó y nadie cobró ni marcó: cada una es dinero que entró y no
    # está en ningún lado, o un cliente que no llegó y nadie anotó.
    pendientes = caja.pendientes_de_cobrar()
    if not u.es_dueno:
        pendientes = [c for c in pendientes if c.barbero_id == u.id]

    return render_template(
        "agenda.html", usuario=u, dia=dia, citas=citas,
        activas=[c for c in citas if c.viva],
        pendientes=pendientes,
        cobrado_hoy=caja.corte(desde=medianoche_utc())["total_centavos"] if u.ve_dinero else None,
        barberos=disponibilidad.barberos_activos(),
        filtro_barbero=barbero_id,
        ayer=dia - timedelta(days=1), manana=dia + timedelta(days=1),
        hoy=ahora_local().date(),
    )


@bp.route("/<int:cita_id>/cobrar", methods=["GET", "POST"])
@login_required
def cobrar(cita_id):
    """El paso que faltaba: registrar que vino, se le atendió y pagó."""
    u = usuario_actual()
    cita = db.get_or_404(Cita, cita_id)
    if not u.es_dueno and cita.barbero_id != u.id:
        flash("Esa cita no es tuya.", "error")
        return redirect(url_for("agenda.inicio"))

    if request.method == "POST":
        try:
            crudo = (request.form.get("cobrado") or "").strip()
            monto = a_centavos(crudo, "El cobro") if crudo else None
            caja.cobrar(cita, u, cobrado_centavos=monto,
                        metodo_pago=request.form.get("metodo_pago") or "efectivo",
                        nota=(request.form.get("nota") or "").strip() or None)
            db.session.commit()
            flash(f"Cobrado {cita.cobrado_centavos / 100:,.0f} MXN a "
                  f"{cita.cliente.nombre}. Queda a tu nombre.", "ok")
            return redirect(url_for("agenda.inicio",
                                    dia=cita.inicio.date().isoformat()))
        except (ErrorCaja, ErrorDato) as e:
            db.session.rollback()
            flash(str(e), "error")

    return render_template("cobrar.html", cita=cita, usuario=u,
                           metodos=METODOS_PAGO, etiquetas_pago=ETIQUETA_PAGO)


@bp.route("/<int:cita_id>/no-llego", methods=["POST"])
@login_required
def no_llego(cita_id):
    u = usuario_actual()
    cita = db.get_or_404(Cita, cita_id)
    if not u.es_dueno and cita.barbero_id != u.id:
        flash("Esa cita no es tuya.", "error")
        return redirect(url_for("agenda.inicio"))
    try:
        caja.marcar_no_llego(cita, u)
        db.session.commit()
        flash(f"{cita.cliente.nombre} marcado como que no llegó. "
              f"El hueco queda libre.", "ok")
    except ErrorCaja as e:
        db.session.rollback()
        flash(str(e), "error")
    return redirect(url_for("agenda.inicio", dia=cita.inicio.date().isoformat()))


@bp.route("/mostrador", methods=["GET", "POST"])
@login_required
def mostrador():
    """Cobro sin cita: llegó, se le atendió, se le cobra. El caso más común.

    Obligar a inventar una reserva antes de poder cobrar haría que nadie
    registre nada — y entonces el corte de caja vuelve a mentir.
    """
    u = usuario_actual()
    if request.method == "POST":
        try:
            ids = [int(x) for x in request.form.getlist("servicios")]
            if not ids:
                raise ErrorCaja("Elige al menos un servicio.")
            crudo = (request.form.get("cobrado") or "").strip()
            cita = caja.cobro_directo(
                u, ids,
                barbero_id=request.form.get("barbero", type=int),
                nombre_cliente=request.form.get("nombre"),
                telefono=request.form.get("telefono"),
                cobrado_centavos=a_centavos(crudo, "El cobro") if crudo else None,
                metodo_pago=request.form.get("metodo_pago") or "efectivo")
            db.session.commit()
            flash(f"Cobrado {cita.cobrado_centavos / 100:,.0f} MXN. "
                  f"Queda a tu nombre.", "ok")
            return redirect(url_for("agenda.inicio"))
        except (ErrorCaja, ErrorDato, ValueError) as e:
            db.session.rollback()
            flash(str(e), "error")

    return render_template(
        "mostrador.html", usuario=u,
        servicios=Servicio.query.filter_by(activo=True)
                  .order_by(Servicio.orden, Servicio.id).all(),
        barberos=disponibilidad.barberos_activos(),
        metodos=METODOS_PAGO, etiquetas_pago=ETIQUETA_PAGO)


@bp.route("/<int:cita_id>/cancelar", methods=["POST"])
@login_required
def cancelar(cita_id):
    u = usuario_actual()
    cita = db.get_or_404(Cita, cita_id)
    if not u.es_dueno and cita.barbero_id != u.id:
        flash("Esa cita no es tuya.", "error")
        return redirect(url_for("agenda.inicio"))

    # Se marca cancelada en vez de borrarse: así queda constancia de cuántas
    # citas se caen y con quién, que es un dato del negocio, no basura.
    try:
        caja.cancelar(cita, u)
        db.session.commit()
        flash(f"Cita de {cita.cliente.nombre} cancelada. El hueco quedó libre.", "ok")
    except ErrorCaja as e:
        db.session.rollback()
        flash(str(e), "error")
    return redirect(url_for("agenda.inicio", dia=cita.inicio.date().isoformat()))


# --- Bloqueos -----------------------------------------------------------------

@bp.route("/bloqueos", methods=["GET", "POST"])
@solo_dueno
def bloqueos():
    u = usuario_actual()

    if request.method == "POST":
        try:
            inicio = _leer_momento(request.form.get("inicio"), "El inicio")
            fin = _leer_momento(request.form.get("fin"), "El fin")
            if fin <= inicio:
                raise ErrorDato("El fin tiene que ir después del inicio.")

            bid = request.form.get("barbero", type=int)
            db.session.add(Bloqueo(
                barbero_id=bid or None, inicio=inicio, fin=fin,
                motivo=texto_limpio(request.form.get("motivo"), "El motivo", 200,
                                    obligatorio=False),
                creado_por_id=u.id))
            db.session.commit()
            flash("Bloqueo guardado. Esas horas dejan de ofrecerse.", "ok")
            return redirect(url_for("agenda.bloqueos"))
        except ErrorDato as e:
            db.session.rollback()
            flash(str(e), "error")

    return render_template(
        "bloqueos.html", usuario=u,
        bloqueos=Bloqueo.query.filter(Bloqueo.fin >= ahora_local())
                 .order_by(Bloqueo.inicio).all(),
        barberos=disponibilidad.barberos_activos())


@bp.route("/bloqueos/<int:bid>/borrar", methods=["POST"])
@solo_dueno
def borrar_bloqueo(bid):
    b = db.get_or_404(Bloqueo, bid)
    db.session.delete(b)
    db.session.commit()
    flash("Bloqueo quitado. Esas horas vuelven a ofrecerse.", "ok")
    return redirect(url_for("agenda.bloqueos"))


def _leer_momento(valor, campo):
    """Del <input type=datetime-local>. Va en hora de pared, como la agenda.

    Acotado: un bloqueo con el año mal tecleado (2099, 9999) hacía que la
    página pública de reservas recorriera millones de días, y además no salía
    en la lista de bloqueos activos, así que no se podía ni borrar.
    """
    momento = momento_valido(valor, ahora_local().date())
    if momento is None:
        raise ErrorDato(f"{campo} no es una fecha y hora válida, o está "
                        f"demasiado lejos. Revisa el año.")
    return momento
