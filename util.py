"""Conversiones que se repiten en todos los formularios."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


class ErrorDato(Exception):
    """Dato que el usuario escribió mal: se le muestra, no revienta la app."""


# Topes. No son arbitrarios: por encima de esto el número deja de caber en un
# entero de SQLite y revienta al guardar, dejando además la sesión inservible.
# Un millón de pesos en un corte de barbería ya es un dedazo.
TOPE_CENTAVOS = 100_000_000          # un millón de pesos
TOPE_ENTERO = 1_000_000              # piezas, minutos, lo que sea


def a_centavos(texto, campo="El precio"):
    """'250' o '250.50' o '$250' -> centavos. El dinero se guarda en enteros.

    Con float, 0.1 + 0.2 no es 0.3 y un corte de caja termina desfasado por
    centavos que nadie sabe explicar.
    """
    if texto is None:
        raise ErrorDato(f"{campo} es obligatorio.")
    limpio = str(texto).strip().replace("$", "").replace(",", "").replace(" ", "")
    if not limpio:
        raise ErrorDato(f"{campo} es obligatorio.")
    try:
        # Decimal y no float: `float("1234.567") * 100` da 123456.69999999999,
        # y `round()` de Python redondea al par más cercano —round(0.5) es 0—
        # que no es lo que nadie espera del dinero. ROUND_HALF_UP sí: medio
        # centavo sube, como en cualquier caja.
        crudo = Decimal(limpio)
        # `Decimal("nan")` se construye sin quejarse y luego CUALQUIER
        # comparación con él lanza InvalidOperation, que no es ErrorDato y
        # acababa en un 500. Los infinitos igual.
        if not crudo.is_finite():
            raise ErrorDato(f"{campo} no es un número válido: «{texto}»")
        # El tope se mira ANTES de multiplicar: con más de 28 cifras la
        # precisión de Decimal se agota primero y saltaba "no es un número
        # válido", que para un número enorme es un mensaje que despista.
        if abs(crudo) > TOPE_CENTAVOS:
            raise ErrorDato(f"{campo} es demasiado grande. ¿Sobra un cero?")
        valor = (crudo * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise ErrorDato(f"{campo} no es un número válido: «{texto}»")
    if valor < 0:
        raise ErrorDato(f"{campo} no puede ser negativo.")
    if valor > TOPE_CENTAVOS:
        # Sin tope, un número enorme llega hasta SQLite y revienta al guardar
        # con un OverflowError que además deja la sesión inservible.
        raise ErrorDato(f"{campo} es demasiado grande. ¿Sobra un cero?")
    return int(valor)


def a_entero(texto, campo="El valor", minimo=None, permitir_vacio=False):
    if texto is None or str(texto).strip() == "":
        if permitir_vacio:
            return None
        raise ErrorDato(f"{campo} es obligatorio.")
    try:
        valor = int(str(texto).strip())
    except ValueError:
        raise ErrorDato(f"{campo} debe ser un número entero: «{texto}»")
    if minimo is not None and valor < minimo:
        raise ErrorDato(f"{campo} no puede ser menor que {minimo}.")
    if abs(valor) > TOPE_ENTERO:
        raise ErrorDato(f"{campo} es demasiado grande. ¿Sobra un cero?")
    return valor


def texto_limpio(valor, campo="El nombre", maximo=200, obligatorio=True):
    v = (valor or "").strip()
    if obligatorio and not v:
        raise ErrorDato(f"{campo} es obligatorio.")
    if len(v) > maximo:
        raise ErrorDato(f"{campo} es demasiado largo (máximo {maximo}).")
    return v


# Letras y dígitos que NO se confunden al dictarlos ni al leerlos en un celular.
# Fuera: I / l / 1, O / 0, y las que suenan igual al dictar (b/v, s/c/z) se
# quedan porque el problema real fue VERLAS, no oírlas.
#
# Esto salió caro en barberia-qr: el cliente falló cuatro veces seguidas con
# una contraseña que traía una `I` mayúscula pegada a una `l` minúscula —
# idénticas en la pantalla de un celular— y tardó diez horas en decirlo.
ALFABETO_DICTABLE = "abcdefghjkmnpqrstuvwxyz"
DIGITOS_DICTABLES = "23456789"


def clave_dictable(palabras=2, digitos=2):
    """Una contraseña que se pueda DICTAR por teléfono y teclear sin errar.

    Se manda por WhatsApp y se teclea en un celular: si no se puede dictar,
    no sirve por bonita que sea.
    """
    import secrets

    trozos = ["".join(secrets.choice(ALFABETO_DICTABLE) for _ in range(4))
              for _ in range(palabras)]
    numero = "".join(secrets.choice(DIGITOS_DICTABLES) for _ in range(digitos))
    return "-".join(trozos) + numero


# Ninguna barbería agenda a diez años vista. Fuera de esto, los cálculos de
# `disponibilidad` desbordan (`date.max + 1 día` revienta) y un bloqueo con el
# año mal tecleado hace que la página pública recorra millones de días.
DIAS_DE_MARGEN = 3650


def fecha_valida(texto, hoy=None):
    """'2026-09-08' -> date, o None si no se puede o queda fuera de rango.

    Vive aquí y no en cada ruta porque había CUATRO puertas por las que entra
    una fecha y sólo una estaba acotada. Una regla repetida en tres sitios y
    olvidada en el cuarto no es una regla.
    """
    from datetime import date, timedelta
    try:
        d = date.fromisoformat(str(texto))
    except (TypeError, ValueError):
        return None
    hoy = hoy or date.today()
    if not (hoy - timedelta(days=DIAS_DE_MARGEN) <= d
            <= hoy + timedelta(days=DIAS_DE_MARGEN)):
        return None
    return d


def momento_valido(texto, hoy=None):
    """Lo mismo para un `datetime-local`. Devuelve datetime o None."""
    from datetime import datetime
    try:
        m = datetime.fromisoformat(str(texto))
    except (TypeError, ValueError):
        return None
    return m if fecha_valida(m.date().isoformat(), hoy) else None
