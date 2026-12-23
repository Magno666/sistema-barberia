"""Los datos del negocio, el horario, la galería y el QR.

Todo el contenido vive en la BASE, no en el código: Ramiro lo edita sin que
nadie toque un archivo, y el día que esto se le venda a otra barbería se
entrega en blanco y el dueño la carga.
"""
import io
from types import SimpleNamespace

import qrcode
from flask import (Blueprint, flash, redirect, render_template, request,
                   send_file, url_for)

import imagenes
from auth import solo_dueno, usuario_actual
from models import DIAS, Ajustes, Foto, Horario, db
from util import ErrorDato, a_entero, texto_limpio

bp = Blueprint("negocio", __name__, url_prefix="/panel/negocio")


@bp.route("/", methods=["GET", "POST"])
@solo_dueno
def inicio():
    a = Ajustes.obtener()
    if request.method == "POST":
        try:
            a.nombre = texto_limpio(request.form.get("nombre"), "El nombre", 120)
            for campo, etiqueta, largo in [("eslogan", "El eslogan", 200),
                                           ("zona", "La zona", 120),
                                           ("direccion", "La dirección", 200),
                                           ("telefono", "El teléfono", 30),
                                           ("whatsapp", "El WhatsApp", 30),
                                           ("rating", "La calificación", 10)]:
                setattr(a, campo, texto_limpio(request.form.get(campo), etiqueta,
                                               largo, obligatorio=False))
            a.resenas = a_entero(request.form.get("resenas"), "Las reseñas",
                                 minimo=0, permitir_vacio=True) or 0
            a.paso_agenda_min = a_entero(request.form.get("paso_agenda_min"),
                                         "La rejilla de horarios", minimo=5)

            # Las dos imágenes se guardan PRIMERO y las viejas se borran
            # DESPUÉS del commit. Antes se borraba la anterior en cuanto la
            # nueva estaba en disco: si la segunda imagen fallaba la
            # validación, el rollback devolvía el nombre de la vieja —cuyo
            # archivo ya no existía— y el logo quedaba roto para siempre.
            a_borrar = []
            for campo in ("logo", "portada"):
                nueva = imagenes.guardar(request.files.get(campo))
                if nueva:
                    anterior = getattr(a, campo)
                    setattr(a, campo, nueva)
                    if anterior:
                        a_borrar.append(anterior)

            db.session.commit()
            for viejo in a_borrar:
                imagenes.borrar(viejo)
            flash("Datos del negocio actualizados.", "ok")
            return redirect(url_for("negocio.inicio"))
        except (ErrorDato, imagenes.ErrorImagen) as e:
            db.session.rollback()
            flash(str(e), "error")

    return render_template("negocio.html", ajustes=a, usuario=usuario_actual())


# --- Horario ------------------------------------------------------------------

@bp.route("/horario", methods=["GET", "POST"])
@solo_dueno
def horario():
    filas = {h.dia: h for h in Horario.query.all()}
    for d in range(7):
        if d not in filas:
            filas[d] = Horario(dia=d, abre="10:00", cierra="20:00", cerrado=(d == 6))
            db.session.add(filas[d])
    db.session.commit()

    if request.method == "POST":
        # Se valida ANTES de guardar nada. Sin esto, un "1000" en vez de
        # "10:00" —o un cierre antes de la apertura— se guardaba tan contento,
        # Ramiro veía "Horario guardado" en verde, y ese día dejaba de ofrecer
        # horas para siempre sin un solo error en ninguna parte.
        errores = []
        propuesto = {}
        for d in range(7):
            cerrado = request.form.get(f"cerrado_{d}") == "si"
            campos = {c: (request.form.get(f"{c}_{d}") or "").strip()
                      for c in ("abre", "cierra", "descanso_inicio", "descanso_fin")}
            propuesto[d] = (cerrado, campos)
            if cerrado:
                continue
            for etiqueta, clave in (("apertura", "abre"), ("cierre", "cierra")):
                if Horario.a_minutos(campos[clave]) is None:
                    errores.append(f"{DIAS[d]}: la {etiqueta} «{campos[clave]}» "
                                   f"no es una hora válida (usa 10:00).")
            abre, cierra = (Horario.a_minutos(campos["abre"]),
                            Horario.a_minutos(campos["cierra"]))
            if abre is not None and cierra is not None and cierra <= abre:
                errores.append(f"{DIAS[d]}: cierra a las {campos['cierra']} y abre "
                               f"a las {campos['abre']}. Revisa el orden.")
            di, df = (Horario.a_minutos(campos["descanso_inicio"]),
                      Horario.a_minutos(campos["descanso_fin"]))
            if bool(campos["descanso_inicio"]) != bool(campos["descanso_fin"]):
                errores.append(f"{DIAS[d]}: el descanso necesita hora de inicio "
                               f"y de fin, o ninguna de las dos.")
            elif campos["descanso_inicio"] and (di is None or df is None):
                # Faltaba esta rama: con las DOS mal escritas ("1400"/"1600")
                # no entraba a ninguna comprobación, se guardaba en verde, y el
                # descanso desaparecía de la agenda sin decir nada.
                malas = [campos[c] for c, v in (("descanso_inicio", di),
                                                ("descanso_fin", df)) if v is None]
                errores.append(f"{DIAS[d]}: el descanso «{'» y «'.join(malas)}» "
                               f"no es una hora válida (usa 14:00).")
            elif di is not None and df is not None:
                if df <= di:
                    errores.append(f"{DIAS[d]}: el descanso termina antes de empezar.")
                elif abre is not None and cierra is not None and not (abre < di < df < cierra):
                    errores.append(f"{DIAS[d]}: el descanso queda fuera del horario "
                                   f"y no haría nada.")

        if errores:
            for e in errores[:5]:
                flash(e, "error")
            # Se devuelve LO QUE ESCRIBIÓ, no lo que había guardado: si no,
            # por un dedazo en un día había que reteclear la semana entera.
            #
            # En objetos SUELTOS, no en las filas del ORM. Rellenar las filas
            # las deja sucias y SQLAlchemy las guarda sola en la siguiente
            # consulta: el horario que se acababa de rechazar terminaba escrito
            # igual. Se comprobó que pasaba.
            eco = [SimpleNamespace(dia=d, cerrado=propuesto[d][0], **propuesto[d][1])
                   for d in range(7)]
            return render_template("horario.html", usuario=usuario_actual(),
                                   filas=eco, dias=DIAS)

        for d in range(7):
            cerrado, campos = propuesto[d]
            h = filas[d]
            h.cerrado = cerrado
            for clave, valor in campos.items():
                setattr(h, clave, valor)
        db.session.commit()
        flash("Horario guardado. La agenda ya lo está usando.", "ok")
        return redirect(url_for("negocio.horario"))

    return render_template("horario.html", usuario=usuario_actual(),
                           filas=[filas[d] for d in range(7)], dias=DIAS)


# --- Galería ------------------------------------------------------------------

@bp.route("/galeria", methods=["GET", "POST"])
@solo_dueno
def galeria():
    if request.method == "POST":
        try:
            archivo = request.files.get("foto")
            nombre = imagenes.guardar(archivo)
            if nombre is None:
                raise ErrorDato("No elegiste ninguna foto.")
            siguiente = (db.session.query(db.func.max(Foto.orden)).scalar() or 0) + 1
            db.session.add(Foto(
                archivo=nombre, orden=siguiente,
                titulo=texto_limpio(request.form.get("titulo"), "El título", 120,
                                    obligatorio=False),
                subida_por_id=usuario_actual().id))
            db.session.commit()
            flash("Foto subida.", "ok")
        except (ErrorDato, imagenes.ErrorImagen) as e:
            db.session.rollback()
            flash(str(e), "error")
        return redirect(url_for("negocio.galeria"))

    return render_template("galeria.html", usuario=usuario_actual(),
                           fotos=Foto.query.order_by(Foto.orden).all())


@bp.route("/galeria/<int:fid>/borrar", methods=["POST"])
@solo_dueno
def borrar_foto(fid):
    f = db.get_or_404(Foto, fid)
    archivo = f.archivo
    db.session.delete(f)
    db.session.commit()
    imagenes.borrar(archivo)        # el disco después de la base: si falla, no deja huérfano el registro
    flash("Foto quitada.", "ok")
    return redirect(url_for("negocio.galeria"))


# --- QR -----------------------------------------------------------------------

@bp.route("/qr")
@solo_dueno
def qr():
    return render_template("qr.html", usuario=usuario_actual(),
                           url_sitio=request.url_root)


@bp.route("/qr.png")
@solo_dueno
def qr_png():
    """El QR codifica la raíz TAL COMO SE ESTÁ SIRVIENDO ahora mismo.

    No una constante escrita a mano: en local sale http://127.0.0.1:5000 y en
    cuanto esto viva en el subdominio real, el mismo QR (regenerado) apunta
    solo, sin tocar código.
    """
    img = qrcode.make(request.url_root, box_size=12, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png", as_attachment=True,
                     download_name="qr-reserva.png")
