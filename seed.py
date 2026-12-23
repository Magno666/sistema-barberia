"""Siembra la base con datos de ejemplo.

Servicios, precios, duraciones y barberos salen de las capturas de la agenda de referencia
(a propósito). Los productos son de ejemplo hasta que Ramiro
nos pase su lista el sábado.

    .venv/bin/python seed.py            # crea lo que falte
    .venv/bin/python seed.py --reset    # borra la base y la rehace
"""
import os
import sys

from app import crear_app
from models import (ROL_BARBERO, ROL_DIOS, ROL_DUENO, Ajustes, Horario,
                    Producto, Servicio, Usuario, db)
from util import clave_dictable

# NUNCA una constante aquí: si no se pasa una por entorno se genera y se imprime.
PASSWORD_DEMO = os.environ.get("DEMO_PASSWORD") or clave_dictable()

# Admin (dios) + Ramiro (dueño) + los 4 barberos que aparecen en la agenda de referencia
EQUIPO = [
    # (nombre, usuario, rol, puesto)
    ("Admin", "admin", ROL_DIOS, "Superadmin"),
    ("Ramiro", "ramiro", ROL_DUENO, "Dueño"),
    ("Chava", "chava", ROL_BARBERO, "Peluquero-barbero"),
    ("Beto", "beto", ROL_BARBERO, "Peluquero-barbero"),
    ("Memo", "memo", ROL_BARBERO, "Peluquero-barbero"),
    ("Raúl", "raul", ROL_BARBERO, "Peluquero-barbero"),
]

# Precios y duraciones de ejemplo
SERVICIOS = [
    # (nombre, duracion_min, precio_centavos, solo_hombres, categoria)
    ("Corte y barba express", 60, 37000, False, "Combo"),
    ("Corte y barba", 120, 50000, True, "Combo"),
    ("Barba con toalla", 60, 35000, True, "Barba"),
    ("Corte de cabello", 60, 25000, True, "Corte"),
    ("Barba exprés", 30, 20000, True, "Barba"),
    ("Mascarilla", 30, 20000, True, "Facial"),
    ("Tinte", 30, 20000, True, "Color"),
    ("Cera (nariz, oídos)", 10, 12000, True, "Facial"),
]

# Los productos se DEDUCEN de los servicios que Ramiro ya vende en la agenda de referencia:
# si cobra Tinte, Mascarilla, Cera (nariz, oídos) y Barba con toalla, entonces
# tiene tinte, mascarillas, cera depilatoria y toallas en el estante. No es la
# lista definitiva —eso se confirma con él— pero no es inventada: sale de su
# propia carta de servicios.
#
# Los costos son de referencia de mercado GDL; Ramiro los corrige en el panel.
PRODUCTOS = [
    # (nombre, categoria, unidad, stock, minimo, compra_cent, venta_cent)

    # --- De sus servicios de barba y corte ---
    ("Toallas desechables", "Barba con toalla", "paquete", 8, 4, 8000, 0),
    ("Navajas desechables", "Corte y barba", "caja", 6, 3, 12000, 0),
    ("Espuma de afeitar 300ml", "Corte y barba", "pieza", 4, 2, 9000, 0),
    ("Loción after shave 400ml", "Corte y barba", "pieza", 3, 2, 16000, 28000),
    ("Talco barbero 100g", "Corte y barba", "pieza", 5, 3, 3500, 0),

    # --- De "Tinte" ---
    ("Tinte negro", "Tinte", "pieza", 6, 3, 9000, 0),
    ("Tinte café oscuro", "Tinte", "pieza", 4, 3, 9000, 0),
    ("Agua oxigenada 10 vol", "Tinte", "pieza", 3, 2, 5500, 0),

    # --- De "Mascarilla" ---
    ("Mascarilla facial carbón", "Mascarilla", "pieza", 10, 5, 4500, 0),

    # --- De "Cera (nariz, oídos)" ---
    ("Cera depilatoria nariz/oídos", "Cera", "kit", 5, 3, 11000, 0),

    # --- Lo que se vende al cliente (de aquí sale el corte de caja) ---
    ("Pomada mate 100g", "Venta al cliente", "pieza", 12, 4, 9500, 18000),
    ("Cera moldeadora 85g", "Venta al cliente", "pieza", 8, 4, 8500, 17000),
    ("Shampoo anticaspa 400ml", "Venta al cliente", "pieza", 5, 3, 18000, 32000),
    ("Aceite para barba 30ml", "Venta al cliente", "pieza", 4, 3, 12500, 24000),
]


# Horario provisional. Las capturas de la agenda de referencia mostraban huecos de 14:00 a
# 20:00, pero eso era lo LIBRE ese día, no la jornada. PENDIENTE confirmarlo
# con Ramiro; se edita desde el panel sin tocar código.
HORARIO = [
    # (dia 0=lunes, abre, cierra, cerrado)
    (0, "10:00", "20:00", False),
    (1, "10:00", "20:00", False),
    (2, "10:00", "20:00", False),
    (3, "10:00", "20:00", False),
    (4, "10:00", "20:00", False),
    (5, "10:00", "18:00", False),
    (6, "", "", True),               # domingo cerrado
]


def sembrar(reset=False):
    app = crear_app()
    with app.app_context():
        if reset:
            db.drop_all()
            db.create_all()
            print("Base borrada y recreada.\n")

        creados = {"usuarios": 0, "servicios": 0, "productos": 0, "horarios": 0}

        nuevos = []
        for nombre, login, rol, puesto in EQUIPO:
            if Usuario.query.filter_by(usuario=login).first():
                continue
            u = Usuario(nombre=nombre, usuario=login, rol=rol, puesto=puesto)
            u.set_password(PASSWORD_DEMO)
            db.session.add(u)
            nuevos.append(login)
            creados["usuarios"] += 1

        for orden, (nombre, dur, precio, hombres, cat) in enumerate(SERVICIOS):
            if Servicio.query.filter_by(nombre=nombre).first():
                continue
            db.session.add(Servicio(
                nombre=nombre, duracion_min=dur, precio_centavos=precio,
                solo_hombres=hombres, categoria=cat, orden=orden,
            ))
            creados["servicios"] += 1

        for nombre, cat, unidad, stock, minimo, compra, venta in PRODUCTOS:
            if Producto.query.filter_by(nombre=nombre).first():
                continue
            db.session.add(Producto(
                nombre=nombre, categoria=cat, unidad=unidad,
                stock_actual=stock, stock_minimo=minimo,
                precio_compra_centavos=compra, precio_venta_centavos=venta,
            ))
            creados["productos"] += 1

        # Datos del negocio: viven en la base para que Ramiro los edite.
        a = Ajustes.obtener()
        if a.nombre == "Mi barbería":
            a.nombre = "Barbería Demo"
            a.zona = "Centro, Guadalajara"
            a.direccion = "Calle Ejemplo 123"
            a.rating = "5,0"
            a.resenas = 12
            # OJO: el eslogan lo LEE EL CLIENTE en la portada. Nada de
            # argumentos de venta internos ("controla las fugas", "sabrás quién
            # se lleva qué"): Ramiro los vería en su propia página y suena a
            # que sospecha de su gente.
            a.eslogan = "Barbería en Centro · Corte, barba y color"

        for dia, abre, cierra, cerrado in HORARIO:
            if Horario.query.filter_by(dia=dia).first():
                continue
            db.session.add(Horario(dia=dia, abre=abre, cierra=cierra, cerrado=cerrado))
            creados["horarios"] = creados.get("horarios", 0) + 1

        db.session.commit()

        print(f"Usuarios nuevos:  {creados['usuarios']}")
        print(f"Servicios nuevos: {creados['servicios']}")
        print(f"Productos nuevos: {creados['productos']}")
        print(f"Días de horario: {creados['horarios']}")
        # SÓLO los creados en esta corrida. Antes se imprimía la contraseña
        # nueva junto a TODAS las cuentas: al volver a correr el seed sobre una
        # base viva (para agregar un producto, por ejemplo) salía una clave
        # recién inventada para `ramiro` y `admin` que no abría nada, y no
        # había forma de distinguir la buena de la falsa.
        if nuevos:
            print("\nAccesos de las cuentas CREADAS AHORA — apúntalos, "
                  "no vuelven a salir:")
            for u in Usuario.query.filter(Usuario.usuario.in_(nuevos)).order_by(Usuario.id):
                print(f"  {u.etiqueta_rol:10} {u.usuario:8} / {PASSWORD_DEMO}   ({u.nombre})")
            print("\n  Cámbialas desde Equipo en cuanto entres, o con:")
            print("    .venv/bin/python gestionar.py clave <usuario>")

        ya_estaban = [u.usuario for u in Usuario.query.order_by(Usuario.id)
                      if u.usuario not in nuevos]
        if ya_estaban:
            print(f"\nYa existían y NO se les tocó la contraseña: "
                  f"{', '.join(ya_estaban)}")
            print("  Si alguna se perdió: .venv/bin/python gestionar.py clave <usuario>")


if __name__ == "__main__":
    sembrar(reset="--reset" in sys.argv)
