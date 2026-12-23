"""Servicios: lo que se ofrece y lo que alimenta la agenda.

Los barberos VEN la lista (la necesitan para cobrar), pero sólo el dueño edita.
Un precio que cualquiera puede cambiar es otra vía de fuga: no sabrías si el
corte de $250 se cobró en $200 por error o a propósito.
"""
from flask import Blueprint, flash, redirect, render_template, request, url_for

import imagenes
from auth import login_required, solo_dueno, usuario_actual
from models import Horario, Servicio, db
from util import ErrorDato, a_centavos, a_entero, texto_limpio

bp = Blueprint("servicios", __name__, url_prefix="/servicios")


def _ordenados(solo_activos=False):
    q = Servicio.query
    if solo_activos:
        q = q.filter_by(activo=True)
    return q.order_by(Servicio.orden, Servicio.id).all()


@bp.route("/")
@login_required
def inicio():
    return render_template("servicios.html",
                           servicios=_ordenados(),
                           usuario=usuario_actual())


@bp.route("/nuevo", methods=["GET", "POST"])
@solo_dueno
def nuevo():
    if request.method == "POST":
        try:
            s = Servicio()
            _leer_formulario(s, request)
            s.orden = (db.session.query(db.func.max(Servicio.orden)).scalar() or 0) + 1
            db.session.add(s)
            db.session.commit()
            flash(f"Servicio «{s.nombre}» dado de alta.", "ok")
            return redirect(url_for("servicios.inicio"))
        except (ErrorDato, imagenes.ErrorImagen) as e:
            db.session.rollback()
            flash(str(e), "error")

    return render_template("servicio_form.html", servicio=None,
                           usuario=usuario_actual())


@bp.route("/<int:sid>/editar", methods=["GET", "POST"])
@solo_dueno
def editar(sid):
    s = db.get_or_404(Servicio, sid)
    if request.method == "POST":
        try:
            _leer_formulario(s, request)
            db.session.commit()
            flash(f"«{s.nombre}» actualizado.", "ok")
            return redirect(url_for("servicios.inicio"))
        except (ErrorDato, imagenes.ErrorImagen) as e:
            db.session.rollback()
            flash(str(e), "error")

    return render_template("servicio_form.html", servicio=s,
                           usuario=usuario_actual())


@bp.route("/<int:sid>/visibilidad", methods=["POST"])
@solo_dueno
def visibilidad(sid):
    """Ocultar en vez de borrar.

    Un servicio borrado se lleva por delante el historial de las citas que lo
    usaron. Ocultarlo lo saca de la reserva y deja el pasado intacto.
    """
    s = db.get_or_404(Servicio, sid)
    s.activo = not s.activo
    db.session.commit()
    flash(f"«{s.nombre}» {'visible' if s.activo else 'oculto'} en la reserva.", "ok")
    return redirect(url_for("servicios.inicio"))


def _leer_formulario(s, req):
    s.nombre = texto_limpio(req.form.get("nombre"), "El nombre", 120)
    # Dos servicios con el mismo nombre son indistinguibles en la reserva y en
    # el historial: el cliente no sabe cuál elegir y el reporte no sabe cuál
    # cobró. Se compara sin distinguir mayúsculas.
    repetido = Servicio.query.filter(
        db.func.lower(Servicio.nombre) == s.nombre.lower(),
        Servicio.id != s.id).first()
    if repetido is not None:
        raise ErrorDato(f"Ya existe un servicio llamado «{repetido.nombre}».")
    s.descripcion = (req.form.get("descripcion") or "").strip()
    s.categoria = texto_limpio(req.form.get("categoria"), "La categoría", 60,
                               obligatorio=False) or "General"
    s.duracion_min = a_entero(req.form.get("duracion_min"), "La duración", minimo=5)
    s.precio_centavos = a_centavos(req.form.get("precio"), "El precio")
    s.solo_hombres = req.form.get("solo_hombres") == "si"

    nueva = imagenes.guardar(req.files.get("foto"))
    if nueva:
        anterior = s.foto
        s.foto = nueva
        if anterior:
            imagenes.borrar(anterior)
    elif req.form.get("quitar_foto") == "si" and s.foto:
        imagenes.borrar(s.foto)
        s.foto = None

    _avisar_si_no_cabe(s)


def _avisar_si_no_cabe(servicio):
    """Un servicio que no entra en ninguna jornada NUNCA ofrece horas.

    El cliente entra a reservarlo, ve la lista de horas vacía y se va sin
    entender nada. Se guarda igual —quizá el dueño va a ampliar el horario—
    pero se le dice, porque desde el panel esto es invisible.
    """
    tramo_mas_largo = max(
        (h.tramo_mas_largo_min for h in Horario.query.filter_by(cerrado=False)),
        default=0)

    if tramo_mas_largo and servicio.duracion_min > tramo_mas_largo:
        flash(f"«{servicio.nombre}» dura {servicio.duracion_texto} y el turno más "
              f"largo que tienes es de {tramo_mas_largo // 60} h. Nunca va a "
              f"aparecer con horas libres: alarga el horario o acorta el servicio.",
              "error")
