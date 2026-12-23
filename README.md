# Sistema para barbería

Agenda en línea, caja e **inventario con trazabilidad** para una barbería.
Flask + SQLite, pensado primero para el celular.

🌐 **[produccioneschafas.com](https://produccioneschafas.com)**

![Inventario](capturas/inventario.jpg)

| Reservar | Reportes |
|---|---|
| ![Reservar](capturas/reservar.jpg) | ![Reportes](capturas/reportes.jpg) |

- **Reserva pública** con QR: servicio, profesional, hora y confirmar.
- **Caja:** quién cobró, cuándo, cuánto y cómo pagó; corte del día.
- **Inventario que detecta fugas:** cada movimiento tiene tipo, dueño y hora, y el conteo
  físico es a ciegas.
- **Roles:** administrador, dueño y barbero (el barbero no ve el dinero).
- CSRF en todos los formularios, contraseñas con hash y fotos sin datos de ubicación.

## Arrancar

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python seed.py --reset      # datos de ejemplo; imprime los accesos
./run.sh                              # http://localhost:5000
.venv/bin/python -m pytest            # pruebas
```

En producción son obligatorias `APP_ENV=production` y una `SECRET_KEY` aleatoria.

Nombres, dirección, precios y teléfonos son de ejemplo. Todos los derechos reservados, ver
[`LICENCIA.md`](LICENCIA.md).

---

Hecho por **[Producciones Chafas](https://produccioneschafas.com)** · mira ahí los demás proyectos.
