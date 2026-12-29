"""Upload the downloadable models to this repo's ``models-1`` release (maintainers only; needs gh).

    python scripts/publish_models.py FOLDER

FOLDER holds the .onnx files listed in localocr/models.py, exactly as RapidAI publishes them. Every
file is checked against its hash first. Released copies of the app rely on these files, so never
replace one: a different file gets a new name, or a new release tag."""
import hashlib
import os
import subprocess
import sys
import tempfile
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from localocr import models  # noqa: E402

TAG = models.URL.rstrip("/").rsplit("/", 1)[1]
NOTES = """The optional models for reading on your own computer. **You don't need to download these by hand:** \
in LocalOCR, choose *More models...* next to *Read with* and press *Download*.

For a computer that is never online: copy the files a model needs into the `models` folder of \
LocalOCR's data folder (*More models... > Models folder*).

| Model | Files |
|---|---|
%s

Trained by the PaddleOCR project (PaddlePaddle) and converted to ONNX by \
[RapidAI](https://github.com/RapidAI/RapidOCR). Redistributed unchanged under the Apache License 2.0 (attached)."""


def main(folder):
    for file, (size, digest) in models.FILES.items():
        with open(os.path.join(folder, file), "rb") as f:
            data = f.read()
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            sys.exit("%s isn't the file localocr/models.py describes" % file)
    rows = "\n".join("| %s | %s |" % (m.title, ", ".join("`%s`" % f for f in m.files if f in models.FILES))
                     for m in models.CATALOGUE if m.files and m.bytes)
    with tempfile.TemporaryDirectory() as tmp:
        licence = os.path.join(tmp, "LICENSE-models.txt")
        urllib.request.urlretrieve("https://www.apache.org/licenses/LICENSE-2.0.txt", licence)
        files = [os.path.join(folder, f) for f in models.FILES] + [licence]
        subprocess.run(["gh", "release", "create", TAG, "--latest=false", "--title", "Models for reading on this computer",
                        "--notes", NOTES % rows] + files, check=True)


if __name__ == "__main__":
    main(sys.argv[1])
