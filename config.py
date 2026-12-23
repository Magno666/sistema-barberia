import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-sistema-barberia-cambiar-en-produccion")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", f"sqlite:///{BASE_DIR / 'data' / 'barberia.db'}"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Los datos del negocio NO viven aquí: viven en la tabla `ajustes`, para
    # que Ramiro los edite desde el panel y para poder entregar la app en
    # blanco a otra barbería. Una constante aquí sería una segunda verdad que
    # tarde o temprano contradice a la de la base.

    # En producción es OBLIGATORIA: con la de desarrollo, cualquiera que
    # conozca el código podría firmarse una sesión de dueño.
    if os.environ.get("APP_ENV") == "production" and not os.environ.get("SECRET_KEY"):
        raise RuntimeError("Falta SECRET_KEY en producción.")

    # Tope al archivo subido. Sin esto, una foto de 2 GB se lee entera en
    # memoria antes de que nadie la valide: se tumba el servidor sin hacer
    # falta ni una contraseña. 8 MB sobra para la foto de un celular.
    MAX_CONTENT_LENGTH = 8 * 1024 * 1024

    # La cookie no la lee JavaScript y no viaja a sitios ajenos: es la segunda
    # barrera detrás del token CSRF. `Secure` sólo en producción, porque en
    # local se sirve por http y la cookie no llegaría nunca.
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("APP_ENV") == "production"

    # En producción hay nginx delante haciendo de proxy.
    TRAS_PROXY = os.environ.get("APP_ENV") == "production"
