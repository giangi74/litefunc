import io

from openlambda import DatiNonValidi, Risposta
from PIL import Image, ImageOps, UnidentifiedImageError


def handler(event, context):
    try:
        larghezza = int(event.parametri["larghezza"])
        file = event.file["file"].percorso
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise DatiNonValidi("servono un'immagine nel campo «file» e un numero nel campo «larghezza»") from e
    if not 1 <= larghezza <= 10_000:
        raise DatiNonValidi("la larghezza deve essere tra 1 e 10000")
    try:
        immagine = Image.open(file)
        # MPO è un JPEG con più immagini, usato da alcuni telefoni: si tiene la prima
        formato = "JPEG" if immagine.format == "MPO" else immagine.format
        # le foto dei telefoni sono spesso girate solo nei metadati, che qui si perdono
        immagine = ImageOps.exif_transpose(immagine)
    except (UnidentifiedImageError, OSError) as e:
        raise DatiNonValidi(f"immagine non leggibile: {e}") from e

    altezza = max(1, round(immagine.height * larghezza / immagine.width))
    context.log.info("da %sx%s a %sx%s", *immagine.size, larghezza, altezza)
    uscita = io.BytesIO()
    immagine.resize((larghezza, altezza)).save(uscita, formato)
    return Risposta(uscita.getvalue(), Image.MIME[formato])
