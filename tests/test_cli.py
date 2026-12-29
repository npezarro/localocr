import io
import json
import shutil
import sys

import pytest

from localocr import cli


def test_text_and_exit_codes(sample, capsys):
    assert cli.main([sample("check.png")]) == 0
    assert "Code: 4827" in capsys.readouterr().out
    assert cli.main(["nothing-here.png"]) == 1
    assert "not found" in capsys.readouterr().err
    assert cli.main(["--copy"]) == 2
    with pytest.raises(SystemExit):
        cli.main(["x.png", "--model", "nope"])


def test_several_inputs_and_a_bad_one(sample, tmp_path, capsys):
    (tmp_path / "bad.png").write_bytes(b"\x89PNG\r\n\x1a\nno")
    assert cli.main([sample("check.png"), str(tmp_path / "bad.png"), sample("sample.pdf"), "--pages", "1"]) == 1
    out, err = capsys.readouterr()
    assert "==> check.png <==" in out and "Invoice 1043" in out and "Delivery note" not in out
    assert "bad.png" in err


def test_out_folder_keeps_same_names_apart(sample, tmp_path):
    for sub in ("a", "b"):
        (tmp_path / sub).mkdir()
        shutil.copy(sample("check.png"), tmp_path / sub / "scan.png")
    out = tmp_path / "out"
    assert cli.main([str(tmp_path / "a"), str(tmp_path / "b"), "--out", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["2-scan.png.ocr.txt", "scan.png.ocr.txt"]


def test_json_from_standard_input(sample, monkeypatch, capsys):
    with open(sample("check.png"), "rb") as f:
        monkeypatch.setattr(sys, "stdin", type("S", (), {"buffer": io.BytesIO(f.read())}))
    assert cli.main(["-", "--format", "json"]) == 0
    page = json.loads(capsys.readouterr().out)["pages"][0]
    assert "4827" in page["text"] and len(page["lines"]) == 2


def test_no_fallback_fails_loudly(sample, capsys):
    args = [sample("check.png"), "--engine", "custom", "--base-url", "http://127.0.0.1:9/v1"]
    assert cli.main(args + ["--no-fallback"]) == 1
    assert "can't reach" in capsys.readouterr().err
    assert cli.main(args) == 0
    out, err = capsys.readouterr()
    assert "4827" in out and "Read on this computer instead" in err
