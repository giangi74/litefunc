import io

from openlambda import InvalidData, Response
from PIL import Image, ImageOps, UnidentifiedImageError


def handler(event, context):
    try:
        width = int(event.params["width"])
        file = event.files["file"].path
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise InvalidData("an image in the field “file” and a number in the field “width” are required") from e
    if not 1 <= width <= 10_000:
        raise InvalidData("width must be between 1 and 10000")
    try:
        image = Image.open(file)
        # MPO is a JPEG with several images, used by some phones: keep the first one
        image_format = "JPEG" if image.format == "MPO" else image.format
        # phone photos are often rotated only in the metadata, which is lost here
        image = ImageOps.exif_transpose(image)
    except (UnidentifiedImageError, OSError) as e:
        raise InvalidData(f"unreadable image: {e}") from e

    height = max(1, round(image.height * width / image.width))
    context.log.info("from %sx%s to %sx%s", *image.size, width, height)
    output = io.BytesIO()
    image.resize((width, height)).save(output, image_format)
    return Response(output.getvalue(), Image.MIME[image_format])
