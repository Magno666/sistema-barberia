#!/usr/bin/env python3
"""Respaldo de la base y de las fotos.

AVISO HONESTO, y va impreso en cada corrida: las copias viven en la MISMA
máquina. Eso cubre un borrado por error o una escritura mala; NO cubre que se
muera el servidor. Fingir que hay respaldo cuando no lo hay es peor que no
tenerlo, porque nadie va a buscar el de verdad.

Vendiendo la app, una caída es problema del cliente. Rentándola, es tuyo.

Se usa `sqlite3.backup()` y no `cp`: copiar el archivo mientras alguien
escribe da una copia rota que sólo se descubre el día que se necesita.
"""
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
BASE = RAIZ / "data" / "barberia.db"
SUBIDAS = RAIZ / "static" / "uploads"
DESTINO = RAIZ / "data" / "respaldos"
CUANTOS_GUARDAR = 14


def sello():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")


def sello_fino():
    """Con segundos. Las copias de rescate no se pueden pisar entre sí: si el
    operador restaura, ve que era el archivo equivocado y restaura otra vez en
    el mismo minuto, la segunda pisaba la única copia de la base viva."""
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def respaldar():
    if not BASE.exists():
        print(f"No hay base que respaldar en {BASE}")
        return 1

    DESTINO.mkdir(parents=True, exist_ok=True)
    marca = sello()

    # --- La base, con la API de respaldo de SQLite ---
    copia = DESTINO / f"barberia-{marca}.db"
    origen = sqlite3.connect(f"file:{BASE}?mode=ro", uri=True)
    destino = sqlite3.connect(copia)
    with destino:
        origen.backup(destino)
    destino.close()
    origen.close()

    # Que la copia ABRA y tenga las tablas: un respaldo sin verificar es una
    # suposición, y se descubre falsa justo el día que hace falta.
    # Se comprueba ANTES de contar nada: si la copia está rota, el `count(*)`
    # lanzaba DatabaseError y el timer moría con una traza. La copia inválida
    # se quedaba en disco ocupando un turno de la rotación de 14, y con el
    # tiempo empujaba fuera a una buena.
    try:
        con = sqlite3.connect(copia)
        integridad = con.execute("PRAGMA integrity_check").fetchone()[0]
        tablas = {f[0] for f in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if integridad != "ok" or "usuarios" not in tablas:
            con.close()
            print(f"RESPALDO INVÁLIDO: integridad={integridad}")
            copia.unlink(missing_ok=True)
            return 1
        usuarios = con.execute("SELECT count(*) FROM usuarios").fetchone()[0]
        movimientos = con.execute("SELECT count(*) FROM movimientos").fetchone()[0]
        con.close()
    except sqlite3.Error as e:
        print(f"RESPALDO INVÁLIDO: {type(e).__name__}: {e}")
        copia.unlink(missing_ok=True)
        return 1

    # --- Las fotos ---
    fotos = list(SUBIDAS.glob("*")) if SUBIDAS.exists() else []
    fotos = [f for f in fotos if f.is_file() and f.name != ".gitkeep"]
    tar = None
    if fotos:
        tar = DESTINO / f"fotos-{marca}.tar.gz"
        with tarfile.open(tar, "w:gz") as t:
            for f in fotos:
                t.add(f, arcname=f.name)

    # --- Tirar los viejos ---
    # Las de rescate también: cada restauración deja una base completa, y el
    # servidor es chico.
    for patron in ("barberia-*.db", "fotos-*.tar.gz",
                   "antes-de-restaurar-*-barberia.db",
                   "antes-de-restaurar-*-barberia.db-wal",
                   "antes-de-restaurar-*-barberia.db-shm"):
        viejos = sorted(DESTINO.glob(patron))[:-CUANTOS_GUARDAR]
        for v in viejos:
            v.unlink()

    tam = copia.stat().st_size / 1024
    print(f"Respaldo {marca}: {tam:.0f} KB · {usuarios} usuarios · "
          f"{movimientos} movimientos · {len(fotos)} fotos")
    print(f"  base:  {copia}")
    if tar:
        print(f"  fotos: {tar}")
    print("  AVISO: las copias están en esta MISMA máquina. Cubren un borrado")
    print("         por error, NO que se muera el servidor.")
    return 0


def restaurar(archivo):
    """Devuelve una copia a su lugar.

    LO QUE FALTABA Y HACÍA QUE ESTO NO SIRVIERA. La base va en modo WAL: lo
    recién escrito vive en `barberia.db-wal`, no en el `.db`. Copiar sólo el
    `.db` dejaba el WAL viejo al lado, y SQLite se lo reproducía encima al
    abrir: la restauración imprimía "Restaurado" y la base quedaba tal como
    estaba. Fallaba justo el día que se necesita.

    Por eso: se exige el servicio parado, se guarda todo lo actual —incluidos
    los laterales— y se borran antes de copiar.
    """
    copia = Path(archivo)
    if not copia.exists():
        print(f"No existe: {copia}")
        return 1

    if _servicio_corriendo():
        print("El servicio está corriendo. Párralo primero, o la restauración")
        print("se pierde en cuanto la app vuelva a escribir:")
        print("    systemctl stop sistema-barberia")
        print("    .venv/bin/python deploy/respaldo.py restaurar <archivo>")
        print("    systemctl start sistema-barberia")
        return 1

    # SE COMPRUEBA LA COPIA ANTES DE TOCAR NADA. Al revés —copiar y luego
    # verificar— si el archivo no servía la base viva ya estaba pisada, los
    # laterales borrados, y el operador se quedaba con una traza y sin nada.
    ok, detalle = _revisar(copia)
    if not ok:
        print(f"Ese archivo no sirve como respaldo: {detalle}")
        print("No se tocó la base actual.")
        return 1

    # Las copias de rescate van a data/respaldos/, que YA está en .gitignore.
    # Dejarlas en data/ con nombres tipo `barberia.db.antes-de-...` las sacaba
    # de todos los patrones y el siguiente `git add -A` habría vuelto a meter
    # la base entera al repo — justo la fuga que se acababa de purgar.
    marca = sello_fino()
    DESTINO.mkdir(parents=True, exist_ok=True)
    rescate = []
    for lateral in (BASE, Path(f"{BASE}-wal"), Path(f"{BASE}-shm")):
        if not lateral.exists():
            continue
        guardado = DESTINO / f"antes-de-restaurar-{marca}-{lateral.name}"
        if guardado.exists():
            print(f"Ya existe {guardado.name}. No se pisa: mueve o borra esa "
                  f"copia y vuelve a intentar.")
            return 1
        shutil.copy2(lateral, guardado)
        rescate.append((lateral, guardado))
        print(f"  se guardó {lateral.name} en respaldos/{guardado.name}")

    try:
        for lateral, _ in rescate:
            if lateral != BASE:
                lateral.unlink()      # el WAL viejo pisaría lo restaurado
        shutil.copy2(copia, BASE)
    except Exception as e:
        if rescate:
            print(f"Falló la restauración ({e}). Devolviendo la base anterior…")
            for lateral, guardado in rescate:
                shutil.copy2(guardado, lateral)
        else:
            # Máquina nueva sin base previa: no hay a qué volver. Lo que sí hay
            # que hacer es quitar el archivo a medias, o la app lo abriría como
            # una base corrupta.
            BASE.unlink(missing_ok=True)
            print(f"Falló la restauración ({e}). No había base previa; se "
                  f"quitó el archivo incompleto.")
        return 1

    print(f"Restaurado {copia.name} -> {BASE.name} · {detalle}")
    print("Ahora: systemctl start sistema-barberia")
    return 0


def _revisar(archivo):
    """(sirve, detalle). Que abra, pase integrity_check y tenga las tablas."""
    try:
        con = sqlite3.connect(f"file:{archivo}?mode=ro", uri=True)
        integridad = con.execute("PRAGMA integrity_check").fetchone()[0]
        if integridad != "ok":
            con.close()
            return False, f"no pasa integrity_check ({integridad})"
        tablas = {f[0] for f in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        faltan = {"usuarios", "productos", "movimientos"} - tablas
        if faltan:
            con.close()
            return False, f"le faltan tablas: {sorted(faltan)}"
        movimientos = con.execute("select count(*) from movimientos").fetchone()[0]
        usuarios = con.execute("select count(*) from usuarios").fetchone()[0]
        con.close()
        return True, f"{usuarios} usuarios · {movimientos} movimientos"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def _servicio_corriendo():
    """¿Hay un servicio activo sirviendo ESTA base?

    Se compara el WorkingDirectory: si sólo se mirara `is-active`, cualquier
    copia del proyecto en otra carpeta quedaría bloqueada por el servicio de la
    instalación real, que no tiene nada que ver con ella.
    """
    try:
        activo = subprocess.run(["systemctl", "is-active", "sistema-barberia"],
                                capture_output=True, text=True, timeout=10)
        if activo.stdout.strip() != "active":
            return False

        donde = subprocess.run(
            ["systemctl", "show", "sistema-barberia", "-p", "WorkingDirectory",
             "--value"], capture_output=True, text=True, timeout=10)
        suyo = donde.stdout.strip()

        # SE FALLA CERRADO. systemd devuelve cadena vacía cuando la unidad no
        # declara WorkingDirectory, y `Path("")` resuelve al directorio actual:
        # la comparación daba False y la guarda dejaba pasar con el servicio
        # vivo — justo la pérdida de datos que existe para evitar. Sólo se
        # desbloquea cuando consta que el servicio sirve OTRA carpeta.
        if not suyo:
            return True
        try:
            return Path(suyo).resolve() == RAIZ.resolve()
        except OSError:
            return True
    except Exception:
        return False       # sin systemd (otra máquina): que no bloquee


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "restaurar":
        sys.exit(restaurar(sys.argv[2]))
    sys.exit(respaldar())
