"""Validación y normalización de la captura enviada por el dispositivo junto con la medición."""
import base64
import binascii
import hashlib
import io

from django.conf import settings

FORMATOS_ACEPTADOS = {"JPEG", "PNG"}


class CapturaInvalida(ValueError):
    pass


def procesar_captura(texto_b64):
    """base64 (JPEG o PNG) -> dict con la imagen recodificada a JPEG. Lanza CapturaInvalida si algo no cuadra."""
    from PIL import Image, UnidentifiedImageError

    if not isinstance(texto_b64, str) or not texto_b64:
        raise CapturaInvalida("captura_b64 debe ser texto base64")
    if len(texto_b64) > settings.CAPTURA_MAX_BYTES * 4 // 3 + 4:
        raise CapturaInvalida("La captura supera el tamaño máximo")
    try:
        crudo = base64.b64decode(texto_b64, validate=True)
    except (binascii.Error, ValueError):
        raise CapturaInvalida("captura_b64 no es base64 válido")
    Image.MAX_IMAGE_PIXELS = settings.CAPTURA_MAX_PIXELES          # evita "bombas de descompresión"
    try:
        with Image.open(io.BytesIO(crudo)) as img:
            if img.format not in FORMATOS_ACEPTADOS:
                raise CapturaInvalida("Formato no permitido (solo JPEG o PNG)")
            img.verify()                                           # detecta archivos truncados o corruptos
        with Image.open(io.BytesIO(crudo)) as img:
            img = img.convert("RGB")
            img.thumbnail((settings.CAPTURA_MAX_LADO, settings.CAPTURA_MAX_LADO))
            salida = io.BytesIO()
            img.save(salida, "JPEG", quality=82, optimize=False)   # recodificar: descarta metadatos (EXIF) y extras
            ancho, alto = img.size
    except CapturaInvalida:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError):
        raise CapturaInvalida("La captura no es una imagen válida")
    datos = salida.getvalue()
    return {"imagen": datos, "ancho": ancho, "alto": alto, "bytes": len(datos),
            "sha256": hashlib.sha256(datos).hexdigest()}
