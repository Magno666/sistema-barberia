"""El dinero: cobrar una cita y el corte de caja completo.

POR QUÉ ESTO ES EL CENTRO DEL NEGOCIO. Una barbería vive de los servicios, no
de las pomadas. Sin este módulo el corte de caja sólo contaba producto vendido:
Ramiro hacía veinte cortes de $250 y la app le enseñaba lo que había vendido de
cera. Bonito y sin ninguna utilidad.

Se guarda lo que SE COBRÓ, no lo que costaba. Si Ramiro le hace precio a un
conocido, el corte tiene que cuadrar con lo que hay en la caja, no con la lista.
La diferencia queda registrada como descuento, que también es un dato: los
descuentos son otra vía por la que se va el dinero sin que nadie lo note.
"""
from datetime import timedelta

from models import (CITA_ATENDIDA, CITA_CANCELADA, CITA_NO_LLEGO, ESTADOS_VIVOS,
                    METODOS_PAGO, ROL_BARBERO, VENTA, Cita, CitaServicio,
                    Cliente, Movimiento, Servicio, Usuario, ahora, ahora_local,
                    db)


class ErrorCaja(Exception):
    """Algo que el usuario puede corregir: se muestra, no revienta."""


def cobrar(cita, usuario, cobrado_centavos=None, metodo_pago="efectivo",
           nota=None):
    """Marca la cita como atendida y registra el cobro.

    Deja QUIÉN cobró y CUÁNDO, igual que un movimiento de inventario: es el
    mismo principio de trazabilidad aplicado al dinero.
    """
    if cita.estado == CITA_ATENDIDA:
        raise ErrorCaja("Esa cita ya estaba cobrada.")
    if cita.estado == CITA_CANCELADA:
        raise ErrorCaja("Esa cita está cancelada. No se puede cobrar.")
    if cita.inicio > ahora_local():
        # La regla vivía sólo en la plantilla, y a esta pantalla se llega por
        # URL —un marcador, el historial del navegador—. Cobrar la cita del
        # martes la sellaba con la fecha de HOY: entraba al corte de hoy,
        # desaparecía de la agenda y `cancelar` ya se negaba a deshacerlo.
        raise ErrorCaja(
            f"Esa cita es del {cita.inicio.strftime('%d/%m a las %H:%M')} y "
            f"todavía no empieza. Se cobra cuando el cliente ya vino.")
    if metodo_pago not in METODOS_PAGO:
        raise ErrorCaja("Ese método de pago no existe.")

    monto = cita.total_centavos if cobrado_centavos is None else cobrado_centavos
    if monto < 0:
        raise ErrorCaja("El cobro no puede ser negativo.")
    # Cobrar de MÁS suele ser un dedazo (un cero de sobra). Se avisa en vez de
    # tragárselo: un corte de caja inflado por error es peor que uno corto.
    if monto > cita.total_centavos * 3 and cita.total_centavos > 0:
        raise ErrorCaja(
            f"¿{monto / 100:,.0f} pesos? El servicio cuesta "
            f"{cita.total_centavos / 100:,.0f}. Revisa el monto.")

    cita.estado = CITA_ATENDIDA
    cita.cobrado_centavos = monto
    cita.metodo_pago = metodo_pago
    cita.cobrado_por_id = usuario.id
    cita.cobrado_en = ahora()
    if nota:
        cita.notas = f"{cita.notas}\n{nota}" if cita.notas else nota
    return cita


def marcar_no_llego(cita, usuario):
    """Libera el hueco y deja el dato: cuántas citas se caen y de quién."""
    if cita.estado == CITA_ATENDIDA:
        raise ErrorCaja("Esa cita ya se cobró.")
    if cita.estado == CITA_CANCELADA:
        # Pisar "cancelada" con "no llegó" borraría por qué se cayó la cita, y
        # son dos cosas distintas: una la canceló el negocio, la otra la
        # plantó el cliente.
        raise ErrorCaja("Esa cita ya estaba cancelada.")
    cita.estado = CITA_NO_LLEGO
    return cita


def cancelar(cita, usuario):
    """Cancela y libera el hueco.

    NO se cancela una cita ya cobrada. Hacerlo sacaba el dinero del corte de
    caja dejando intactos `cobrado_centavos` y `cobrado_por`: dinero que entró,
    quedó firmado, y desaparecía del reporte sin rastro. Es exactamente la
    fuga que esta app existe para atrapar, abierta desde adentro.

    Si de verdad hay que deshacer un cobro, eso es una devolución y se registra
    como tal — no borrando el registro.
    """
    if cita.estado == CITA_ATENDIDA:
        # `or 0`: una cita marcada atendida ANTES de que existieran las
        # columnas de cobro las tiene en NULL, y dividir None entre 100
        # reventaba con un 500 justo al intentar protegerla.
        monto = (cita.cobrado_centavos or 0) / 100
        quien = cita.cobrado_por.nombre if cita.cobrado_por else "alguien"
        raise ErrorCaja(
            f"Esa cita ya se cobró ({monto:,.0f} MXN por {quien}). "
            f"Cancelarla sacaría ese dinero del corte sin dejar rastro.")
    if cita.estado == CITA_NO_LLEGO:
        # El espejo de la guarda de `marcar_no_llego`: pisar un plantón con una
        # cancelación borra de quién fue la falta. Son dos datos distintos y
        # ninguno de los dos puede sobrescribir al otro.
        raise ErrorCaja("Esa cita quedó marcada como que el cliente no llegó. "
                        "Cancelarla borraría ese dato.")
    cita.estado = CITA_CANCELADA
    return cita


def cobro_directo(usuario, servicios_ids, barbero_id=None, nombre_cliente=None,
                  telefono=None, cobrado_centavos=None, metodo_pago="efectivo"):
    """Alguien llegó sin cita, se le atendió y se le cobra. El caso más común.

    Una barbería vive de gente que entra sin avisar. Obligar a inventar una
    reserva antes de poder cobrar haría que nadie registre nada — y entonces el
    corte de caja vuelve a mentir.
    """
    if not servicios_ids:
        raise ErrorCaja("Elige al menos un servicio.")
    servicios = Servicio.query.filter(Servicio.id.in_(servicios_ids),
                                      Servicio.activo.is_(True)).all()
    # Se exige que estén TODOS. Quedarse con los que sobrevivieron cobraría de
    # menos sin avisar, y el corte cuadraría con un dato que nadie eligió.
    if len(servicios) != len(set(servicios_ids)):
        raise ErrorCaja("Alguno de esos servicios ya no está disponible. "
                        "Vuelve a elegirlos.")

    if barbero_id is not None:
        # Se comprueba el ROL, no sólo que esté activo: el comentario decía que
        # esto filtraba a quien no fuera barbero y no lo hacía, así que un POST
        # con el id de Ramiro o de Admin les atribuía el cobro en "cuánto
        # produjo cada quien".
        barbero = db.session.get(Usuario, barbero_id)
        if barbero is None or not barbero.activo or barbero.rol != ROL_BARBERO:
            raise ErrorCaja("Ese profesional no existe o está dado de baja.")

    cliente = None
    if telefono:
        cliente = Cliente.query.filter_by(telefono=telefono.strip()).first()
    if cliente is None:
        cliente = Cliente(nombre=(nombre_cliente or "").strip() or "Cliente de mostrador",
                          telefono=(telefono or "").strip() or None)
        db.session.add(cliente)
        db.session.flush()
    elif nombre_cliente:
        cliente.nombre = nombre_cliente.strip()

    total = sum(s.precio_centavos for s in servicios)
    duracion = sum(s.duracion_min for s in servicios)
    inicio = ahora_local()

    cita = Cita(cliente_id=cliente.id,
                barbero_id=barbero_id or usuario.id,
                inicio=inicio, fin=inicio + timedelta(minutes=duracion),
                total_centavos=total, sin_cita=True)
    db.session.add(cita)
    db.session.flush()
    for s in servicios:
        db.session.add(CitaServicio(cita_id=cita.id, servicio_id=s.id,
                                    precio_centavos=s.precio_centavos,
                                    duracion_min=s.duracion_min))
    cobrar(cita, usuario, cobrado_centavos, metodo_pago)
    return cita


# --- El corte de caja de verdad ----------------------------------------------

def corte(desde=None, hasta=None):
    """Todo lo que entró: servicios cobrados MÁS venta de producto.

    Antes esto sólo miraba los movimientos de inventario. Una barbería que hace
    veinte cortes al día veía cero.
    """
    q = Cita.query.filter(Cita.estado == CITA_ATENDIDA)
    if desde:
        q = q.filter(Cita.cobrado_en >= desde)
    if hasta:
        q = q.filter(Cita.cobrado_en <= hasta)
    citas = q.all()

    servicios_centavos = sum(c.cobrado_centavos or 0 for c in citas)
    descuentos = sum(c.descuento_centavos for c in citas)

    por_metodo, por_barbero, por_servicio = {}, {}, {}
    for c in citas:
        cobrado = c.cobrado_centavos or 0
        por_metodo[c.metodo_pago or "efectivo"] = \
            por_metodo.get(c.metodo_pago or "efectivo", 0) + cobrado
        quien = c.barbero.nombre if c.barbero else "Sin asignar"
        por_barbero[quien] = por_barbero.get(quien, 0) + cobrado
        # Se reparte LO COBRADO entre los servicios de la cita, en proporción
        # a lo que cuesta cada uno. Sumar el precio de lista aquí haría que
        # esta columna no cuadrara con el total en cuanto hubiera un descuento
        # — contradiciendo la regla del módulo: se cuenta lo cobrado.
        lista = sum(cs.precio_centavos for cs in c.servicios) or 1
        repartido = 0
        for i, cs in enumerate(c.servicios):
            nombre = cs.servicio.nombre
            if i == len(c.servicios) - 1:
                parte = cobrado - repartido        # el último se lleva el resto
            else:
                parte = cobrado * cs.precio_centavos // lista
                repartido += parte
            por_servicio[nombre] = por_servicio.get(nombre, 0) + parte

    # Producto vendido, al precio congelado en cada movimiento.
    mq = Movimiento.query.filter_by(tipo=VENTA)
    if desde:
        mq = mq.filter(Movimiento.creado_en >= desde)
    if hasta:
        mq = mq.filter(Movimiento.creado_en <= hasta)
    movimientos = mq.all()
    producto_centavos = sum(m.ingreso_centavos for m in movimientos)
    piezas = sum(abs(m.delta) for m in movimientos)
    for m in movimientos:
        quien = m.usuario.nombre
        por_barbero[quien] = por_barbero.get(quien, 0) + m.ingreso_centavos

    orden = lambda d: sorted(d.items(), key=lambda kv: kv[1], reverse=True)
    return {
        # `por_metodo` sólo sabe de citas: los movimientos de inventario no
        # guardan forma de pago. Se devuelve aparte cuánto cubre, para que la
        # pantalla no lo presente como si fuera el total —no cuadraba en cuanto
        # había una venta de producto.
        "metodo_cubre_centavos": servicios_centavos,
        "total_centavos": servicios_centavos + producto_centavos,
        "servicios_centavos": servicios_centavos,
        "producto_centavos": producto_centavos,
        "descuentos_centavos": descuentos,
        "citas_cobradas": len(citas),
        "piezas": piezas,
        "por_metodo": orden(por_metodo),
        "por_barbero": orden(por_barbero),
        "por_servicio": orden(por_servicio),
    }


def pendientes_de_cobrar(hasta=None):
    """Citas que ya pasaron y nadie cobró ni marcó.

    Es la lista con la que se cierra el día: cada una es dinero que entró a la
    barbería y no está en ningún lado, o un cliente que no llegó y nadie anotó.
    """
    limite = hasta or ahora_local()
    return (Cita.query
            .filter(Cita.estado.in_(ESTADOS_VIVOS),
                    Cita.estado != CITA_ATENDIDA,
                    Cita.fin <= limite)
            .order_by(Cita.inicio)
            .all())
