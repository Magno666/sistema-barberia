"""Reportes. Sólo para quien ve dinero: el dueño (y dios, por encima).

Si el que puede estar fugándose ve el reporte de fugas, sabe exactamente
cuánto puede tomar sin que se note.
"""
from datetime import timedelta

import almacen
import caja
from flask import Blueprint, render_template, request

from auth import solo_dueno, usuario_actual
from models import (AJUSTE, ETIQUETA_MOVIMIENTO, MERMA, TIPOS_MOVIMIENTO,
                    Usuario, ahora, medianoche_utc)

bp = Blueprint("reportes", __name__, url_prefix="/reportes")

RANGOS = {
    "hoy": ("Hoy", 1),
    "semana": ("Últimos 7 días", 7),
    "mes": ("Últimos 30 días", 30),
    "todo": ("Todo", None),
}
RANGO_POR_DEFECTO = "mes"


def _a_local(utc):
    """El corte filtra por `cobrado_en` (UTC) pero las citas viven en hora de
    pared. Para compararlas hay que traducir la frontera."""
    from datetime import timezone

    from models import TZ
    return utc.replace(tzinfo=timezone.utc).astimezone(TZ).replace(tzinfo=None)


def _desde(clave):
    dias = RANGOS.get(clave, RANGOS[RANGO_POR_DEFECTO])[1]
    if dias is None:
        return None
    if dias == 1:
        # "Hoy" es desde la medianoche DE GUADALAJARA, no la de UTC. Calcularla
        # con `ahora()` hacía que el día corriera de 18:00 a 18:00 hora local:
        # a las seis de la tarde, justo cuando Ramiro hace el corte en ESTA
        # pantalla, se tiraba todo lo cobrado desde las 00:00.
        return medianoche_utc()
    return ahora() - timedelta(days=dias)


@bp.route("/")
@solo_dueno
def inicio():
    rango = request.args.get("rango", RANGO_POR_DEFECTO)
    if rango not in RANGOS:
        rango = RANGO_POR_DEFECTO
    desde = _desde(rango)

    fugas = almacen.resumen_fugas(desde=desde)
    corte = caja.corte(desde=desde)

    return render_template(
        "reportes.html",
        usuario=usuario_actual(),
        rango=rango, rangos=RANGOS, etiqueta_rango=RANGOS[rango][0],
        fugas=fugas, caja=corte,
        # Acotados al mismo periodo que se está mirando: si no, el aviso
        # contaba citas de hace un mes bajo el título "hoy".
        pendientes=[c for c in caja.pendientes_de_cobrar()
                    if desde is None or c.inicio >= _a_local(desde)],
        merma_centavos=fugas["por_tipo"].get(MERMA, 0),
        ajuste_centavos=fugas["por_tipo"].get(AJUSTE, 0),
        valor_almacen=almacen.valor_inventario_centavos(),
        bajo_minimo=almacen.bajo_minimo(),
    )


@bp.route("/historial")
@solo_dueno
def historial():
    """Quién movió qué. La pregunta con la que Ramiro arranca la investigación."""
    rango = request.args.get("rango", RANGO_POR_DEFECTO)
    if rango not in RANGOS:
        rango = RANGO_POR_DEFECTO

    uid = request.args.get("usuario", type=int)
    if uid is not None and not (0 < uid < 2**31):
        uid = None          # un id gigante revienta al consultar
    tipo = request.args.get("tipo")
    if tipo not in TIPOS_MOVIMIENTO:
        tipo = None

    return render_template(
        "historial.html",
        usuario=usuario_actual(),
        movimientos=almacen.movimientos_de(usuario_id=uid, tipo=tipo,
                                           desde=_desde(rango)),
        usuarios=Usuario.query.order_by(Usuario.nombre).all(),
        tipos=TIPOS_MOVIMIENTO, etiquetas=ETIQUETA_MOVIMIENTO,
        rango=rango, rangos=RANGOS, filtro_usuario=uid, filtro_tipo=tipo,
    )
