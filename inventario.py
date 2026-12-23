"""Inventario: productos, movimientos y conteo físico.

Quién ve qué:
  - Barbero: registra venta, consumo, merma y devolución; cuenta en un conteo.
    NO ve costos, ni valor de almacén, ni el historial de los demás.
  - Dueño:   además captura compras (dinero saliendo), edita productos, abre
             y cierra conteos, y ve todo el historial.
"""
from flask import Blueprint, flash, redirect, render_template, request, url_for

import almacen
import imagenes
from almacen import ErrorInventario
from auth import login_required, solo_dueno, usuario_actual
from models import (COMPRA, ETIQUETA_MOVIMIENTO, TIPOS_MANUALES_BARBERO,
                    Conteo, Movimiento, Producto, db)
from util import ErrorDato, a_centavos, a_entero, texto_limpio

bp = Blueprint("inventario", __name__, url_prefix="/inventario")

# El dueño puede capturar compras además de lo que captura un barbero.
TIPOS_DUENO = TIPOS_MANUALES_BARBERO + (COMPRA,)


def _tipos_para(u):
    return TIPOS_DUENO if u.es_dueno else TIPOS_MANUALES_BARBERO


def _a_ciegas(usuario):
    """¿Hay que esconderle las existencias a quien está contando?

    EL CONTEO A CIEGAS NO SIRVE DE NADA si el número está a un clic. La hoja
    de conteo no lo enseñaba, pero `/inventario/` sí: bastaba con abrir otra
    pestaña, copiar los números y transcribirlos. El conteo nunca marcaba
    diferencia y la función central de la app quedaba anulada.

    Se esconde a los barberos mientras haya un conteo abierto —son quienes
    cuentan, y quien pudiera estar fugándose está entre ellos—. El dueño los
    sigue viendo: es quien audita y quien cierra.
    """
    return (not usuario.ve_dinero
            and Conteo.query.filter_by(cerrado_en=None).first() is not None)


@bp.route("/")
@login_required
def inicio():
    u = usuario_actual()
    productos = Producto.query.filter_by(activo=True).order_by(Producto.nombre).all()
    ciego = _a_ciegas(u)
    return render_template(
        "inventario.html",
        usuario=u,
        productos=productos,
        a_ciegas=ciego,
        bajo_minimo=[] if ciego else [p for p in productos if p.stock_bajo],
        valor_centavos=almacen.valor_inventario_centavos() if u.ve_dinero else None,
        conteo_abierto=Conteo.query.filter_by(cerrado_en=None).first(),
    )


# --- Productos (alta y edición: sólo el dueño) -------------------------------

@bp.route("/nuevo", methods=["GET", "POST"])
@solo_dueno
def nuevo():
    if request.method == "POST":
        try:
            p = Producto()
            _leer_producto(p, request)
            db.session.add(p)
            db.session.commit()
            flash(f"Producto «{p.nombre}» dado de alta.", "ok")
            return redirect(url_for("inventario.inicio"))
        except (ErrorDato, imagenes.ErrorImagen) as e:
            db.session.rollback()
            flash(str(e), "error")
    return render_template("producto_form.html", producto=None, usuario=usuario_actual())


@bp.route("/<int:pid>/editar", methods=["GET", "POST"])
@solo_dueno
def editar(pid):
    p = db.get_or_404(Producto, pid)
    if request.method == "POST":
        try:
            _leer_producto(p, request)
            db.session.commit()
            flash(f"«{p.nombre}» actualizado.", "ok")
            return redirect(url_for("inventario.detalle", pid=p.id))
        except (ErrorDato, imagenes.ErrorImagen) as e:
            db.session.rollback()
            flash(str(e), "error")
    return render_template("producto_form.html", producto=p, usuario=usuario_actual())


def _leer_producto(p, req):
    p.nombre = texto_limpio(req.form.get("nombre"), "El nombre", 120)
    # Dos productos con el mismo nombre parten el inventario en dos: el conteo
    # cuadra en uno y falta en el otro, y la fuga queda repartida entre ambos.
    repetido = Producto.query.filter(
        db.func.lower(Producto.nombre) == p.nombre.lower(),
        Producto.id != p.id).first()
    if repetido is not None:
        raise ErrorDato(f"Ya existe un producto llamado «{repetido.nombre}».")
    p.categoria = texto_limpio(req.form.get("categoria"), "La categoría", 60,
                               obligatorio=False) or "General"
    p.unidad = texto_limpio(req.form.get("unidad"), "La unidad", 20,
                            obligatorio=False) or "pieza"
    p.stock_minimo = a_entero(req.form.get("stock_minimo"), "El stock mínimo", minimo=0)
    p.precio_compra_centavos = a_centavos(req.form.get("precio_compra"), "El costo")
    p.precio_venta_centavos = a_centavos(req.form.get("precio_venta"), "El precio de venta")

    # OJO: el stock inicial NO se edita aquí. Se mueve con un movimiento, que
    # deja rastro. Un campo "stock" editable sería la puerta trasera perfecta
    # para cuadrar un faltante sin que nadie se entere.
    nueva = imagenes.guardar(req.files.get("foto"))
    if nueva:
        anterior = p.foto
        p.foto = nueva
        if anterior:
            imagenes.borrar(anterior)


# --- Detalle e historial ------------------------------------------------------

@bp.route("/<int:pid>")
@login_required
def detalle(pid):
    u = usuario_actual()
    p = db.get_or_404(Producto, pid)
    ciego = _a_ciegas(u)
    # Con un conteo abierto, el historial también delata la existencia: cada
    # movimiento lleva el stock antes y después.
    movimientos = [] if ciego else (
        Movimiento.query.filter_by(producto_id=p.id)
        .order_by(Movimiento.creado_en.desc()).limit(100).all())
    return render_template("producto_detalle.html", producto=p, usuario=u,
                           a_ciegas=ciego, movimientos=movimientos,
                           etiquetas=ETIQUETA_MOVIMIENTO)


# --- Movimientos --------------------------------------------------------------

@bp.route("/<int:pid>/mover", methods=["GET", "POST"])
@login_required
def mover(pid):
    u = usuario_actual()
    p = db.get_or_404(Producto, pid)
    tipos = _tipos_para(u)

    if request.method == "POST":
        try:
            tipo = request.form.get("tipo")
            if tipo not in tipos:
                # La lista del <select> no es la defensa: ésta lo es.
                raise ErrorInventario("No puedes registrar ese tipo de movimiento.")
            cantidad = a_entero(request.form.get("cantidad"), "La cantidad", minimo=1)
            almacen.registrar_movimiento(
                producto=p, usuario=u, tipo=tipo, cantidad=cantidad,
                motivo=request.form.get("motivo"),
                decir_existencia=not _a_ciegas(u))
            db.session.commit()
            flash(f"{ETIQUETA_MOVIMIENTO[tipo]} de {cantidad} · {p.nombre} "
                  f"registrada a tu nombre.", "ok")
            return redirect(url_for("inventario.detalle", pid=p.id))
        except (ErrorInventario, ErrorDato) as e:
            db.session.rollback()
            flash(str(e), "error")

    return render_template("movimiento_form.html", producto=p, usuario=u,
                           a_ciegas=_a_ciegas(u), tipos=tipos,
                           etiquetas=ETIQUETA_MOVIMIENTO)


# --- Conteo físico ------------------------------------------------------------

@bp.route("/conteo", methods=["GET", "POST"])
@login_required
def conteo():
    """Abrir un conteo es cosa del dueño; contar lo puede hacer cualquiera."""
    u = usuario_actual()
    abierto = Conteo.query.filter_by(cerrado_en=None).first()

    if request.method == "POST":
        if not u.es_dueno:
            flash("Sólo el dueño abre un conteo.", "error")
            return redirect(url_for("inventario.conteo"))
        try:
            c = almacen.abrir_conteo(u, request.form.get("nota"))
            db.session.commit()
            flash("Conteo abierto. Cuenta lo que HAY en el estante.", "ok")
            return redirect(url_for("inventario.conteo_detalle", cid=c.id))
        except ErrorInventario as e:
            db.session.rollback()
            flash(str(e), "error")

    cerrados = (Conteo.query.filter(Conteo.cerrado_en.isnot(None))
                .order_by(Conteo.cerrado_en.desc()).limit(20).all())
    return render_template("conteos.html", usuario=u, abierto=abierto,
                           cerrados=cerrados)


@bp.route("/conteo/<int:cid>", methods=["GET", "POST"])
@login_required
def conteo_detalle(cid):
    u = usuario_actual()
    c = db.get_or_404(Conteo, cid)

    if request.method == "POST" and not c.cerrado:
        try:
            for linea in c.lineas:
                crudo = request.form.get(f"contado_{linea.id}")
                if crudo is None or str(crudo).strip() == "":
                    continue
                almacen.guardar_conteo_linea(
                    linea, a_entero(crudo, f"«{linea.producto.nombre}»", minimo=0))
            db.session.commit()
            flash("Conteo guardado.", "ok")
        except (ErrorInventario, ErrorDato) as e:
            db.session.rollback()
            flash(str(e), "error")
        return redirect(url_for("inventario.conteo_detalle", cid=c.id))

    return render_template("conteo_detalle.html", conteo=c, usuario=u)


@bp.route("/conteo/<int:cid>/cerrar", methods=["POST"])
@solo_dueno
def conteo_cerrar(cid):
    u = usuario_actual()
    c = db.get_or_404(Conteo, cid)
    try:
        ajustes = almacen.cerrar_conteo(c, u)
        db.session.commit()
        if ajustes:
            flash(f"Conteo cerrado. Se ajustaron {len(ajustes)} productos y quedó "
                  f"registrado el faltante con tu nombre.", "ok")
        else:
            flash("Conteo cerrado: todo cuadró exacto.", "ok")
    except ErrorInventario as e:
        db.session.rollback()
        flash(str(e), "error")
    return redirect(url_for("inventario.conteo_detalle", cid=c.id))
