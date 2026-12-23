"""Operaciones de inventario. Aquí vive la regla, no en las pantallas.

Que la validación esté en el modelo y no en la ruta protege a cualquier código
futuro que llame directo — una pantalla nueva no puede saltarse las reglas por
olvido.
"""
from sqlalchemy import update

from models import (AJUSTE, ENTRAN, ETIQUETA_MOVIMIENTO, EXIGEN_MOTIVO, SALEN,
                    TIPOS_MOVIMIENTO, TIPOS_PERDIDA, Conteo, ConteoLinea,
                    Movimiento, Producto, ahora, db)


class ErrorInventario(Exception):
    """Algo que el usuario puede corregir: se muestra, no revienta la app."""


def registrar_movimiento(producto, usuario, tipo, cantidad, motivo=None,
                         conteo=None, permitir_negativo=False,
                         decir_existencia=True):
    """Mueve stock dejando rastro. Es el ÚNICO camino para tocar stock_actual.

    `cantidad` siempre positiva; el signo lo decide el tipo. Para AJUSTE se
    acepta negativa porque un conteo puede encontrar de más o de menos.
    """
    if tipo not in TIPOS_MOVIMIENTO:
        raise ErrorInventario("Ese tipo de movimiento no existe.")
    if usuario is None:
        # Sin esto la trazabilidad es decorativa: un movimiento sin dueño
        # convierte "faltan 12 piezas" en un dato muerto.
        raise ErrorInventario("Todo movimiento necesita un usuario.")
    if cantidad == 0:
        raise ErrorInventario("La cantidad no puede ser cero.")
    if tipo != AJUSTE and cantidad < 0:
        raise ErrorInventario("La cantidad debe ser positiva.")
    if tipo in EXIGEN_MOTIVO and not (motivo or "").strip():
        # Con la etiqueta, no la constante: al usuario se le habla en su idioma.
        raise ErrorInventario(
            f"«{ETIQUETA_MOVIMIENTO[tipo]}» necesita que expliques el motivo: "
            f"es producto perdido.")

    if tipo in ENTRAN:
        delta = abs(cantidad)
    elif tipo in SALEN:
        delta = -abs(cantidad)
    else:                       # AJUSTE: la diferencia manda, con su signo
        delta = cantidad

    # AQUÍ ES DONDE SE EVITA LA CARRERA, y es lo único que la evita: se
    # intentó forzar BEGIN IMMEDIATE en basedatos.py y se descartó porque
    # pysqlite emite su propio BEGIN. Por eso el stock se mueve con un UPDATE
    # condicional y no leyendo-a-memoria-y-escribiendo: la resta la hace la
    # base sobre el valor que tiene EN ESE INSTANTE, y el WHERE impide dejarlo
    # en negativo. Si la fila no se actualiza, es que ya no alcanzaba.
    # (No apoyarse en ninguna otra garantía: no hay.)
    condiciones = [Producto.id == producto.id]
    if not permitir_negativo:
        condiciones.append(Producto.stock_actual + delta >= 0)

    resultado = db.session.execute(
        update(Producto).where(*condiciones)
        .values(stock_actual=Producto.stock_actual + delta)
        .execution_options(synchronize_session=False))

    if resultado.rowcount != 1:
        db.session.refresh(producto)
        # Durante un conteo NO se dice cuánto hay: el mensaje era otra puerta
        # para leer la existencia exacta que la pantalla acababa de tapar.
        # Misma fuga, distinta puerta.
        if decir_existencia:
            raise ErrorInventario(
                f"No puedes sacar {abs(delta)} de «{producto.nombre}»: "
                f"sólo hay {producto.stock_actual} {producto.unidad}.")
        raise ErrorInventario(
            f"No hay suficiente «{producto.nombre}» para sacar {abs(delta)}.")

    db.session.refresh(producto)
    despues = producto.stock_actual
    antes = despues - delta
    mov = Movimiento(
        producto=producto,
        usuario=usuario,
        tipo=tipo,
        cantidad=abs(cantidad),
        stock_antes=antes,
        stock_despues=despues,
        motivo=(motivo or "").strip() or None,
        # Congelado AQUÍ: el histórico se valora al costo del día del movimiento.
        costo_unitario_centavos=producto.precio_compra_centavos,
        precio_venta_centavos=producto.precio_venta_centavos,
        conteo_id=conteo.id if conteo is not None else None,
    )
    db.session.add(mov)
    return mov


# --- Conteo físico -----------------------------------------------------------

def abrir_conteo(usuario, nota=None):
    """Congela lo que el sistema CREE tener, para compararlo con el estante."""
    if Conteo.query.filter_by(cerrado_en=None).first():
        raise ErrorInventario("Ya hay un conteo abierto. Ciérralo primero.")

    c = Conteo(abierto_por=usuario, nota=(nota or "").strip() or None)
    db.session.add(c)
    db.session.flush()
    for p in Producto.query.filter_by(activo=True).order_by(Producto.nombre):
        db.session.add(ConteoLinea(
            conteo_id=c.id,
            producto_id=p.id,
            stock_sistema=p.stock_actual,
            costo_unitario_centavos=p.precio_compra_centavos,
        ))
    return c


def guardar_conteo_linea(linea, contado):
    if linea.conteo.cerrado:
        raise ErrorInventario("Ese conteo ya está cerrado.")
    if contado is not None and contado < 0:
        raise ErrorInventario("No se puede contar en negativo.")
    linea.contado = contado
    return linea


def cerrar_conteo(conteo, usuario):
    """Ajusta el stock a la realidad DEJANDO el faltante registrado.

    Cada diferencia genera un movimiento de tipo `ajuste_conteo` firmado con
    quién cerró y cuándo. Por eso al día siguiente todo cuadra Y sigue constando
    que faltaron X pesos: corregir el número sin dejar rastro es justo el
    agujero por el que se va el dinero.
    """
    if conteo.cerrado:
        raise ErrorInventario("Ese conteo ya estaba cerrado.")

    sin_contar = [l for l in conteo.lineas if l.contado is None]
    if sin_contar:
        raise ErrorInventario(
            f"Faltan {len(sin_contar)} productos por contar.")

    # Primero se congela la foto DEL CIERRE, que es contra la que se compara.
    # Un movimiento registrado mientras se contaba movió el estante y el
    # sistema por igual: se cancela solo y no se acusa a nadie de nada.
    for linea in conteo.lineas:
        linea.stock_al_cerrar = linea.producto.stock_actual

    ajustes = []
    for linea in conteo.lineas:
        if linea.diferencia == 0:
            continue
        signo = "sobrante" if linea.diferencia > 0 else "faltante"
        durante = linea.movido_durante_el_conteo
        nota_durante = (f", {durante:+d} registrados durante el conteo"
                        if durante else "")
        ajustes.append(registrar_movimiento(
            producto=linea.producto,
            usuario=usuario,
            tipo=AJUSTE,
            cantidad=linea.diferencia,          # con signo: puede sobrar
            motivo=f"Conteo #{conteo.id}: {signo} de {abs(linea.diferencia)} "
                   f"({linea.referencia} en sistema, {linea.contado} real"
                   f"{nota_durante})",
            conteo=conteo,
            permitir_negativo=True,
        ))

    conteo.cerrado_en = ahora()
    conteo.cerrado_por = usuario
    return ajustes


# --- Reportes (sólo para quien ve dinero) ------------------------------------

def resumen_fugas(desde=None, hasta=None):
    """Pérdida en pesos, con merma y ajuste SEPARADOS.

    La merma tiene explicación; el ajuste no. Sumarlas en un solo número
    esconde exactamente lo que se está investigando.
    """
    q = Movimiento.query.filter(Movimiento.tipo.in_(TIPOS_PERDIDA))
    if desde:
        q = q.filter(Movimiento.creado_en >= desde)
    if hasta:
        q = q.filter(Movimiento.creado_en <= hasta)

    por_tipo, por_producto, por_usuario = {}, {}, {}
    total = 0
    for m in q.all():
        if m.delta >= 0:            # un sobrante no es una fuga
            continue
        valor = m.valor_centavos
        total += valor
        por_tipo[m.tipo] = por_tipo.get(m.tipo, 0) + valor
        por_producto[m.producto.nombre] = por_producto.get(m.producto.nombre, 0) + valor
        por_usuario[m.usuario.nombre] = por_usuario.get(m.usuario.nombre, 0) + valor

    orden = lambda d: sorted(d.items(), key=lambda kv: kv[1], reverse=True)
    return {
        "total_centavos": total,
        "por_tipo": por_tipo,
        "por_producto": orden(por_producto),
        "por_usuario": orden(por_usuario),
    }


def valor_inventario_centavos():
    return sum(p.valor_inventario_centavos
               for p in Producto.query.filter_by(activo=True))


def bajo_minimo():
    return [p for p in Producto.query.filter_by(activo=True).order_by(Producto.nombre)
            if p.stock_bajo]


def movimientos_de(usuario_id=None, tipo=None, desde=None, hasta=None, limite=200):
    """Historial filtrable. El orden importa: lo último, primero."""
    q = Movimiento.query
    if usuario_id:
        q = q.filter_by(usuario_id=usuario_id)
    if tipo:
        q = q.filter_by(tipo=tipo)
    if desde:
        q = q.filter(Movimiento.creado_en >= desde)
    if hasta:
        q = q.filter(Movimiento.creado_en <= hasta)
    return q.order_by(Movimiento.creado_en.desc()).limit(limite).all()
