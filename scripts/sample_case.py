"""A made-up case file to try the Paralegal on: python scripts/sample_case.py FOLDER [LONG.txt]
LONG.txt is added as a long PDF, to see how that goes. Every person, company, place and event in it is invented. Needs reportlab."""
import html
import os
import shutil
import sys

import pypdfium2
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

STYLES = getSampleStyleSheet()
BODY = ParagraphStyle("body", parent=STYLES["Normal"], fontName="Times-Roman", fontSize=11, leading=15, spaceAfter=9)


def pdf(name, title, paragraphs, table=None):
    flow = [Paragraph(title, STYLES["Heading2"])] + [Paragraph(p, BODY) for p in paragraphs]
    if table:
        flow += [Spacer(1, 8), Table(table, colWidths=[230, 90, 90])]
    SimpleDocTemplate(name, pagesize=(612, 792), leftMargin=72, rightMargin=72, topMargin=72, bottomMargin=72).build(flow)


def scan(name, tilt, *content):
    pdf("scan.pdf", *content)
    with pypdfium2.PdfDocument("scan.pdf") as doc:
        image = doc[0].render(scale=130 / 72).to_pil().convert("L")
    image = image.rotate(tilt, fillcolor=250, resample=Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(0.5))
    image.save(name, quality=70)
    os.remove("scan.pdf")


def screenshot(name, lines, width=1000):
    image = Image.new("RGB", (width, 60 + 34 * len(lines)), "white")
    draw = ImageDraw.Draw(image)
    for n, line in enumerate(lines):
        draw.text((30, 30 + 34 * n), line, fill="#222222", font=ImageFont.load_default(20))
    image.save(name)


def main(folder, long=None):
    os.makedirs(folder, exist_ok=True)
    if long:
        with open(long, encoding="utf-8") as f:
            paragraphs = [" ".join(p.split()) for p in f.read().split("\n\n") if p.strip()]
        pdf(os.path.join(folder, "scan_all.pdf"), html.escape(paragraphs[0]), map(html.escape, paragraphs[1:]))
    os.chdir(folder)
    pdf("doc1.pdf", "COMMERCIAL LEASE AGREEMENT", [
        "This Lease is made on February 1, 2024 between Harbourline Properties LLC (the Landlord) and Copper Kettle "
        "Bakery Inc. (the Tenant) for the premises at 88 Wharf Street, Unit 3, Port Ellery.",
        "1. Term. The term is five years, beginning March 1, 2024 and ending February 28, 2029.",
        "2. Rent. The Tenant shall pay monthly rent of $4,850, due on the first day of each month. A late fee of 5% "
        "applies to any amount more than ten days late.",
        "3. Deposit. The Tenant has paid a security deposit of $9,700, which the Landlord shall return within 30 days "
        "after the end of the term, less the cost of any damage beyond ordinary wear.",
        "4. Repairs. The Landlord shall keep the roof, the structure and the plumbing in good repair and shall begin "
        "urgent repairs within 72 hours of written notice. If the Landlord fails to do so, the Tenant may make the "
        "repair and deduct its reasonable cost from the rent.",
        "5. Use. The Tenant shall use the premises only as a bakery and cafe.",
        "6. Insurance. The Tenant shall carry liability insurance of at least $1,000,000 and name the Landlord as an "
        "additional insured.",
        "7. Default. If the Tenant fails to pay rent within ten days after written notice, the Landlord may terminate "
        "this Lease.",
        "8. Notices. Notices must be in writing and delivered by hand, by courier or by email to the addresses below.",
        "9. Governing law. This Lease is governed by the laws of the State of Ellery. The parties shall attempt "
        "mediation before filing any action.",
        "Signed: Martin Oakes, for Harbourline Properties LLC. Signed: Lena Brandt, President, Copper Kettle Bakery "
        "Inc."])
    screenshot("Screenshot 2024-06-03 at 08.12.44.png", [
        "From: Lena Brandt <lena@copperkettle.example>", "To: Martin Oakes <moakes@harbourline.example>",
        "Date: Mon, June 3, 2024 at 8:09 AM", "Subject: URGENT water leak in the kitchen ceiling", "", "Martin,",
        "Water has been coming through the kitchen ceiling since Saturday night. It is",
        "dripping on the main oven and we had to close today. This is written notice under",
        "section 4 of the lease. Please send a plumber right away. Every day we are closed",
        "costs us about $1,900 in sales.", "", "Lena"])
    screenshot("IMG_2231.png", [
        "From: Martin Oakes <moakes@harbourline.example>", "To: Lena Brandt <lena@copperkettle.example>",
        "Date: Fri, June 7, 2024 at 4:51 PM", "Subject: RE: URGENT water leak in the kitchen ceiling", "", "Lena,",
        "I was travelling and only saw this now. Our plumber is booked until the 20th.",
        "I know the pipe above unit 3 is old, we had the same problem with the last",
        "tenant. Put a bucket under it for now.", "", "Martin"])
    scan("scan0004.jpg", 0.6, "INVOICE No. 7731", [
        "Tidewater Plumbing Co., 14 Dock Road, Port Ellery",
        "Bill to: Copper Kettle Bakery Inc., 88 Wharf Street, Unit 3",
        "Date: June 10, 2024. Payment due within 15 days.",
        "Emergency repair of a corroded supply pipe above the kitchen ceiling."],
        [["Description", "Hours", "Amount"], ["Emergency call-out", "1", "$250.00"],
         ["Pipe replacement", "6", "$1,140.00"], ["Materials", "", "$385.50"], ["Total", "", "$1,775.50"]])
    shutil.copy("scan0004.jpg", "scan0004 (1).jpg")
    scan("scan0009.jpg", -0.8, "PROPERTY INSPECTION REPORT", [
        "Prepared by: Ellery Building Inspections. Inspector: Tomas Reyes. Inspection date: June 18, 2024.",
        "Property: 88 Wharf Street, Unit 3, Port Ellery.",
        "Findings: The ceiling above the main oven shows water staining over about 40 square feet. The copper supply "
        "line had corroded over a long period, estimated at three years or more. Mould is present behind the north "
        "wall.",
        "Conclusion: The damage results from lack of maintenance of the building's plumbing and not from the tenant's "
        "use of the premises. Remediation of the mould is recommended before the kitchen is used again."])
    pdf("notice final v2.pdf", "NOTICE OF DEFAULT", [
        "August 15, 2024", "To: Copper Kettle Bakery Inc., attention Lena Brandt",
        "You are in default under section 2 of the Lease dated February 1, 2024. The rent for July 2024 was paid short "
        "by $1,775.50. You must pay this amount, plus a late fee of $88.78, within ten days of this notice. If you do "
        "not, Harbourline Properties LLC will terminate the Lease and take back possession of the premises.",
        "We do not accept that you were entitled to deduct the cost of repairs that we did not approve.",
        "Martin Oakes, Harbourline Properties LLC"])
    screenshot("IMG_2290.png", [
        "Tomas (inspector)", "Jun 19, 2024", "", "Hi Lena, report is attached. Between us, I told Harbourline about",
        "that pipe in 2022 when I inspected the building for them. They have", "a copy of that report too.", "",
        "Lena: Really? Can you send me the 2022 report?", "", "Yes, will look for it tonight."], 820)
    pdf("filing.pdf", "IN THE SUPERIOR COURT OF ELLERY, COUNTY OF PORT ELLERY", [
        "Case No. 24-CV-01983. Filed October 11, 2024.",
        "COPPER KETTLE BAKERY INC., Plaintiff, v. HARBOURLINE PROPERTIES LLC, Defendant.",
        "COMPLAINT FOR BREACH OF CONTRACT AND NEGLIGENCE",
        "1. Plaintiff leases the premises at 88 Wharf Street, Unit 3, under a written lease dated February 1, 2024.",
        "2. On June 1, 2024 a supply pipe burst above Plaintiff's kitchen. Plaintiff gave written notice on June 3, "
        "2024. Defendant did not begin repairs within 72 hours as section 4 of the lease requires.",
        "3. Plaintiff's bakery was closed for 17 days. Plaintiff lost sales of $32,300 and paid $1,775.50 for the "
        "repair.",
        "4. Defendant knew or should have known that the pipe was corroded.",
        "WHEREFORE Plaintiff demands judgment for $34,075.50, costs and interest, and a declaration that the notice of "
        "default dated August 15, 2024 is void. Plaintiff demands a trial by jury.",
        "Priya Nair, Attorney for Plaintiff. A response is due within 28 days of service."])
    screenshot("menu.png", [
        "Sunset Pizza  -  Friday specials", "", "Margherita            $11", "Four cheese           $13",
        "Garlic bread           $5", "Open until 11 pm. Free delivery over $30."], 700)


if __name__ == "__main__":
    main(*sys.argv[1:])
