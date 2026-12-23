"""Modelos de sistema-barberia.

Regla de oro del proyecto: **todo movimiento de producto guarda QUIÉN y CUÁNDO**.
Nada se borra; una corrección es otro movimiento que también deja rastro.
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()

TZ = ZoneInfo("America/Mexico_City")


def ahora():
    """AUDITORÍA: instante en UTC (naive). Para `creado_en` y compañía.

    El historial se guarda en UTC porque un movimiento ocurre en un INSTANTE, y
    ese instante no debe moverse si algún día cambia el huso o el horario de
    verano. Se convierte a hora de Guadalajara sólo al mostrarlo (`a_local`).
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def ahora_local():
    """AGENDA: hora de pared en Guadalajara (naive).

    Las citas NO son instantes abstractos: son "el sábado a las 3". Ramiro, el
    barbero y el cliente piensan en el reloj de la pared, y el horario de la
    barbería está escrito en ese mismo reloj ("abre 10:00"). Guardar las citas
    en UTC obligaría a convertir en cada comparación y bastaría con olvidarlo
    una vez para desfasar la agenda seis horas.

    Por eso conviven los dos relojes, a propósito y separados:
      - `creado_en`, `cerrado_en`… -> UTC, vía `ahora()`
      - `Cita.inicio/fin`, `Bloqueo.inicio/fin` -> local, vía `ahora_local()`
    """
    return datetime.now(TZ).replace(tzinfo=None)


def medianoche_utc():
    """El instante UTC en que empezó HOY en Guadalajara.

    Los cobros se sellan con `ahora()` (UTC) pero el día del negocio es el del
    reloj de la pared. Calcular la frontera con `ahora()` corría el "día" de
    18:00 de ayer a 18:00 de hoy: a las seis de la tarde —dos horas antes de
    cerrar, justo cuando Ramiro hace el corte— la cifra se reiniciaba a cero y
    la de la mañana se perdía de vista.
    """
    inicio_local = ahora_local().replace(hour=0, minute=0, second=0,
                                         microsecond=0)
    return inicio_local.replace(tzinfo=TZ).astimezone(timezone.utc).replace(
        tzinfo=None)


def a_local(dt):
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc).astimezone(TZ)


# --- Roles -------------------------------------------------------------------
# dios   -> Admin. Da de alta y baja negocios y dueños, entra a todo.
# dueno  -> Ramiro. Manda en SU barbería: equipo, servicios, fotos, dinero.
# barbero-> empleado. Registra y cuenta; NO ve dinero ni reportes de fugas.
ROL_DIOS = "dios"
ROL_DUENO = "dueno"
ROL_BARBERO = "barbero"

ROLES = (ROL_DIOS, ROL_DUENO, ROL_BARBERO)
ETIQUETA_ROL = {ROL_DIOS: "Superadmin", ROL_DUENO: "Dueño", ROL_BARBERO: "Barbero"}

# --- Tipos de movimiento de inventario ---------------------------------------
# Tipificar es lo que permite responder "¿por dónde se me va?" en vez de sólo
# "¿cuánto tengo?". Un sistema de entrada/salida NO puede localizar la fuga.
COMPRA = "compra"              # entra: resurtido del proveedor
DEVOLUCION = "devolucion"      # entra: el cliente regresó el producto
VENTA = "venta"                # sale: se cobró
CONSUMO = "consumo"            # sale: se usó en un servicio (no se cobró aparte)
MERMA = "merma"                # sale: se perdió, CON explicación
AJUSTE = "ajuste_conteo"       # ±: lo que el conteo físico destapó, SIN explicación

TIPOS_MOVIMIENTO = (COMPRA, DEVOLUCION, VENTA, CONSUMO, MERMA, AJUSTE)
ENTRAN = (COMPRA, DEVOLUCION)
SALEN = (VENTA, CONSUMO, MERMA)

# MERMA y AJUSTE son las dos únicas que son PÉRDIDA, y se reportan SEPARADAS:
# la merma tiene explicación, el ajuste no. Mezclarlas esconde lo que se busca.
TIPOS_PERDIDA = (MERMA, AJUSTE)

# --- Estados de una cita ----------------------------------------------------
# El ciclo real de una barbería: se aparta, llega (o no), y se cobra. Sin el
# paso de COBRAR, el dinero de los servicios —que es de donde vive el negocio—
# no entra a ningún lado y el corte de caja sólo cuenta las pomadas.
CITA_CONFIRMADA = "confirmada"
CITA_ATENDIDA = "atendida"        # vino y pagó: ESTO es lo que entra a caja
CITA_NO_LLEGO = "no_llego"        # apartó y no vino: hueco perdido, dato del negocio
CITA_CANCELADA = "cancelada"

ESTADOS_CITA = (CITA_CONFIRMADA, CITA_ATENDIDA, CITA_NO_LLEGO, CITA_CANCELADA)
ETIQUETA_CITA = {
    CITA_CONFIRMADA: "Confirmada",
    CITA_ATENDIDA: "Cobrada",
    CITA_NO_LLEGO: "No llegó",
    CITA_CANCELADA: "Cancelada",
}
# Las que siguen apartando el hueco en la agenda.
ESTADOS_VIVOS = (CITA_CONFIRMADA, CITA_ATENDIDA)

EFECTIVO = "efectivo"
TARJETA = "tarjeta"
TRANSFERENCIA = "transferencia"
METODOS_PAGO = (EFECTIVO, TARJETA, TRANSFERENCIA)
ETIQUETA_PAGO = {EFECTIVO: "Efectivo", TARJETA: "Tarjeta",
                 TRANSFERENCIA: "Transferencia"}

# Los que un barbero puede registrar a mano. La compra la captura el dueño
# (es dinero saliendo) y el ajuste sólo lo genera cerrar un conteo.
TIPOS_MANUALES_BARBERO = (VENTA, CONSUMO, MERMA, DEVOLUCION)

ETIQUETA_MOVIMIENTO = {
    COMPRA: "Compra",
    DEVOLUCION: "Devolución",
    VENTA: "Venta",
    CONSUMO: "Consumo en servicio",
    MERMA: "Merma",
    AJUSTE: "Ajuste por conteo",
}

# Motivo obligatorio: si se perdió producto, alguien tiene que escribir por qué.
EXIGEN_MOTIVO = (MERMA, AJUSTE)


class Usuario(db.Model):
    """Ramiro (dueño) y sus barberos. El cliente que reserva NO es un Usuario."""

    __tablename__ = "usuarios"

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(80), nullable=False)
    usuario = db.Column(db.String(40), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    rol = db.Column(db.String(20), nullable=False, default=ROL_BARBERO)
    puesto = db.Column(db.String(60), default="Peluquero-barbero")
    telefono = db.Column(db.String(30))
    activo = db.Column(db.Boolean, nullable=False, default=True)
    creado_en = db.Column(db.DateTime, nullable=False, default=ahora)

    movimientos = db.relationship("Movimiento", back_populates="usuario")

    def set_password(self, plano):
        self.password_hash = generate_password_hash(plano)

    def check_password(self, plano):
        return check_password_hash(self.password_hash, plano)

    @property
    def es_dios(self):
        return self.rol == ROL_DIOS

    @property
    def es_dueno(self):
        """Manda en la barbería. 'dios' también, por estar encima."""
        return self.rol in (ROL_DUENO, ROL_DIOS)

    @property
    def ve_dinero(self):
        """Reportes de fugas y valor del almacén.

        El barbero NO. Si quien puede estar fugándose ve el reporte de fugas,
        sabe exactamente cuánto puede tomar sin que se note.
        """
        return self.es_dueno

    @property
    def etiqueta_rol(self):
        return ETIQUETA_ROL.get(self.rol, self.rol)

    @property
    def iniciales(self):
        partes = self.nombre.split()
        return "".join(p[0] for p in partes[:2]).upper()

    def __repr__(self):
        return f"<Usuario {self.usuario} ({self.rol})>"


class Servicio(db.Model):
    """Corte, barba, mascarilla... con precio y duración como en la agenda de referencia."""

    __tablename__ = "servicios"

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)
    descripcion = db.Column(db.Text)
    categoria = db.Column(db.String(60), default="General")
    duracion_min = db.Column(db.Integer, nullable=False, default=60)
    precio_centavos = db.Column(db.Integer, nullable=False, default=0)
    solo_hombres = db.Column(db.Boolean, nullable=False, default=True)
    foto = db.Column(db.String(80))
    orden = db.Column(db.Integer, nullable=False, default=0)
    activo = db.Column(db.Boolean, nullable=False, default=True)
    creado_en = db.Column(db.DateTime, nullable=False, default=ahora)

    @property
    def duracion_texto(self):
        """'1 h', '30 min', '1 h 30 min' — igual que la agenda de referencia."""
        horas, minutos = divmod(self.duracion_min, 60)
        partes = []
        if horas:
            partes.append(f"{horas} h")
        if minutos:
            partes.append(f"{minutos} min")
        return " ".join(partes) or "0 min"

    @property
    def meta_texto(self):
        if self.solo_hombres:
            return f"{self.duracion_texto} · Solo hombres"
        return self.duracion_texto

    def __repr__(self):
        return f"<Servicio {self.nombre}>"


class Producto(db.Model):
    """Lo que se inventaría: pomadas, shampoos, navajas, etc."""

    __tablename__ = "productos"

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)
    categoria = db.Column(db.String(60), default="General")
    unidad = db.Column(db.String(20), default="pieza")
    stock_actual = db.Column(db.Integer, nullable=False, default=0)
    stock_minimo = db.Column(db.Integer, nullable=False, default=0)
    precio_compra_centavos = db.Column(db.Integer, nullable=False, default=0)
    precio_venta_centavos = db.Column(db.Integer, nullable=False, default=0)
    foto = db.Column(db.String(80))
    activo = db.Column(db.Boolean, nullable=False, default=True)
    creado_en = db.Column(db.DateTime, nullable=False, default=ahora)

    movimientos = db.relationship(
        "Movimiento", back_populates="producto", order_by="Movimiento.creado_en.desc()"
    )

    @property
    def stock_bajo(self):
        return self.stock_actual <= self.stock_minimo

    @property
    def valor_inventario_centavos(self):
        return self.stock_actual * self.precio_compra_centavos

    def __repr__(self):
        return f"<Producto {self.nombre} stock={self.stock_actual}>"


class Movimiento(db.Model):
    """EL CORAZÓN DEL PROYECTO.

    Cada fila responde: qué producto, cuánto, en qué sentido, POR QUIÉN y CUÁNDO.
    Guardamos además el stock antes y después: así una discrepancia se ve sola,
    aunque alguien edite el producto por otro lado.
    """

    __tablename__ = "movimientos"

    id = db.Column(db.Integer, primary_key=True)
    producto_id = db.Column(db.Integer, db.ForeignKey("productos.id"), nullable=False, index=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"), nullable=False, index=True)
    tipo = db.Column(db.String(20), nullable=False)
    cantidad = db.Column(db.Integer, nullable=False)          # magnitud, siempre positiva
    stock_antes = db.Column(db.Integer, nullable=False)
    stock_despues = db.Column(db.Integer, nullable=False)
    motivo = db.Column(db.Text)                                # obligatorio en merma y ajuste
    costo_unitario_centavos = db.Column(db.Integer, default=0)
    # También se congela el PRECIO DE VENTA: sin él no se puede decir cuánto
    # entró de dinero, sólo cuánto costó. Y si mañana Ramiro sube el precio,
    # lo vendido ayer se vendió al de ayer.
    precio_venta_centavos = db.Column(db.Integer, default=0)
    creado_en = db.Column(db.DateTime, nullable=False, default=ahora, index=True)

    producto = db.relationship("Producto", back_populates="movimientos")
    usuario = db.relationship("Usuario", back_populates="movimientos")

    conteo_id = db.Column(db.Integer, db.ForeignKey("conteos.id"), index=True)

    @property
    def delta(self):
        """Cuánto se movió el stock, con signo. Negativo = salió."""
        return self.stock_despues - self.stock_antes

    @property
    def es_perdida(self):
        return self.tipo in TIPOS_PERDIDA

    @property
    def valor_centavos(self):
        """Lo que valió el movimiento AL COSTO DEL DÍA.

        El costo se congela en cada movimiento: si mañana sube el proveedor,
        lo que se perdió en marzo se perdió al costo de marzo. Valorar el
        histórico con el precio de hoy inventa cifras.
        """
        return abs(self.delta) * (self.costo_unitario_centavos or 0)

    @property
    def ingreso_centavos(self):
        """Lo que entró por este movimiento. Sólo las ventas ingresan dinero."""
        if self.tipo != VENTA:
            return 0
        return abs(self.delta) * (self.precio_venta_centavos or 0)

    @property
    def etiqueta(self):
        return ETIQUETA_MOVIMIENTO.get(self.tipo, self.tipo)

    def __repr__(self):
        return f"<Movimiento {self.tipo} {self.cantidad} por {self.usuario_id}>"


class Cliente(db.Model):
    """Quien reserva. NO es del staff: va aparte, con contraseña OPCIONAL.

    Las dos formas que pidió Admin conviven en la misma tabla:
      - rápida  : nombre + WhatsApp, sin contraseña (password_hash = None)
      - con cuenta: como la agenda de referencia, para ver y cancelar sus citas

    Quien reservó rápido puede crear su cuenta después sobre el MISMO registro
    (`registrar_cuenta`) y conserva su historial: no se le duplica el cliente.
    El teléfono es la llave — si el mismo número vuelve, lo reconocemos.
    """

    __tablename__ = "clientes"

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)
    telefono = db.Column(db.String(30), index=True)
    email = db.Column(db.String(120), index=True)
    password_hash = db.Column(db.String(255))       # None = reservó sin cuenta
    notas = db.Column(db.Text)
    creado_en = db.Column(db.DateTime, nullable=False, default=ahora)

    citas = db.relationship("Cita", back_populates="cliente")

    @property
    def tiene_cuenta(self):
        return bool(self.password_hash)

    def registrar_cuenta(self, plano):
        self.password_hash = generate_password_hash(plano)

    def check_password(self, plano):
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, plano)

    def __repr__(self):
        return f"<Cliente {self.nombre}>"


class Cita(db.Model):
    """Reserva. El barbero puede ser None = 'Cualquier profesional'."""

    __tablename__ = "citas"

    id = db.Column(db.Integer, primary_key=True)
    cliente_id = db.Column(db.Integer, db.ForeignKey("clientes.id"), nullable=False)
    barbero_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"), index=True)
    inicio = db.Column(db.DateTime, nullable=False, index=True)
    fin = db.Column(db.DateTime, nullable=False)
    estado = db.Column(db.String(20), nullable=False, default=CITA_CONFIRMADA)
    total_centavos = db.Column(db.Integer, nullable=False, default=0)
    notas = db.Column(db.Text)
    creado_en = db.Column(db.DateTime, nullable=False, default=ahora)

    # --- El cobro. Sin esto el dinero de los servicios no existe para la app.
    # Se guarda lo que SE COBRÓ, no lo que costaba: si Ramiro hace descuento a
    # un conocido, el corte de caja tiene que cuadrar con lo que hay en la
    # caja, no con la lista de precios.
    cobrado_centavos = db.Column(db.Integer)
    metodo_pago = db.Column(db.String(20))
    cobrado_por_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"))
    cobrado_en = db.Column(db.DateTime)          # UTC, es un instante de auditoría
    sin_cita = db.Column(db.Boolean, nullable=False, default=False)

    cliente = db.relationship("Cliente", back_populates="citas")
    barbero = db.relationship("Usuario", foreign_keys=[barbero_id])
    cobrado_por = db.relationship("Usuario", foreign_keys=[cobrado_por_id])
    servicios = db.relationship("CitaServicio", back_populates="cita", cascade="all, delete-orphan")

    @property
    def cobrada(self):
        return self.estado == CITA_ATENDIDA

    @property
    def viva(self):
        """¿Sigue apartando el hueco? Una cancelada o un no-llegó, no."""
        return self.estado in ESTADOS_VIVOS

    @property
    def etiqueta_estado(self):
        return ETIQUETA_CITA.get(self.estado, self.estado)

    @property
    def etiqueta_pago(self):
        return ETIQUETA_PAGO.get(self.metodo_pago, self.metodo_pago or "")

    @property
    def descuento_centavos(self):
        """Diferencia entre lo que costaba y lo que se cobró. Nunca negativa."""
        if self.cobrado_centavos is None:
            return 0
        return max(0, self.total_centavos - self.cobrado_centavos)

    @property
    def nombres_servicios(self):
        return " + ".join(cs.servicio.nombre for cs in self.servicios)

    def __repr__(self):
        return f"<Cita #{self.id} {self.inicio} {self.estado}>"


# Dos clientes confirmando el mismo hueco pasaban los dos la comprobación y
# los dos guardaban: `reservas.guardar` es leer-y-escribir, como lo era el
# inventario antes de arreglarlo. La base lo impide de raíz.
db.Index("ix_cita_hueco_unico", Cita.barbero_id, Cita.inicio,
         unique=True,
         sqlite_where=db.and_(Cita.estado.in_(("confirmada", "atendida")),
                              Cita.sin_cita.is_(False)))


class CitaServicio(db.Model):
    """Precio y duración congelados al momento de reservar."""

    __tablename__ = "cita_servicios"

    id = db.Column(db.Integer, primary_key=True)
    cita_id = db.Column(db.Integer, db.ForeignKey("citas.id"), nullable=False)
    servicio_id = db.Column(db.Integer, db.ForeignKey("servicios.id"), nullable=False)
    precio_centavos = db.Column(db.Integer, nullable=False, default=0)
    duracion_min = db.Column(db.Integer, nullable=False, default=60)

    cita = db.relationship("Cita", back_populates="servicios")
    servicio = db.relationship("Servicio")


class Conteo(db.Model):
    """Conteo físico: cuentas lo que HAY de verdad contra lo que dice el sistema.

    Es lo que destapa la fuga. Un inventario que sólo suma y resta siempre
    cuadra consigo mismo — por eso a Ramiro todo le cuadraba mientras se le
    iba el dinero. La verdad no está en la base, está en el estante.

    Al cerrarlo NO se borra la evidencia: ajusta el stock a la realidad Y deja
    cada faltante registrado con nombre y fecha. Un sistema que sólo "corrige
    el número" hace que al día siguiente todo cuadre y nadie sepa que faltaron
    12 mil pesos.
    """

    __tablename__ = "conteos"

    id = db.Column(db.Integer, primary_key=True)
    abierto_por_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"), nullable=False)
    cerrado_por_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"))
    abierto_en = db.Column(db.DateTime, nullable=False, default=ahora, index=True)
    cerrado_en = db.Column(db.DateTime)
    nota = db.Column(db.Text)

    abierto_por = db.relationship("Usuario", foreign_keys=[abierto_por_id])
    cerrado_por = db.relationship("Usuario", foreign_keys=[cerrado_por_id])
    lineas = db.relationship("ConteoLinea", back_populates="conteo",
                             cascade="all, delete-orphan")

    @property
    def cerrado(self):
        return self.cerrado_en is not None

    @property
    def faltante_centavos(self):
        """Lo que falta, EN PESOS. 'Faltan 8 shampoos' no alarma; '$2,400' sí."""
        return sum(l.faltante_centavos for l in self.lineas)

    @property
    def lineas_con_faltante(self):
        """Ordenadas por lo que más duele: no sólo el total, qué se fuga más."""
        return sorted([l for l in self.lineas if l.diferencia < 0],
                      key=lambda l: l.faltante_centavos, reverse=True)

    def __repr__(self):
        return f"<Conteo #{self.id} {'cerrado' if self.cerrado else 'abierto'}>"


class ConteoLinea(db.Model):
    """Un producto dentro de un conteo: qué decía el sistema vs. qué había.

    POR QUÉ HAY DOS FOTOS DEL SISTEMA Y NO UNA. Contar el almacén tarda; la
    barbería no cierra mientras tanto. Si Ramiro abre el conteo a las 7, Memo
    vende una pomada a las 7:10 —registrada, con su nombre, todo bien— y Ramiro
    cierra a las 7:25, comparar contra la foto de las 7 acusa a Memo de una
    fuga que no existe. Su venta contaría dos veces: como venta y como faltante.
    Justo al revés de lo que esta app promete.

    Por eso la diferencia se calcula contra lo que el sistema dice AL CERRAR.
    Un movimiento registrado durante el conteo mueve el estante y el sistema
    por igual, así que se cancela solo. Lo que NO se registró sigue saltando,
    que es lo que se busca.

    `stock_sistema` (al abrir) se conserva para poder enseñar qué se movió
    mientras se contaba.
    """

    __tablename__ = "conteo_lineas"

    id = db.Column(db.Integer, primary_key=True)
    conteo_id = db.Column(db.Integer, db.ForeignKey("conteos.id"), nullable=False)
    producto_id = db.Column(db.Integer, db.ForeignKey("productos.id"), nullable=False)
    stock_sistema = db.Column(db.Integer, nullable=False, default=0)   # al ABRIR
    stock_al_cerrar = db.Column(db.Integer)                            # al CERRAR
    contado = db.Column(db.Integer)                  # None = todavía no se cuenta
    costo_unitario_centavos = db.Column(db.Integer, nullable=False, default=0)

    conteo = db.relationship("Conteo", back_populates="lineas")
    producto = db.relationship("Producto")

    @property
    def referencia(self):
        """Contra qué se compara la cuenta.

        Cerrado: la foto del cierre. Abierto: lo que el sistema dice ahora.

        El caso raro del medio: un conteo cerrado ANTES de que existiera
        `stock_al_cerrar`. Ahí se usa la foto de apertura, que es contra lo
        que se calculó en su día — un reporte viejo no puede cambiar de
        número porque se actualizó el programa.
        """
        if self.stock_al_cerrar is not None:
            return self.stock_al_cerrar
        if self.conteo.cerrado:
            return self.stock_sistema
        return self.producto.stock_actual

    @property
    def movido_durante_el_conteo(self):
        """Lo que se registró entre abrir y cerrar. Cero es lo normal."""
        return self.referencia - self.stock_sistema

    @property
    def diferencia(self):
        """Negativa = falta producto. Cero mientras no se haya contado."""
        if self.contado is None:
            return 0
        return self.contado - self.referencia

    @property
    def faltante_centavos(self):
        d = self.diferencia
        return -d * self.costo_unitario_centavos if d < 0 else 0


# --- Configuración editable del negocio --------------------------------------

class Ajustes(db.Model):
    """Los datos del negocio viven en la BASE, no en el código.

    Ramiro los edita desde el panel sin que nadie toque un archivo — y el día
    que esto se le venda a otra barbería, se entrega en blanco y el dueño la
    carga. Es una sola fila (id=1).
    """

    __tablename__ = "ajustes"

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False, default="Mi barbería")
    eslogan = db.Column(db.String(200), default="")
    zona = db.Column(db.String(120), default="")
    direccion = db.Column(db.String(200), default="")
    telefono = db.Column(db.String(30), default="")
    whatsapp = db.Column(db.String(30), default="")
    logo = db.Column(db.String(80))
    portada = db.Column(db.String(80))
    rating = db.Column(db.String(10), default="")
    resenas = db.Column(db.Integer, default=0)
    paso_agenda_min = db.Column(db.Integer, nullable=False, default=15)
    actualizado_en = db.Column(db.DateTime, nullable=False, default=ahora, onupdate=ahora)

    @property
    def iniciales(self):
        """'Barbería Demo' -> 'FP'.

        Mientras no haya logo, esto es lo que se ve. Las iniciales de las
        palabras se leen como una marca; los dos primeros caracteres ('FR')
        se leen como un error.
        """
        palabras = [p for p in (self.nombre or "").split() if p[:1].isalpha()]
        if not palabras:
            return "??"
        return "".join(p[0] for p in palabras[:2]).upper()

    @staticmethod
    def obtener():
        a = db.session.get(Ajustes, 1)
        if a is None:
            a = Ajustes(id=1)
            db.session.add(a)
            db.session.commit()
        return a


DIAS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")


class Horario(db.Model):
    """Cuándo abre la barbería. Una fila por día (0 = lunes)."""

    __tablename__ = "horarios"

    id = db.Column(db.Integer, primary_key=True)
    dia = db.Column(db.Integer, nullable=False, unique=True)   # 0..6
    abre = db.Column(db.String(5), default="10:00")
    cierra = db.Column(db.String(5), default="20:00")
    descanso_inicio = db.Column(db.String(5), default="")
    descanso_fin = db.Column(db.String(5), default="")
    cerrado = db.Column(db.Boolean, nullable=False, default=False)

    @property
    def nombre_dia(self):
        return DIAS[self.dia]

    @staticmethod
    def a_minutos(hhmm):
        """'14:30' -> 870. None si viene vacío o mal escrito.

        Vive aquí porque el formato es de este modelo: antes se leía de dos
        formas distintas en dos archivos —strptime en un lado, rebanadas de
        texto en el otro— y la segunda se tragaba «1430» sin quejarse.
        """
        try:
            horas, minutos = str(hhmm).split(":")
            h, m = int(horas), int(minutos)
        except (ValueError, AttributeError):
            return None
        if not (0 <= h <= 23 and 0 <= m <= 59):
            return None
        return h * 60 + m

    @property
    def tramos_en_minutos(self):
        """Los tramos en que se atiende ese día, como (desde, hasta) en minutos.

        El descanso parte la jornada en dos. Si el descanso queda fuera del
        horario se ignora, en vez de devolver tramos invertidos.
        """
        if self.cerrado:
            return []
        abre = Horario.a_minutos(self.abre)
        cierra = Horario.a_minutos(self.cierra)
        if abre is None or cierra is None or cierra <= abre:
            return []

        di = Horario.a_minutos(self.descanso_inicio)
        df = Horario.a_minutos(self.descanso_fin)
        if di is not None and df is not None and abre < di < df < cierra:
            return [(abre, di), (df, cierra)]
        return [(abre, cierra)]

    @property
    def tramo_mas_largo_min(self):
        """El servicio más largo que cabe ese día."""
        return max((f - i for i, f in self.tramos_en_minutos), default=0)


class Bloqueo(db.Model):
    """Tiempo que NO se puede reservar: vacaciones, junta, hueco personal.

    Si `barbero_id` es None bloquea a toda la barbería; si trae barbero,
    sólo a ese.
    """

    __tablename__ = "bloqueos"

    id = db.Column(db.Integer, primary_key=True)
    barbero_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"), index=True)
    inicio = db.Column(db.DateTime, nullable=False, index=True)
    fin = db.Column(db.DateTime, nullable=False)
    motivo = db.Column(db.String(200), default="")
    creado_por_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"))
    creado_en = db.Column(db.DateTime, nullable=False, default=ahora)

    barbero = db.relationship("Usuario", foreign_keys=[barbero_id])
    creado_por = db.relationship("Usuario", foreign_keys=[creado_por_id])


class Foto(db.Model):
    """Galería del negocio: los trabajos que se enseñan."""

    __tablename__ = "fotos"

    id = db.Column(db.Integer, primary_key=True)
    archivo = db.Column(db.String(80), nullable=False)
    titulo = db.Column(db.String(120), default="")
    orden = db.Column(db.Integer, nullable=False, default=0)
    subida_por_id = db.Column(db.Integer, db.ForeignKey("usuarios.id"))
    creado_en = db.Column(db.DateTime, nullable=False, default=ahora)

    subida_por = db.relationship("Usuario")
