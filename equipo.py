"""Alta y baja de usuarios, respetando la jerarquía dios > dueño > barbero.

Nadie puede crear a alguien por encima de sí mismo: si un barbero pudiera
hacerse dueño, o un dueño hacerse dios, los roles no protegerían nada.

Y la baja DESACTIVA, no borra. Cada movimiento de inventario apunta a su
usuario; borrarlo dejaría huérfano el historial justo del empleado que quizá
se estaba llevando el producto. Un empleado que se va deja de entrar, pero
todo lo que hizo sigue firmado con su nombre.
"""
from flask import Blueprint, flash, redirect, render_template, request, url_for

from auth import solo_dueno, usuario_actual
from models import (ESTADOS_VIVOS, ETIQUETA_ROL, ROL_BARBERO, ROL_DIOS,
                    ROL_DUENO, Cita, Movimiento, Usuario, ahora_local, db)
from util import ErrorDato, clave_dictable, texto_limpio

bp = Blueprint("equipo", __name__, url_prefix="/equipo")

LARGO_MINIMO_CLAVE = 6


def _roles_que_puede_crear(actor):
    """Un dios reparte cualquier rol; un dueño sólo puede crear barberos."""
    if actor.es_dios:
        return (ROL_DIOS, ROL_DUENO, ROL_BARBERO)
    return (ROL_BARBERO,)


def _puede_tocar(actor, objetivo):
    if actor.id == objetivo.id:
        return True                  # editarse a uno mismo, sí
    if actor.es_dios:
        return True
    # El dueño manda sobre sus barberos, no sobre otros dueños ni sobre dios.
    return actor.rol == ROL_DUENO and objetivo.rol == ROL_BARBERO


@bp.route("/")
@solo_dueno
def inicio():
    actor = usuario_actual()
    usuarios = Usuario.query.order_by(Usuario.activo.desc(), Usuario.rol,
                                      Usuario.nombre).all()
    # Cuántos movimientos lleva cada quien: el dato con el que el dueño
    # arranca cuando quiere saber por dónde se le va el producto.
    conteos = dict(
        db.session.query(Movimiento.usuario_id, db.func.count(Movimiento.id))
        .group_by(Movimiento.usuario_id).all())
    return render_template("equipo.html", usuarios=usuarios, usuario=actor,
                           conteos=conteos, puede_tocar=_puede_tocar,
                           etiquetas=ETIQUETA_ROL)


@bp.route("/nuevo", methods=["GET", "POST"])
@solo_dueno
def nuevo():
    actor = usuario_actual()
    permitidos = _roles_que_puede_crear(actor)

    if request.method == "POST":
        try:
            nombre = texto_limpio(request.form.get("nombre"), "El nombre", 80)
            login = texto_limpio(request.form.get("usuario"), "El usuario", 40).lower()
            clave = request.form.get("password") or ""
            rol = request.form.get("rol") or ROL_BARBERO

            if rol not in permitidos:
                raise ErrorDato("No puedes dar de alta a alguien con ese rol.")
            if " " in login:
                raise ErrorDato("El usuario no puede llevar espacios.")
            if len(clave) < LARGO_MINIMO_CLAVE:
                raise ErrorDato(
                    f"La contraseña necesita al menos {LARGO_MINIMO_CLAVE} caracteres.")
            if Usuario.query.filter_by(usuario=login).first():
                raise ErrorDato(f"Ya existe un usuario «{login}».")

            u = Usuario(nombre=nombre, usuario=login, rol=rol,
                        puesto=texto_limpio(request.form.get("puesto"), "El puesto",
                                            60, obligatorio=False) or "Peluquero-barbero",
                        telefono=(request.form.get("telefono") or "").strip())
            u.set_password(clave)
            db.session.add(u)
            db.session.commit()
            flash(f"{u.nombre} dado de alta como {u.etiqueta_rol.lower()}.", "ok")
            return redirect(url_for("equipo.inicio"))
        except ErrorDato as e:
            db.session.rollback()
            flash(str(e), "error")

    return render_template("equipo_form.html", objetivo=None, usuario=actor,
                           roles=permitidos, etiquetas=ETIQUETA_ROL,
                           sugerida=clave_dictable())


@bp.route("/<int:uid>/editar", methods=["GET", "POST"])
@solo_dueno
def editar(uid):
    actor = usuario_actual()
    objetivo = db.get_or_404(Usuario, uid)
    if not _puede_tocar(actor, objetivo):
        flash("No puedes editar a ese usuario.", "error")
        return redirect(url_for("equipo.inicio"))

    permitidos = _roles_que_puede_crear(actor)

    if request.method == "POST":
        try:
            objetivo.nombre = texto_limpio(request.form.get("nombre"), "El nombre", 80)
            objetivo.puesto = texto_limpio(request.form.get("puesto"), "El puesto", 60,
                                           obligatorio=False) or objetivo.puesto
            objetivo.telefono = (request.form.get("telefono") or "").strip()

            rol = request.form.get("rol")
            if rol and rol != objetivo.rol:
                if rol not in permitidos:
                    raise ErrorDato("No puedes asignar ese rol.")
                if objetivo.id == actor.id:
                    # Si el único dios se degrada a sí mismo, nadie puede
                    # devolverle el permiso: quedaría el sistema sin cabeza.
                    raise ErrorDato("No puedes cambiarte el rol a ti mismo.")
                objetivo.rol = rol

            clave = request.form.get("password") or ""
            if clave:
                if len(clave) < LARGO_MINIMO_CLAVE:
                    raise ErrorDato(
                        f"La contraseña necesita al menos {LARGO_MINIMO_CLAVE} caracteres.")
                objetivo.set_password(clave)

            db.session.commit()
            flash(f"{objetivo.nombre} actualizado.", "ok")
            return redirect(url_for("equipo.inicio"))
        except ErrorDato as e:
            db.session.rollback()
            flash(str(e), "error")

    return render_template("equipo_form.html", objetivo=objetivo, usuario=actor,
                           roles=permitidos, etiquetas=ETIQUETA_ROL,
                           sugerida=clave_dictable())


@bp.route("/<int:uid>/acceso", methods=["POST"])
@solo_dueno
def acceso(uid):
    """Dar de baja = quitar el acceso. El historial NO se toca."""
    actor = usuario_actual()
    objetivo = db.get_or_404(Usuario, uid)

    if not _puede_tocar(actor, objetivo):
        flash("No puedes dar de baja a ese usuario.", "error")
        return redirect(url_for("equipo.inicio"))
    if objetivo.id == actor.id:
        flash("No puedes darte de baja a ti mismo.", "error")
        return redirect(url_for("equipo.inicio"))
    if objetivo.activo and _es_ultimo_mando(objetivo):
        flash("Es el último con mando: si lo das de baja nadie podría administrar.",
              "error")
        return redirect(url_for("equipo.inicio"))

    # Las citas futuras NO se cancelan solas: puede que Ramiro lo cubra él
    # mismo o lo reasigne. Pero tiene que ENTERARSE, porque si no el cliente
    # llega el sábado y no hay quién lo atienda.
    pendientes = []
    if objetivo.activo:
        pendientes = (Cita.query
                      .filter(Cita.barbero_id == objetivo.id,
                              Cita.estado.in_(ESTADOS_VIVOS),
                              Cita.inicio > ahora_local())
                      .order_by(Cita.inicio).all())

    objetivo.activo = not objetivo.activo
    db.session.commit()

    if objetivo.activo:
        flash(f"{objetivo.nombre} reactivado.", "ok")
    else:
        aviso = (f"{objetivo.nombre} dado de baja. "
                 f"Su historial de movimientos sigue intacto.")
        if pendientes:
            cuando = ", ".join(
                f"{c.inicio.strftime('%d/%m %H:%M')} ({c.cliente.nombre})"
                for c in pendientes[:4])
            resto = f" y {len(pendientes) - 4} más" if len(pendientes) > 4 else ""
            aviso += (f" OJO: le quedan {len(pendientes)} cita(s) por atender "
                      f"— {cuando}{resto}. Reasígnalas o cancélalas.")
        flash(aviso, "error" if pendientes else "ok")
    return redirect(url_for("equipo.inicio"))


def _es_ultimo_mando(objetivo):
    if objetivo.rol not in (ROL_DIOS, ROL_DUENO):
        return False
    otros = Usuario.query.filter(
        Usuario.id != objetivo.id,
        Usuario.activo.is_(True),
        Usuario.rol.in_((ROL_DIOS, ROL_DUENO)),
    ).count()
    return otros == 0
