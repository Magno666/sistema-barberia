"""Subida de imágenes. Adaptado de barberia-qr, que ya lo tenía resuelto.

Tres decisiones que no son obvias y por eso se documentan:
  1. La extensión NO prueba nada: un .jpg puede traer cualquier cosa adentro.
     Que Pillow lo abra de verdad es la única comprobación que vale.
  2. Se borran los metadatos al guardar. Ahí es donde el celular mete las
     coordenadas GPS de dónde se tomó la foto: publicarlas sería decir desde
     dónde trabaja Ramiro.
  3. Nombre aleatorio, no el del archivo. Un nombre repetido pisaría la foto
     anterior sin avisar; un uuid nunca choca.
"""
import os
import uuid

from PIL import Image, ImageOps
from werkzeug.utils import secure_filename

EXT_PERMITIDAS = {"jpg", "jpeg", "png", "webp", "heic", "gif"}
LADO_MAX = 1600
CALIDAD_JPEG = 82

SUBIDAS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "static", "uploads")


class ErrorImagen(Exception):
    """Problema que el usuario puede corregir: se muestra, no revienta."""


def guardar(archivo):
    """Devuelve el nombre guardado, o None si no se mandó archivo."""
    if not archivo or not archivo.filename:
        return None

    ext = archivo.filename.rsplit(".", 1)[-1].lower() if "." in archivo.filename else ""
    if ext not in EXT_PERMITIDAS:
        raise ErrorImagen(f"Formato no permitido: .{ext}")

    try:
        img = Image.open(archivo.stream)
        img.load()
    except Exception:
        raise ErrorImagen("Eso no es una imagen que yo pueda leer.")

    # Las fotos de celular traen la rotación en el EXIF, no en los píxeles:
    # sin esto una foto vertical se ve acostada.
    img = ImageOps.exif_transpose(img)
    img.thumbnail((LADO_MAX, LADO_MAX), Image.LANCZOS)   # sólo encoge, nunca estira

    transparente = img.mode in ("RGBA", "LA") or (
        img.mode == "P" and "transparency" in img.info)

    os.makedirs(SUBIDAS, exist_ok=True)
    if transparente:
        nombre = f"{uuid.uuid4().hex}.png"
        img.convert("RGBA").save(
            os.path.join(SUBIDAS, secure_filename(nombre)), "PNG", optimize=True)
    else:
        nombre = f"{uuid.uuid4().hex}.jpg"
        img.convert("RGB").save(
            os.path.join(SUBIDAS, secure_filename(nombre)), "JPEG",
            quality=CALIDAD_JPEG, optimize=True, progressive=True)
    return nombre


def borrar(nombre):
    """Quita el archivo del disco. Silencioso si ya no está."""
    if not nombre:
        return
    ruta = os.path.join(SUBIDAS, secure_filename(nombre))
    try:
        os.remove(ruta)
    except OSError:
        pass
