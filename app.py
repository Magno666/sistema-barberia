from datetime import timedelta

from flask import Flask

from werkzeug.middleware.proxy_fix import ProxyFix

import basedatos
import migraciones
import seguridad
from config import Config
from models import Ajustes, a_local, ahora_local, db

# la agenda de referencia escribe las fechas en español; el locale del servidor no es de fiar
# (en un contenedor suele ser C/inglés), así que se nombran a mano.
DIAS_SEMANA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado",
               "domingo")
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre")
DIAS_CORTOS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
MESES_CORTOS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep",
                "oct", "nov", "dic")


def crear_app(config=Config):
    app = Flask(__name__)
    app.config.from_object(config)
    app.permanent_session_lifetime = timedelta(days=14)

    # Detrás de nginx, Flask ve la petición como http y `request.url_root`
    # saldría "http://…": el QR codificaría http y la cookie Secure no
    # cuadraría. ProxyFix lee las cabeceras X-Forwarded-* que manda nginx.
    # Sólo en producción: confiar en esas cabeceras sin un proxy delante
    # dejaría que cualquiera se invente su propia IP y protocolo.
    if app.config.get("TRAS_PROXY"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    with app.app_context():
        basedatos.configurar(db.engine)
    seguridad.proteger(app)
    _registrar_filtros(app)

    import agenda
    import auth
    import equipo
    import inventario
    import negocio
    import panel
    import reportes
    import reservas
    import servicios

    app.register_blueprint(auth.bp)
    app.register_blueprint(panel.bp)
    app.register_blueprint(servicios.bp)
    app.register_blueprint(equipo.bp)
    app.register_blueprint(inventario.bp)
    app.register_blueprint(reportes.bp)
    app.register_blueprint(reservas.bp)
    app.register_blueprint(agenda.bp)
    app.register_blueprint(negocio.bp)

    @app.context_processor
    def inyectar_comunes():
        """Una sola fuente para los datos del negocio: la tabla `ajustes`."""
        # Si la sesión está rota, esto no puede tumbar también la página de
        # error: se devuelven unos ajustes vacíos y la pantalla se pinta.
        try:
            ajustes = Ajustes.obtener()
        except Exception:
            ajustes = Ajustes(nombre="Barbería")
        return {
            "ajustes": ajustes,
            "usuario_actual": auth.usuario_actual(),
            "cliente_actual": reservas.cliente_actual(),
            "tiene_endpoint": lambda nombre: nombre in app.view_functions,
            # Para decidir en la plantilla si una cita ya empezó.
            "ahora_local": ahora_local(),
        }

    _registrar_cabeceras(app)
    _registrar_errores(app)

    # UN SOLO WORKER A LA VEZ. gunicorn arranca dos y ambos ejecutan esto al
    # importar: en el primer despliegue tras un cambio de modelo los dos
    # lanzaban el mismo ALTER TABLE y el perdedor moría con "duplicate column
    # name". El cerrojo es un archivo porque son procesos distintos.
    import fcntl
    from pathlib import Path

    candado = Path(app.instance_path).parent / "data" / ".arranque.lock"
    candado.parent.mkdir(parents=True, exist_ok=True)
    with open(candado, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            with app.app_context():
                db.create_all()
            # Después de create_all: alcanza a las tablas que ya existían.
            migraciones.aplicar(app, db)
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)

    return app


def _registrar_cabeceras(app):
    """Cabeceras de seguridad. Son gratis y cierran ataques completos."""

    @app.after_request
    def _poner(respuesta):
        # El navegador no adivina el tipo de un archivo: si decimos que es una
        # imagen, no lo ejecuta como script aunque el contenido lo parezca.
        respuesta.headers["X-Content-Type-Options"] = "nosniff"
        # Nadie mete el panel en un <iframe> para engañar a Ramiro con clics.
        respuesta.headers["X-Frame-Options"] = "DENY"
        # Al salir del sitio no se filtra la ruta que estaba viendo.
        respuesta.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if app.config.get("TRAS_PROXY"):
            # Sólo con https delante: el navegador se niega a volver por http
            # aunque alguien le pase un enlace http a mano.
            respuesta.headers["Strict-Transport-Security"] = \
                "max-age=31536000; includeSubDomains"
        return respuesta


def _registrar_errores(app):
    """Que un error enseñe algo humano y no la traza cruda de Flask.

    El texto va en español y sin jerga: quien lo ve puede ser un cliente que
    escaneó el QR, no un programador.
    """
    from flask import render_template

    @app.errorhandler(400)
    def _malo(e):
        return render_template("error.html", codigo=400,
                               titulo="Se venció el formulario",
                               detalle="Estuvo abierto demasiado tiempo. "
                                       "Vuelve atrás e inténtalo otra vez."), 400

    @app.errorhandler(403)
    def _prohibido(e):
        return render_template("error.html", codigo=403,
                               titulo="No tienes permiso",
                               detalle="Esa sección es de otro rol."), 403

    @app.errorhandler(404)
    def _no_esta(e):
        return render_template("error.html", codigo=404,
                               titulo="Aquí no hay nada",
                               detalle="La página que buscas no existe."), 404

    @app.errorhandler(413)
    def _muy_grande(e):
        return render_template("error.html", codigo=413,
                               titulo="Esa imagen pesa demasiado",
                               detalle="Máximo 8 MB. Prueba con otra foto."), 413

    @app.errorhandler(500)
    def _reventamos(e):
        # LA SESIÓN PRIMERO. Tras un fallo de base queda en "needs rollback", y
        # el contexto de las plantillas consulta `Ajustes`: el propio
        # manejador reventaba con PendingRollbackError y Flask acababa
        # enseñando la página cruda de Werkzeug. La página amable fallaba
        # exactamente en el caso para el que existe.
        try:
            db.session.rollback()
        except Exception:
            pass
        return render_template("error.html", codigo=500,
                               titulo="Algo se rompió de nuestro lado",
                               detalle="Ya quedó registrado. Inténtalo otra vez."), 500


def _registrar_filtros(app):
    @app.template_filter("mxn")
    def mxn(centavos):
        """1234500 -> '12,345 MXN' (como los precios de la agenda de referencia)."""
        if centavos is None:
            centavos = 0
        pesos = centavos / 100
        if pesos == int(pesos):
            return f"{int(pesos):,} MXN"
        return f"{pesos:,.2f} MXN"

    @app.template_filter("fecha")
    def fecha(dt, formato="%d/%m/%Y %H:%M"):
        local = a_local(dt)
        return local.strftime(formato) if local else ""

    @app.template_filter("fecha_larga")
    def fecha_larga(dt):
        """'sábado, 29 de agosto' — como lo escribe la agenda de referencia en el resumen."""
        if dt is None:
            return ""
        return f"{DIAS_SEMANA[dt.weekday()]}, {dt.day} de {MESES[dt.month - 1]}"

    @app.template_filter("hora")
    def hora(dt):
        return dt.strftime("%H:%M") if dt else ""

    @app.template_filter("hora_valida")
    def hora_valida(texto):
        """Para avisar cuando `type="time"` va a tragarse lo que se escribió."""
        from models import Horario
        return Horario.a_minutos(texto) is not None

    @app.template_filter("dia_corto")
    def dia_corto(d):
        return DIAS_CORTOS[d.weekday()]

    @app.template_filter("mes_corto")
    def mes_corto(d):
        return MESES_CORTOS[d.month - 1]

    @app.template_filter("duracion")
    def duracion(minutos):
        """90 -> '1 h 30 min'. Mismo formato que la lista de servicios."""
        horas, mins = divmod(int(minutos or 0), 60)
        partes = []
        if horas:
            partes.append(f"{horas} h")
        if mins:
            partes.append(f"{mins} min")
        return " ".join(partes) or "0 min"


app = crear_app()

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
