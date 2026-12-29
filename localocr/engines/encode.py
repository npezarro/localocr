"""PIL image -> bytes an online service accepts."""
import base64
import io

MAX_EDGE = 2576  # the most detail Claude models use; others shrink on their side
MAX_BYTES = 4_500_000  # services cap one image at about 5 MB


def encode(image, max_edge=MAX_EDGE, max_bytes=MAX_BYTES):
    """-> (bytes, media type). PNG when it fits (crisp text), else high-quality JPEG."""
    from PIL import Image

    if max(image.size) > max_edge:
        scale = max_edge / max(image.size)
        image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                             Image.LANCZOS)
    buf = io.BytesIO()
    image.save(buf, "PNG", optimize=False)
    if buf.tell() <= max_bytes:
        return buf.getvalue(), "image/png"
    for quality in (92, 85, 75, 60):
        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=quality, subsampling=0)
        if buf.tell() <= max_bytes:
            break
    return buf.getvalue(), "image/jpeg"


def b64(data):
    return base64.b64encode(data).decode("ascii")


def data_url(data, media_type):
    return "data:%s;base64,%s" % (media_type, b64(data))
