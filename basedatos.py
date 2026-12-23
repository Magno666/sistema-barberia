"""Cómo se abre SQLite para que dos personas a la vez no se pisen.

EL PROBLEMA REAL. Dos barberos venden la última pomada al mismo tiempo desde
sus celulares. Los dos leen "queda 1", los dos escriben "queda 0", y quedan
DOS ventas registradas de un producto que sólo había uno. El stock final
cuadra por casualidad y el historial —que es lo único que esta app vende—
miente. No es un caso de laboratorio: pasa cuando el negocio está lleno, que
es justo cuando importa.

Tres ajustes, y los tres hacen falta:

  WAL — el modo por defecto de SQLite bloquea la base entera mientras alguien
  escribe, así que un movimiento deja a todos esperando. Con WAL los que leen
  no se estorban con el que escribe.

  busy_timeout — sin esto, el segundo que llega recibe "database is locked" al
  instante y al barbero le sale un error. Con 5 segundos, espera su turno y
  ni se entera.

El tercer ajuste, el que de verdad arregla la carrera, NO está aquí: está en
`almacen.registrar_movimiento`, que mueve el stock con un UPDATE condicional
en vez de leer-a-memoria-y-escribir. Se intentó forzar `BEGIN IMMEDIATE` desde
aquí y se descartó: pysqlite emite su propio BEGIN y los dos chocan. La resta
la hace la base, que es donde no hay carrera posible.
"""
from sqlalchemy import event


def configurar(engine):
    """Se llama una vez, al crear la app.

    Se registra antes de que se abra la primera conexión, así que todas
    nacen configuradas. Nada de `dispose()`: con una base en memoria eso
    crearía una base nueva y vacía en cada conexión.
    """

    @event.listens_for(engine, "connect")
    def _al_conectar(conexion, _registro):
        cur = conexion.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        # SQLite ignora las llaves foráneas salvo que se le pidan a mano, por
        # compatibilidad con versiones viejas. Sin esto, un movimiento podría
        # apuntar a un usuario que no existe.
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()
