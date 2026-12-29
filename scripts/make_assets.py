"""Draw the icon (assets/) and the sample files (samples/). Needs Pillow and reportlab.
The macOS .icns is made in CI from icon.png with Apple's iconutil."""
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
S = 1024


def font(size, mono=False):
    name = "DejaVuSansMono.ttf" if mono else "DejaVuSans.ttf"
    return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/" + name, size)


def icon():
    """Rounded gradient square, viewfinder corners, lines of text with one being read."""
    grad = Image.new("RGBA", (1, S))
    top, bottom = (124, 140, 255), (74, 60, 200)
    for y in range(S):
        t = y / (S - 1)
        grad.putpixel((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((102, 102, S - 102, S - 102), radius=225, fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(grad.resize((S, S)), (0, 0), mask)
    d = ImageDraw.Draw(img)
    a, b, arm, w = 262, S - 262, 120, 46
    for x, sx in ((a, 1), (b, -1)):
        for y, sy in ((a, 1), (b, -1)):
            for end in ((x + sx * arm, y), (x, y + sy * arm)):
                d.line((x, y) + end, fill="white", width=w)
                for cx, cy in ((x, y), end):
                    d.ellipse((cx - w / 2, cy - w / 2, cx + w / 2, cy + w / 2), fill="white")
    for y, right, colour in ((412, 660, (255, 255, 255, 170)), (512, 690, "white"), (612, 580, (255, 255, 255, 170))):
        h = 27
        if colour == "white":
            d.rounded_rectangle((334, y - h, right, y + h), radius=h, fill=colour)
        else:
            layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            ImageDraw.Draw(layer).rounded_rectangle((334, y - h, right, y + h), radius=h, fill=colour)
            img.alpha_composite(layer)
            d = ImageDraw.Draw(img)
    return img


def check():
    img = Image.new("RGB", (640, 200), "white")
    d = ImageDraw.Draw(img)
    d.text((36, 34), "LocalOCR test picture", font=font(34), fill=(25, 25, 30))
    d.text((36, 104), "Code: 4827", font=font(44), fill=(25, 25, 30))
    return img


def receipt():
    """A made-up receipt, slightly turned and soft, like a phone photo."""
    img = Image.new("RGB", (760, 900), (252, 251, 247))
    d = ImageDraw.Draw(img)
    d.text((250, 50), "CORNER CAFE", font=font(36), fill=(40, 40, 40))
    d.text((270, 105), "12 Example Street", font=font(22), fill=(40, 40, 40))
    y = 190
    for name, qty, price in (("Item", "Qty", "Price"), ("Flat white", "2", "9.00"), ("Banana bread", "1", "4.50"),
                             ("Orange juice", "1", "5.25"), ("Subtotal", "", "18.75"), ("Tax", "", "1.64"),
                             ("Total", "", "20.39")):
        for x, text in ((70, name), (430, qty), (570, price)):
            d.text((x, y), text, font=font(28, True), fill=(40, 40, 40))
        y += 72
    d.text((70, y + 30), "Thank you, see you again!", font=font(24), fill=(40, 40, 40))
    paper = Image.new("RGB", (900, 1040), (96, 84, 74))
    turned = img.rotate(2.2, expand=True, resample=Image.BICUBIC, fillcolor=(96, 84, 74))
    paper.paste(turned, ((900 - turned.width) // 2, (1040 - turned.height) // 2))
    return paper.filter(ImageFilter.GaussianBlur(0.7))


def pdf(path):
    from io import BytesIO

    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(path, pagesize=(595, 842), invariant=1)
    c.setTitle("LocalOCR sample")
    c.setFont("Helvetica-Bold", 20)
    c.drawString(72, 760, "Invoice 1043")
    c.setFont("Helvetica", 12)
    for n, line in enumerate(("This page contains real text, so it is copied exactly and instantly.",
                              "The next page is a picture of text, like a scan, so it is read with OCR.")):
        c.drawString(72, 720 - n * 20, line)
    c.showPage()
    scan = Image.new("L", (1240, 1754), 250)
    d = ImageDraw.Draw(scan)
    d.text((150, 170), "Delivery note", font=font(56), fill=30)
    for n, line in enumerate(("Received in good condition:", "3 boxes of printer paper", "1 desk lamp",
                              "Signed at the front desk on 14 May")):
        d.text((150, 300 + n * 64), line, font=font(34), fill=30)
    data = BytesIO()
    scan.save(data, "JPEG", quality=80)
    data.seek(0)
    c.drawImage(ImageReader(data), 0, 0, 595, 842)
    c.showPage()
    c.save()


if __name__ == "__main__":
    os.makedirs(os.path.join(ROOT, "assets"), exist_ok=True)
    os.makedirs(os.path.join(ROOT, "samples"), exist_ok=True)
    big = icon()
    big.save(os.path.join(ROOT, "assets", "icon.png"), optimize=True)
    big.save(os.path.join(ROOT, "assets", "icon.ico"),
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    check().save(os.path.join(ROOT, "samples", "check.png"), optimize=True)
    receipt().save(os.path.join(ROOT, "samples", "receipt.jpg"), quality=85)
    pdf(os.path.join(ROOT, "samples", "sample.pdf"))
