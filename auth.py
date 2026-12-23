"""Login con roles. Solo Ramiro y sus barberos entran aquí.

El cliente que reserva NO pasa por acá: reserva con nombre + WhatsApp.

LO QUE EL CELULAR LE HACE A LO QUE SE ESCRIBE. En barberia-qr el cliente falló
CUATRO veces seguidas desde su celular con la contraseña correcta, y tardó diez
horas en decirlo. iOS y Android capitalizan la primera letra de un campo de
texto normal: teclea `admin`, llega `Admin`. Desde computadora entraba todo el
mundo y desde el celular nadie. El campo de contraseña se salvaba porque
`type="password"` no se autocapitaliza.

De ahí salen las tres reglas de este archivo:

  1. El `autocapitalize="none"` de la plantilla es CORTESÍA DE LA VISTA. La
     frontera de verdad es el servidor: el usuario se compara sin distinguir
     mayúsculas y sin espacios de sobra.
  2. La contraseña NO se normaliza — ahí la tolerancia debilita. Lo único que
     se perdona es un espacio o un salto colgando de haberla pegado de
     WhatsApp, y sólo DESPUÉS de probarla tal cual.
  3. Cada intento fallido se registra. Nadie reporta "me capitalizó la primera
     letra"; reportan "no sirve", si es que lo reportan.
"""
from functools import wraps

from urllib.parse import urlparse

from flask import (Blueprint, current_app, flash, redirect, render_template,
                   request, session, url_for)

from models import Usuario, db

bp = Blueprint("auth", __name__)


def usuario_actual():
    uid = session.get("usuario_id")
    if uid is None:
        return None
    return db.session.get(Usuario, uid)


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if usuario_actual() is None:
            flash("Inicia sesión para continuar.", "error")
            return redirect(url_for("auth.login", next=request.path))
        return f(*args, **kwargs)

    return wrapper


def solo_dueno(f):
    """Reportes y fugas: eso lo ve Ramiro, no los barberos."""

    @wraps(f)
    def wrapper(*args, **kwargs):
        u = usuario_actual()
        if u is None:
            return redirect(url_for("auth.login", next=request.path))
        if not u.es_dueno:
            flash("Esa sección es solo para el dueño.", "error")
            return redirect(url_for("panel.inicio"))
        return f(*args, **kwargs)

    return wrapper


@bp.route("/entrar", methods=["GET", "POST"])
def login():
    if usuario_actual() is not None:
        return redirect(url_for("panel.inicio"))

    if request.method == "POST":
        nombre_usuario = (request.form.get("usuario") or "").strip().lower()
        password = request.form.get("password") or ""
        u = Usuario.query.filter_by(usuario=nombre_usuario).first()

        if u is None or not _clave_correcta(u, password):
            _registrar_fallo(nombre_usuario, "usuario o contraseña")
            flash("Usuario o contraseña incorrectos.", "error")
        elif not u.activo:
            _registrar_fallo(nombre_usuario, "cuenta dada de baja")
            flash("Esa cuenta está desactivada.", "error")
        else:
            session.clear()
            session["usuario_id"] = u.id
            session.permanent = True
            return redirect(destino_seguro(request.args.get("next")))

    return render_template("login.html")


def destino_seguro(destino):
    """A dónde mandar tras entrar. NUNCA fuera de este sitio.

    Sin esto, `/entrar?next=https://sitio-malo.com` es una redirección abierta:
    se manda ese enlace por WhatsApp, Ramiro ve el dominio bueno, mete su
    contraseña de verdad y acaba en la página del atacante ya "dentro". El
    enlace es legítimo, el candado es legítimo — y por eso funciona.

    Sólo se aceptan rutas de este sitio, y ni siquiera cualquier cosa que
    empiece con `/`: `//sitio-malo.com` también empieza con `/` y el navegador
    la lee como otro dominio.
    """
    por_defecto = url_for("panel.inicio")
    if not destino:
        return por_defecto

    # La contrabarra ANTES que nada: `urlparse("/\\evil.com")` no ve dominio
    # ninguno y lo daba por bueno, pero el navegador normaliza `\` a `/` y lo
    # lee como `//evil.com`, o sea otro sitio. La guarda estaba abierta por
    # ahí desde que se escribió.
    if "\\" in destino:
        return por_defecto

    partes = urlparse(destino)
    if partes.scheme or partes.netloc:      # trae dominio: fuera
        return por_defecto
    if not destino.startswith("/") or destino.startswith("//"):
        return por_defecto
    return destino


def _clave_correcta(usuario, enviada):
    """Tal cual primero. Sólo si falla, se reintenta sin espacios colgando.

    El orden importa: si alguien eligió una contraseña que de verdad termina en
    espacio, la suya sigue siendo la buena. Lo que se rescata es el caso real
    —copiar la contraseña de un mensaje de WhatsApp arrastra un espacio o un
    salto de línea— sin abrir la puerta a nada más. Recortar el borde no
    adivina la contraseña de nadie.
    """
    if usuario.check_password(enviada):
        return True
    recortada = enviada.strip()
    return recortada != enviada and usuario.check_password(recortada)


def _registrar_fallo(nombre_usuario, motivo):
    """Deja el intento en el journal del servicio.

    Sin esto, la única forma de enterarse de que alguien no puede entrar es que
    lo diga — y la vez pasada tardó diez horas.

    Va la IP, pero OJO al leerla: las IPs mexicanas rotan entre datos móviles y
    wifi, y en el log de nginx se mezclan los demás proyectos del servidor. La
    IP dice QUÉ pasó, no QUIÉN lo hizo.
    """
    current_app.logger.warning(
        "LOGIN FALLIDO usuario=%r motivo=%s ip=%s agente=%.80s",
        nombre_usuario, motivo,
        request.headers.get("X-Forwarded-For", request.remote_addr),
        request.headers.get("User-Agent", "?"))


@bp.route("/salir", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
