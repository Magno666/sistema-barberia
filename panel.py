"""Panel interno: lo primero que ve Ramiro o un barbero al entrar."""
from datetime import datetime, time, timedelta

from flask import Blueprint, render_template

import almacen
import caja
from auth import login_required, usuario_actual
from models import (Cita, ESTADOS_VIVOS, Producto, Servicio, Usuario,
                    ahora_local, medianoche_utc)

bp = Blueprint("panel", __name__, url_prefix="/panel")


@bp.route("/")
@login_required
def inicio():
    u = usuario_actual()
    productos = Producto.query.filter_by(activo=True).all()
    hoy = ahora_local().date()
    # Con un conteo abierto, al barbero tampoco se le enseña aquí: "se está
    # acabando la pomada" es la misma pista que el número exacto.
    from models import Conteo
    ciego = (not u.ve_dinero
             and Conteo.query.filter_by(cerrado_en=None).first() is not None)

    citas = (Cita.query
             .filter(Cita.estado.in_(ESTADOS_VIVOS),
                     Cita.inicio >= datetime.combine(hoy, time.min),
                     Cita.inicio < datetime.combine(hoy + timedelta(days=1), time.min))
             .order_by(Cita.inicio))
    # El barbero abre la app para ver LO SUYO, no el día de todos.
    if not u.es_dueno:
        citas = citas.filter_by(barbero_id=u.id)

    return render_template(
        "panel.html",
        usuario=u,
        hoy=hoy,
        citas_hoy=citas.all(),
        total_servicios=Servicio.query.filter_by(activo=True).count(),
        total_productos=len(productos),
        stock_bajo=[] if ciego else [p for p in productos if p.stock_bajo],
        a_ciegas=ciego,
        total_barberos=Usuario.query.filter_by(activo=True).count(),
        fugas=almacen.resumen_fugas() if u.ve_dinero else None,
        corte_hoy=caja.corte(desde=medianoche_utc()) if u.ve_dinero else None,
        pendientes=[c for c in caja.pendientes_de_cobrar()
                    if u.es_dueno or c.barbero_id == u.id],
    )

