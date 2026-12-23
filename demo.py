"""Llena la base con operación simulada para el DEMO.

Sin esto, el sábado Ramiro abre los reportes y ve ceros: no se entiende nada.
Con esto ve tres semanas de movimiento real, un conteo cerrado que destapó un
faltante y citas en la agenda — que es la historia que hay que contarle.

    .venv/bin/python demo.py          # sobre lo que ya haya
    .venv/bin/python demo.py --reset  # base limpia + seed + demo

Los números NO son inventados al azar: se reparten para que el reporte muestre
lo que de verdad pasa en una barbería — mucha venta, algo de consumo, poca
merma explicada… y un faltante que sólo aparece al contar el estante.

La AGENDA se deja vacía a propósito. Rellenarla con clientes inventados no
ayuda: Ramiro no reconoce esos nombres, y sobre todo entierra la reserva que
se hace en vivo delante de él, que es la parte que se siente.
"""
import random
import sys
from datetime import timedelta

import almacen
import caja
from app import crear_app
from models import (COMPRA, CONSUMO, MERMA, VENTA, Movimiento, Producto,
                    Servicio, Usuario, ahora, ahora_local, db)
from seed import sembrar

SEMILLA = 123          # fija = demo repetible
DIAS = 21

# Lo que se “fugó” sin registro, por producto. Esto es lo que el conteo
# destapará y el inventario básico nunca habría visto.
FUGA_OCULTA = {
    "Pomada mate 100g": 14,
    "Cera moldeadora 85g": 9,
    "Shampoo anticaspa 400ml": 5,
    "Aceite para barba 30ml": 3,
}

NOMBRES_CLIENTES = ["Hector", "Luis Ángel", "Toño", "Beto", "Kevin", "Chuy",
                    "Diego", "Rafa", "Memo", "Iván", "Poncho", "Checo"]

MOTIVOS_MERMA = ["se cayó el frasco", "se secó, ya no servía",
                 "llegó abierto del proveedor", "se derramó al abrirlo"]


def _atras(dias, hora):
    """Un instante en UTC, hace `dias` días. Para el historial de auditoría."""
    return (ahora() - timedelta(days=dias)).replace(hour=hora, minute=0,
                                                    second=0, microsecond=0)


def poblar():
    rnd = random.Random(SEMILLA)
    app = crear_app()
    with app.app_context():
        if Movimiento.query.count() > 0:
            print("Ya hay movimientos. Usa --reset para empezar limpio.")
            return

        dueno = Usuario.query.filter_by(rol="dueno").first()
        barberos = Usuario.query.filter_by(rol="barbero").all()
        productos = Producto.query.filter_by(activo=True).all()
        if not (dueno and barberos and productos):
            print("Falta el seed. Corre: .venv/bin/python seed.py")
            return

        vendibles = [p for p in productos if p.precio_venta_centavos > 0]
        insumos = [p for p in productos if p.precio_venta_centavos == 0]

        # --- Resurtido inicial, que lo captura el dueño -----------------------
        for p in productos:
            mov = almacen.registrar_movimiento(p, dueno, COMPRA, rnd.randint(20, 40),
                                               motivo="resurtido del proveedor")
            mov.creado_en = _atras(DIAS, 9)
        db.session.commit()

        # --- Tres semanas de operación normal --------------------------------
        ventas = consumos = mermas = 0
        for dia in range(DIAS - 1, 0, -1):
            if (ahora_local() - timedelta(days=dia)).weekday() == 6:
                continue                                    # domingo cerrado

            for _ in range(rnd.randint(2, 5)):              # ventas de producto
                p = rnd.choice(vendibles)
                if p.stock_actual < 2:
                    continue
                mov = almacen.registrar_movimiento(
                    p, rnd.choice(barberos), VENTA, rnd.randint(1, 2))
                mov.creado_en = _atras(dia, rnd.randint(11, 19))
                ventas += 1

            for _ in range(rnd.randint(3, 6)):              # consumo en servicio
                p = rnd.choice(insumos or vendibles)
                if p.stock_actual < 2:
                    continue
                mov = almacen.registrar_movimiento(
                    p, rnd.choice(barberos), CONSUMO, 1,
                    motivo="usado en servicio")
                mov.creado_en = _atras(dia, rnd.randint(11, 19))
                consumos += 1

            if rnd.random() < 0.12:                          # merma, poca y explicada
                p = rnd.choice(productos)
                if p.stock_actual >= 1:
                    mov = almacen.registrar_movimiento(
                        p, rnd.choice(barberos), MERMA, 1,
                        motivo=rnd.choice(MOTIVOS_MERMA))
                    mov.creado_en = _atras(dia, rnd.randint(11, 19))
                    mermas += 1
        db.session.commit()

        # --- LA FUGA: producto que se fue SIN registro ------------------------
        # Se baja el stock real por detrás, a propósito, sin movimiento: es
        # exactamente lo que pasa cuando alguien se lleva producto y no lo
        # apunta. El sistema sigue “cuadrando” consigo mismo.
        faltantes = {}
        for nombre, cantidad in FUGA_OCULTA.items():
            p = Producto.query.filter_by(nombre=nombre).first()
            if p is None:
                continue
            real = max(0, p.stock_actual - cantidad)
            faltantes[p.id] = real
        db.session.commit()

        antes = almacen.resumen_fugas()["total_centavos"]

        # --- El conteo físico que lo destapa ---------------------------------
        conteo = almacen.abrir_conteo(dueno, nota="Conteo del mes — demo")
        db.session.commit()
        for linea in conteo.lineas:
            almacen.guardar_conteo_linea(
                linea, faltantes.get(linea.producto_id, linea.stock_sistema))
        db.session.commit()
        almacen.cerrar_conteo(conteo, dueno)
        conteo.abierto_en = _atras(1, 20)
        conteo.cerrado_en = _atras(1, 21)
        for m in Movimiento.query.filter_by(conteo_id=conteo.id):
            m.creado_en = _atras(1, 21)
        db.session.commit()

        despues = almacen.resumen_fugas()["total_centavos"]

        # --- Cortes cobrados: de aquí vive la barbería ----------------------
        servicios = Servicio.query.filter_by(activo=True).all()
        cobros = 0
        # Desde ayer hacia atrás, NUNCA hoy: la agenda de hoy tiene que quedar
        # vacía para que la reserva que se haga en vivo sea la única que se
        # vea. Sembrar cobros de hoy además ocupaba los huecos, porque una
        # cita cobrada sigue apartando su lugar.
        for dia in range(DIAS - 1, 0, -1):
            fecha = ahora_local() - timedelta(days=dia)
            if fecha.weekday() == 6:
                continue
            # Horas sin repetir por barbero: uno no puede cortarle a dos a la
            # vez, y datos así hacen imposible poner el índice único.
            usadas = set()
            for _ in range(rnd.randint(6, 14)):          # cortes de ese día
                serv = [rnd.choice(servicios)]
                if rnd.random() < 0.25:
                    serv.append(rnd.choice(servicios))
                metodo = rnd.choices(["efectivo", "tarjeta", "transferencia"],
                                     weights=[70, 25, 5])[0]
                total = sum(x.precio_centavos for x in serv)
                # Uno de cada diez lleva descuento: pasa, y es un dato.
                cobrado = total - 5000 if rnd.random() < 0.1 else None
                cita = caja.cobro_directo(
                    rnd.choice(barberos), [x.id for x in serv],
                    barbero_id=rnd.choice(barberos).id,
                    nombre_cliente=rnd.choice(NOMBRES_CLIENTES),
                    cobrado_centavos=cobrado, metodo_pago=metodo)
                libres = [(h, cita.barbero_id) for h in range(11, 20)
                          if (h, cita.barbero_id) not in usadas]
                if not libres:
                    db.session.delete(cita)
                    continue
                hora, _ = rnd.choice(libres)
                usadas.add((hora, cita.barbero_id))
                cita.inicio = fecha.replace(hour=hora, minute=0, second=0,
                                            microsecond=0)
                cita.fin = cita.inicio + timedelta(minutes=sum(x.duracion_min for x in serv))
                cita.cobrado_en = _atras(dia, hora)
                cobros += 1
            db.session.commit()

        corte = caja.corte()
        print(f"""
Demo lista.

  Operación simulada: {DIAS} días
    {cobros} servicios cobrados · {ventas} ventas de producto
    {consumos} consumos · {mermas} mermas explicadas

  Agenda VACÍA a propósito: la reserva que hagas en vivo delante de Ramiro
  tiene que ser la única que se vea.

  LA HISTORIA QUE SE LE CUENTA A RAMIRO:
    Antes de contar, el sistema decía   {antes / 100:>10,.0f} MXN de pérdida
    El conteo físico destapó            {despues / 100:>10,.0f} MXN
    ENTRÓ EN TOTAL                      {corte['total_centavos'] / 100:>10,.0f} MXN
      de servicios                      {corte['servicios_centavos'] / 100:>10,.0f} MXN
      de producto                       {corte['producto_centavos'] / 100:>10,.0f} MXN
    Valor del almacén ahora             {almacen.valor_inventario_centavos() / 100:>10,.0f} MXN

  Entra como ramiro y abre Reportes. ¿No sabes la contraseña?
    .venv/bin/python gestionar.py clave ramiro
""")


if __name__ == "__main__":
    if "--reset" in sys.argv:
        sembrar(reset=True)
        print()
    poblar()
