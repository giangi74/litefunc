import io

from openlambda import InvalidData, Response
from PIL import Image, ImageOps, UnidentifiedImageError


def handler(event, context):
    try:
        width = int(event.params["width"])
        file = event.files["file"].path
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise InvalidData("servono un'immagine nel campo «file» e un numero nel campo «width»") from e
    if not 1 <= width <= 10_000:
        raise InvalidData("width deve essere tra 1 e 10000")
    try:
        image = Image.open(file)
        # MPO is a JPEG with several images, used by some phones: keep the first one
        image_format = "JPEG" if image.format == "MPO" else image.format
        # phone photos are often rotated only in the metadata, which is lost here
        image = ImageOps.exif_transpose(image)
    except (UnidentifiedImageError, OSError) as e:
        raise InvalidData(f"immagine non leggibile: {e}") from e

    height = max(1, round(image.height * width / image.width))
    context.log.info("da %sx%s a %sx%s", *image.size, width, height)
    output = io.BytesIO()
    image.resize((width, height)).save(output, image_format)
    return Response(output.getvalue(), Image.MIME[image_format])
