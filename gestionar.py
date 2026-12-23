#!/usr/bin/env python3
"""Llave maestra desde el servidor, para cuando nadie puede entrar.

Sin esto, el día que Ramiro olvide su contraseña —y va a pasar— la única
salida sería tocar la base a mano. Y si el superadmin también se queda fuera,
no hay salida ninguna.

    .venv/bin/python gestionar.py usuarios
    .venv/bin/python gestionar.py clave ramiro
    .venv/bin/python gestionar.py clave ramiro --clave "la-que-sea"
    .venv/bin/python gestionar.py activar ramiro
    .venv/bin/python gestionar.py crear admin --rol dios --nombre Admin

Sólo corre en el servidor, con acceso al disco. Quien pueda ejecutarlo ya
podía leer la base de todos modos: no abre ninguna puerta nueva.
"""
import argparse
import sys

from app import crear_app
from models import ETIQUETA_ROL, ROLES, Usuario, db
from util import clave_dictable


def listar():
    for u in Usuario.query.order_by(Usuario.rol, Usuario.nombre):
        estado = "activo" if u.activo else "DE BAJA"
        print(f"  {u.usuario:<12} {u.etiqueta_rol:<11} {estado:<8} {u.nombre}")


def cambiar_clave(login, clave=None):
    u = Usuario.query.filter_by(usuario=login.lower()).first()
    if u is None:
        print(f"No existe el usuario «{login}». Los que hay:")
        listar()
        return 1
    # Si no la dan, se genera dictable: se va a mandar por WhatsApp.
    nueva = clave or clave_dictable()
    u.set_password(nueva)
    if not u.activo:
        u.activo = True
        print("  (estaba de baja: se reactivó)")
    db.session.commit()
    print(f"\n  {u.nombre} ({u.etiqueta_rol})")
    print(f"  usuario:    {u.usuario}")
    print(f"  contraseña: {nueva}")
    print("\n  Se puede dictar por teléfono: sin I/l/1 ni O/0.")
    print("  Que la cambie él desde Equipo en cuanto entre.")
    return 0


def activar(login, activo=True):
    u = Usuario.query.filter_by(usuario=login.lower()).first()
    if u is None:
        print(f"No existe «{login}».")
        return 1
    u.activo = activo
    db.session.commit()
    print(f"  {u.nombre}: {'activo' if activo else 'de baja'}")
    return 0


def crear(login, rol, nombre, clave=None):
    if rol not in ROLES:
        print(f"Rol inválido. Opciones: {', '.join(ROLES)}")
        return 1
    if Usuario.query.filter_by(usuario=login.lower()).first():
        print(f"Ya existe «{login}». Para cambiarle la contraseña: clave {login}")
        return 1
    nueva = clave or clave_dictable()
    u = Usuario(nombre=nombre or login.title(), usuario=login.lower(), rol=rol)
    u.set_password(nueva)
    db.session.add(u)
    db.session.commit()
    print(f"\n  Creado {u.nombre} como {ETIQUETA_ROL[rol].lower()}")
    print(f"  usuario:    {u.usuario}")
    print(f"  contraseña: {nueva}")
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="orden", required=True)

    sub.add_parser("usuarios", help="listar quién existe y cómo está")

    c = sub.add_parser("clave", help="cambiar la contraseña de alguien")
    c.add_argument("usuario")
    c.add_argument("--clave", help="si no se da, se genera una dictable")

    a = sub.add_parser("activar", help="devolverle el acceso a alguien")
    a.add_argument("usuario")

    b = sub.add_parser("baja", help="quitarle el acceso a alguien")
    b.add_argument("usuario")

    n = sub.add_parser("crear", help="dar de alta un usuario")
    n.add_argument("usuario")
    n.add_argument("--rol", default="barbero", choices=list(ROLES))
    n.add_argument("--nombre", default="")
    n.add_argument("--clave")

    args = p.parse_args()
    with crear_app().app_context():
        if args.orden == "usuarios":
            listar()
            return 0
        if args.orden == "clave":
            return cambiar_clave(args.usuario, args.clave)
        if args.orden == "activar":
            return activar(args.usuario, True)
        if args.orden == "baja":
            return activar(args.usuario, False)
        if args.orden == "crear":
            return crear(args.usuario, args.rol, args.nombre, args.clave)
    return 1


if __name__ == "__main__":
    sys.exit(main())
