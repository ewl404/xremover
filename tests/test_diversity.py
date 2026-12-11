"""Memória das passadas: a mesma origem nunca repete a "cara" de uma saída anterior."""
import itertools
import json
from pathlib import Path

import pytest

from xremover import diversity
from xremover.diversity import VariationHistory, source_key
from xremover.runner import FileRunner

from .conftest import _gen


def _photo(ffmpeg, media_dir):
    return _gen(ffmpeg, ["-f", "lavfi", "-i", "mandelbrot=s=540x675:end_pts=1",
                         "-frames:v", "1", "-q:v", "2"], media_dir / "diversidade.jpg")


def _run_n(tools, src, tmp_path, n, level="media", ext=".jpg", **kw):
    runner = FileRunner(*tools)
    hashes = []
    for i in range(n):
        dst = tmp_path / f"out {i}{ext}"
        res = runner.run(src, dst, "image", lambda _p: None, visible_level=level, **kw)
        assert res.ok, res.error
        hashes.append(diversity.file_phash(tools[0], dst))
    return runner, hashes


def test_every_pass_is_new(tools, media_dir, tmp_path):
    """Garantia: 12 passadas da mesma origem, todas a >= MIN_DISTANCE entre si e da origem."""
    src = _photo(tools[0], media_dir)
    runner, outs = _run_n(tools, src, tmp_path, 12)
    need = diversity.MIN_DISTANCE["media"]
    orig = diversity.file_phash(tools[0], src)
    assert min(ham_int(a, b) for a, b in itertools.combinations(outs, 2)) >= need
    assert min(ham_int(orig, h) for h in outs) >= need
    # O que foi gravado no histórico é o pHash do arquivo final, não o da prévia.
    saved = json.loads(Path(runner.history.path).read_text("utf-8"))
    assert next(iter(saved.values())) == outs


def ham_int(a, b):
    return bin(a ^ b).count("1")


def test_exhausted_never_delivers_repeat(tools, media_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(diversity, "MIN_DISTANCE", {"leve": 64, "media": 64, "forte": 64})
    monkeypatch.setattr(diversity, "MAX_BATCHES", 1)
    monkeypatch.setattr(diversity, "MIN_BATCHES", 1)
    import xremover.runner as runner_mod
    monkeypatch.setattr(runner_mod, "MIN_DISTANCE", diversity.MIN_DISTANCE)
    src = _photo(tools[0], media_dir)
    runner = FileRunner(*tools)
    dst = tmp_path / "x.jpg"
    res = runner.run(src, dst, "image", lambda _p: None, visible_level="leve")
    assert not res.ok and "não há mais variação nova" in res.error
    assert not dst.exists() and list(tmp_path.iterdir()) == []  # nem temporários
    assert not Path(runner.history.path).exists()


def test_level_goes_up_when_exhausted(tools, media_dir, tmp_path, monkeypatch):
    import xremover.runner as runner_mod
    table = {"leve": 64, "media": 2, "forte": 2}  # Leve impossível -> sobe para Média
    monkeypatch.setattr(runner_mod, "MIN_DISTANCE", table)
    monkeypatch.setattr(diversity, "MAX_BATCHES", 1)
    monkeypatch.setattr(diversity, "MIN_BATCHES", 1)
    src = _photo(tools[0], media_dir)
    res = FileRunner(*tools).run(src, tmp_path / "x.jpg", "image", lambda _p: None,
                                 visible_level="leve")
    assert res.ok, res.error


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_effect_images_also_new(qapp, tools, media_dir, tmp_path):
    from xremover.effects import EffectParams, render_overlay_png
    src = _photo(tools[0], media_dir)
    p = EffectParams(enabled=True)
    ov = tmp_path / "ov.png"
    assert render_overlay_png(src, ov, p)
    outdir = tmp_path / "out"
    outdir.mkdir()
    _, outs = _run_n(tools, src, outdir, 6, effect=p, overlay_path=ov)
    assert min(ham_int(a, b) for a, b in itertools.combinations(outs, 2)) >= 4


def test_history_survives_new_runner(tools, media_dir, tmp_path):
    src = _photo(tools[0], media_dir)
    for i in range(2):  # cada passada com um runner novo, como abrir o app de novo
        assert FileRunner(*tools).run(src, tmp_path / f"o{i}.jpg", "image", lambda _p: None,
                                      visible_level="leve").ok
    key = source_key(src, mirror=False)
    assert len(VariationHistory().get(key)) == 2


def test_key_by_content_not_name(tmp_path):
    a, b = tmp_path / "a.jpg", tmp_path / "outro nome.jpg"
    a.write_bytes(b"x" * 100)
    b.write_bytes(b"x" * 100)
    assert source_key(a, False) == source_key(b, False) != source_key(a, True)


def test_check_failure_delivers_nothing(tools, media_dir, tmp_path, monkeypatch):
    """Sem conseguir verificar, não entrega: a garantia vale mais que o arquivo."""
    def boom(*_a, **_k):
        raise RuntimeError("ffmpeg quebrou na prévia")
    monkeypatch.setattr(diversity, "preview_hashes", boom)
    src = _photo(tools[0], media_dir)
    runner = FileRunner(*tools)
    res = runner.run(src, tmp_path / "x.jpg", "image", lambda _p: None, visible_level="media")
    assert not res.ok and "garantir" in res.error
    assert list(tmp_path.iterdir()) == []
    assert not Path(runner.history.path).exists()


def test_history_caps(tmp_path, monkeypatch):
    monkeypatch.setattr(diversity, "MAX_PER_SOURCE", 3)
    monkeypatch.setattr(diversity, "MAX_SOURCES", 2)
    h = VariationHistory(tmp_path / "h.json")
    for v in range(5):
        h.add("a", v)
    h.add("b", 1)
    h.add("c", 1)
    fresh = VariationHistory(tmp_path / "h.json")
    assert fresh.get("a") == [] and fresh.get("b") == [1] and fresh.get("c") == [1]
    h2 = VariationHistory(tmp_path / "h2.json")
    for v in range(5):
        h2.add("a", v)
    assert h2.get("a") == [2, 3, 4]


def test_corrupt_history_is_ignored(tmp_path):
    p = tmp_path / "h.json"
    p.write_text("{isso não é json", "utf-8")
    h = VariationHistory(p)
    assert h.get("x") == []
    h.add("x", 7)
    assert VariationHistory(p).get("x") == [7]


def test_video_uses_history(tools, sample_video, tmp_path):
    runner = FileRunner(*tools)
    assert runner.run(sample_video, tmp_path / "v.mp4", "video", lambda _p: None,
                      visible_level="media").ok
    assert len(VariationHistory().get(source_key(sample_video, False))) == 1
