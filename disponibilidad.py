"""Qué horas están REALMENTE libres.

Adaptado de barberia-qr, que ya lo tenía resuelto, más la dimensión que aquí
hace falta: la agenda de referencia ofrece horarios POR BARBERO, y "cualquier profesional" es
la unión de todos.

Regla de oro: un hueco sólo se ofrece si el servicio COMPLETO cabe en él sin
pisar nada — ni el cierre, ni el descanso, ni otra cita, ni un bloqueo.

POR QUÉ EL SOLAPE SE COMPRUEBA DOS VECES. Aquí se calculan los huecos para
pintarlos, pero eso es una FOTO: entre que el cliente ve la lista y toca
"reservar" pueden pasar minutos, y otro pudo tomar ese hueco. Por eso
`reservas.confirmar` vuelve a comprobar antes de guardar. Ofrecer un hueco es
una sugerencia; concederlo es una decisión.
"""
from datetime import datetime, timedelta

from models import (ESTADOS_VIVOS, ROL_BARBERO, Ajustes, Bloqueo, Cita,
                    Horario, Usuario, ahora_local)

PASO_MIN_POR_DEFECTO = 15


def barberos_activos():
    return (Usuario.query.filter_by(rol=ROL_BARBERO, activo=True)
            .order_by(Usuario.id).all())


def _solapan(ini_a, fin_a, ini_b, fin_b):
    """Dos rangos chocan si uno empieza antes de que el otro termine.

    El caso límite importa: una cita que TERMINA a las 11:00 y otra que
    EMPIEZA a las 11:00 no chocan. Por eso son `<` y `>` estrictos.
    """
    return ini_a < fin_b and ini_b < fin_a


def tramos_del_dia(fecha, horario):
    """Los tramos de ese día como datetime, a partir de los del modelo.

    Quién decide qué tramos hay es `Horario`, que es de quien es el dato.
    Aquí sólo se les pone fecha.
    """
    if horario is None:
        return []
    medianoche = datetime.combine(fecha, datetime.min.time())
    return [(medianoche + timedelta(minutes=i), medianoche + timedelta(minutes=f))
            for i, f in horario.tramos_en_minutos]


def ocupado_de(fecha, barbero_id):
    """Citas y bloqueos que pisan ese día para ese barbero.

    Un bloqueo sin barbero es de toda la barbería y le aplica a todos.
    """
    dia_ini = datetime.combine(fecha, datetime.min.time())
    dia_fin = dia_ini + timedelta(days=1)

    citas = (Cita.query
             .filter(Cita.estado.in_(ESTADOS_VIVOS),
                     Cita.inicio < dia_fin, Cita.fin > dia_ini,
                     Cita.barbero_id == barbero_id)
             .all())
    bloqueos = (Bloqueo.query
                .filter(Bloqueo.inicio < dia_fin, Bloqueo.fin > dia_ini)
                .filter((Bloqueo.barbero_id == barbero_id) |
                        (Bloqueo.barbero_id.is_(None)))
                .all())
    return [(c.inicio, c.fin) for c in citas] + [(b.inicio, b.fin) for b in bloqueos]


def ocupado_de_rango(desde, hasta, barberos_ids):
    """Citas y bloqueos de VARIOS días y VARIOS barberos, en dos consultas.

    Pintar el carrusel de 30 días llamaba a `ocupado_de` una vez por día y por
    barbero: con cuatro barberos eran ~300 consultas para cargar la página
    pública más usada. Aquí se trae la ventana entera de golpe y se reparte en
    memoria.

    Devuelve {(fecha, barbero_id): [(inicio, fin), …]}.
    """
    ini = datetime.combine(desde, datetime.min.time())
    fin = datetime.combine(hasta + timedelta(days=1), datetime.min.time())

    ocupados = {}
    def apuntar(dia, bid, rango):
        ocupados.setdefault((dia, bid), []).append(rango)

    citas = (Cita.query
             .filter(Cita.estado.in_(ESTADOS_VIVOS),
                     Cita.inicio < fin, Cita.fin > ini,
                     Cita.barbero_id.in_(barberos_ids))
             .all())
    for c in citas:
        # Una cita puede cruzar la medianoche: se apunta en los dos días.
        dia = max(c.inicio.date(), desde)
        ultimo = min(c.fin.date(), hasta)
        while dia <= ultimo:
            apuntar(dia, c.barbero_id, (c.inicio, c.fin))
            dia += timedelta(days=1)

    bloqueos = (Bloqueo.query
                .filter(Bloqueo.inicio < fin, Bloqueo.fin > ini)
                .filter(Bloqueo.barbero_id.in_(barberos_ids) |
                        Bloqueo.barbero_id.is_(None))
                .all())
    for b in bloqueos:
        # Sin barbero, el bloqueo es de toda la barbería: aplica a todos.
        para = [b.barbero_id] if b.barbero_id else list(barberos_ids)
        # ACOTADO A LA VENTANA PEDIDA. Recorrer el bloqueo entero hacía que uno
        # con el año mal tecleado (9999) diera millones de vueltas por barbero
        # en la página pública, y en `date.max` el `+1 día` revienta.
        dia = max(b.inicio.date(), desde)
        ultimo = min(b.fin.date(), hasta)
        while dia <= ultimo:
            for bid in para:
                apuntar(dia, bid, (b.inicio, b.fin))
            dia += timedelta(days=1)

    return ocupados


def horas_libres_por_dia(dias, duracion_min, barbero_id=None, paso_min=None):
    """Los huecos de varios días de una vez. {fecha: ['10:00', …]}."""
    if not dias or duracion_min <= 0:
        return {}
    if paso_min is None:
        paso_min = Ajustes.obtener().paso_agenda_min or PASO_MIN_POR_DEFECTO

    candidatos = ([barbero_id] if barbero_id is not None
                  else [b.id for b in barberos_activos()])
    if not candidatos:
        return {d: [] for d in dias}

    horarios = {h.dia: h for h in Horario.query.all()}
    ocupados = ocupado_de_rango(min(dias), max(dias), candidatos)
    dur = timedelta(minutes=duracion_min)
    paso = timedelta(minutes=paso_min)
    ahora_dt = ahora_local()

    salida = {}
    for fecha in dias:
        libres = []
        for tramo_ini, tramo_fin in tramos_del_dia(fecha, horarios.get(fecha.weekday())):
            t = tramo_ini
            while t + dur <= tramo_fin:
                if t <= ahora_dt:
                    t += paso
                    continue
                if any(not any(_solapan(t, t + dur, oi, of)
                               for oi, of in ocupados.get((fecha, bid), ()))
                       for bid in candidatos):
                    libres.append(t.strftime("%H:%M"))
                t += paso
        salida[fecha] = libres
    return salida


def horas_libres(fecha, duracion_min, barbero_id=None, paso_min=None):
    """Horas 'HH:MM' a las que SÍ cabe un servicio de `duracion_min` ese día.

    Con `barbero_id=None` ("cualquier profesional") una hora se ofrece si al
    menos UN barbero activo puede tomarla — que es lo que significa la opción.
    """
    if duracion_min <= 0:
        return []
    if paso_min is None:
        # La rejilla la decide el dueño desde el panel. Si el campo existiera
        # pero no se leyera, editarlo no haría nada: peor que no tenerlo.
        paso_min = Ajustes.obtener().paso_agenda_min or PASO_MIN_POR_DEFECTO

    horario = Horario.query.filter_by(dia=fecha.weekday()).first()
    tramos = tramos_del_dia(fecha, horario)
    if not tramos:
        return []

    if barbero_id is None:
        candidatos = [b.id for b in barberos_activos()]
        if not candidatos:
            return []
    else:
        candidatos = [barbero_id]

    ocupados = {bid: ocupado_de(fecha, bid) for bid in candidatos}
    dur = timedelta(minutes=duracion_min)
    paso = timedelta(minutes=paso_min)
    # Local: `t` es hora de pared, así que el corte también tiene que serlo.
    ahora_dt = ahora_local()

    libres = []
    for tramo_ini, tramo_fin in tramos:
        t = tramo_ini
        while t + dur <= tramo_fin:
            # NO SE OFRECEN HORAS QUE YA PASARON. Sin esto, el sitio deja
            # reservar a las 9:00 de un día en el que ya son las 14:00.
            if t <= ahora_dt:
                t += paso
                continue
            if any(not any(_solapan(t, t + dur, oi, of) for oi, of in ocupados[bid])
                   for bid in candidatos):
                libres.append(t.strftime("%H:%M"))
            t += paso
    return libres


def barbero_libre_en(inicio, fin, barbero_id=None):
    """Devuelve el id de un barbero que pueda tomar ese hueco, o None.

    Es la comprobación DEFINITIVA, la que se hace justo antes de guardar.
    Con `barbero_id=None` elige al primero disponible, como el "cualquier
    profesional" de la agenda de referencia.
    """
    activos = {b.id for b in barberos_activos()}
    if barbero_id is not None and barbero_id not in activos:
        return None          # no es barbero activo: no puede tomar el hueco
    candidatos = [barbero_id] if barbero_id is not None else sorted(activos)
    for bid in candidatos:
        if not any(_solapan(inicio, fin, oi, of)
                   for oi, of in ocupado_de(inicio.date(), bid)):
            return bid
    return None


def dentro_del_horario(inicio, fin):
    """Que el hueco caiga dentro de un tramo abierto, no sólo que esté libre."""
    horario = Horario.query.filter_by(dia=inicio.date().weekday()).first()
    return any(t_ini <= inicio and fin <= t_fin
               for t_ini, t_fin in tramos_del_dia(inicio.date(), horario))
