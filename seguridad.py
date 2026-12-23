"""Protección CSRF.

Sin esto, una página cualquiera puede hacer que el navegador de Ramiro —con su
sesión de dueño abierta— envíe un POST a `/equipo/<id>/acceso` o a
`/inventario/<id>/mover`. El navegador manda la cookie sola: los roles no
sirven de nada si la petición viene firmada por el propio dueño sin que él lo
sepa.

Se hace a mano en vez de meter Flask-WTF: son treinta líneas, no añade una
dependencia y encaja con cómo está escrito el resto.

La comprobación es un `before_request` GLOBAL, no un decorador. Un decorador
hay que acordarse de ponerlo en cada ruta nueva, y el día que a alguien se le
olvide no falla nada visible: simplemente esa ruta queda abierta.
"""
import hmac
import secrets

from flask import abort, request, session

CLAVE = "_csrf"
CAMPO = "_csrf"
CABECERA = "X-CSRF-Token"
METODOS_QUE_CAMBIAN = {"POST", "PUT", "PATCH", "DELETE"}


def token():
    """El de la sesión, o uno nuevo. Vive lo que viva la sesión."""
    if CLAVE not in session:
        session[CLAVE] = secrets.token_urlsafe(32)
    return session[CLAVE]


def proteger(app):
    # Encendido siempre, salvo en pruebas: si cada test tuviera que pedir el
    # token antes de cada POST, las pruebas hablarían de plomería en vez de
    # reglas de negocio. A cambio, tests/test_csrf.py lo enciende a propósito
    # y comprueba que de verdad bloquea.
    app.config.setdefault("CSRF_ACTIVO", not app.config.get("TESTING", False))

    @app.before_request
    def _verificar():
        if not app.config["CSRF_ACTIVO"]:
            return
        if request.method not in METODOS_QUE_CAMBIAN:
            return
        if getattr(app.view_functions.get(request.endpoint), "_sin_csrf", False):
            return

        esperado = session.get(CLAVE)
        recibido = request.form.get(CAMPO) or request.headers.get(CABECERA)
        # compare_digest en vez de == : comparar cadenas secretas con == filtra
        # por el tiempo que tarda en encontrar la primera letra distinta.
        if not esperado or not recibido or not hmac.compare_digest(esperado, recibido):
            abort(400, "Se venció la sesión del formulario. Vuelve a intentarlo.")

    @app.context_processor
    def _inyectar():
        return {"csrf_token": token}


def sin_csrf(f):
    """Para un webhook o un endpoint público que no puede llevar token."""
    f._sin_csrf = True
    return f
