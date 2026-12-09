"""Variação visível: a mesma origem sai com aparência diferente a cada passada."""
import math
import subprocess
from pathlib import Path

import pytest

from xremover.effects import EffectParams
from xremover.ffmpeg_cmd import VISIBLE_LEVELS, build_command
from xremover.runner import FileRunner

from .conftest import _gen, rgb_frame


def _gray(ffmpeg, path, n):
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-frames:v", "1",
                          "-vf", f"scale={n}:{n}:flags=area,format=gray",
                          "-f", "rawvideo", "pipe:1"], capture_output=True, check=True).stdout
    return [[raw[y * n + x] for x in range(n)] for y in range(n)]


def phash(ffmpeg, path):
    """pHash clássico (DCT 32x32 -> 8x8, sem o termo DC): 63 bits."""
    n = 32
    g = _gray(ffmpeg, path, n)
    cos = [[math.cos((2 * x + 1) * u * math.pi / (2 * n)) for x in range(n)] for u in range(8)]
    d = [sum(cos[u][x] * cos[v][y] * g[y][x] for y in range(n) for x in range(n))
         for v in range(8) for u in range(8)][1:]
    med = sorted(d)[len(d) // 2]
    return [v > med for v in d]


def ham(a, b):
    return sum(x != y for x, y in zip(a, b))


def _size(ffprobe, path):
    out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0",
                          "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout.strip()
    return tuple(int(v) for v in out.split("x"))


def _filters(cmd):
    return cmd[cmd.index("-vf") + 1] if "-vf" in cmd else cmd[cmd.index("-filter_complex") + 1]


def test_off_by_default_in_engine():
    cmd = build_command("ffmpeg", Path("a.jpg"), Path("b.jpg"), "image")
    assert "perspective" not in _filters(cmd)


@pytest.mark.parametrize("src,dst,kind", [("a.jpg", "b.jpg", "image"), ("a.png", "b.png", "image"),
                                          ("a.mov", "b.mp4", "video")])
def test_applied_to_every_path(src, dst, kind):
    cmd = build_command("ffmpeg", Path(src), Path(dst), kind, mirror_media=True,
                        visible_level="media", dims=(1080, 1350))
    f = _filters(cmd)
    assert "hflip,perspective=" in f and ",eq=brightness=" in f and ",hue=h=" in f
    assert "*-" not in f  # sinais sempre explícitos nas expressões


@pytest.mark.parametrize("kind,dst", [("image", "b.jpg"), ("video", "b.mp4")])
def test_applied_with_tech_effect_too(kind, dst):
    cmd = build_command("ffmpeg", Path("a.jpg" if kind == "image" else "a.mp4"), Path(dst), kind,
                        effect=EffectParams(enabled=True), overlay_path=Path("ov.png"),
                        visible_level="media", dims=(720, 1280))
    graph = _filters(cmd)
    # Entra depois da composição: o overlay do efeito também muda de lugar.
    assert "[lit]perspective=" in graph


def test_seed_reproducible_and_random_otherwise():
    def cmd(seed):
        return build_command("ffmpeg", Path("a.jpg"), Path("b.jpg"), "image",
                             visible_level="forte", seed=seed)
    assert cmd(5) == cmd(5) and cmd(5) != cmd(6)
    assert cmd(None) != cmd(None)


@pytest.fixture(scope="module")
def photo(tools, media_dir):
    return _gen(tools[0], ["-f", "lavfi", "-i", "testsrc2=size=1080x1350", "-frames:v", "1",
                           "-q:v", "2"], media_dir / "post_visivel.jpg")


def test_same_source_looks_different_each_pass(tmp_path, tools, photo):
    runner = FileRunner(*tools)
    outs = []
    for i in range(3):
        dst = tmp_path / f"edit{i}.jpg"
        assert runner.run(photo, dst, "image", lambda _p: None, visible_level="forte").ok
        assert _size(tools[1], dst) == (1080, 1350)  # dimensões mantidas
        outs.append(dst)
    hashes = [phash(tools[0], p) for p in outs]
    src_hash = phash(tools[0], photo)
    assert all(ham(src_hash, h) > 0 for h in hashes)
    assert ham(hashes[0], hashes[1]) > 0 or ham(hashes[0], hashes[2]) > 0
    # E os pixels realmente mudam (bem acima da variação invisível de 1–2 níveis).
    a, b = rgb_frame(tools[0], outs[0]), rgb_frame(tools[0], outs[1])
    assert sum(abs(x - y) for x, y in zip(a, b)) / len(a) > 4


def _corners(filt, w, h):
    """Avalia os 4 cantos do `perspective` (expressões em W/H) para uma imagem w x h."""
    persp = filt.split(",eq=")[0][len("perspective="):]
    vals = {}
    for part in persp.split(":"):
        if "=" in part and part[0] in "xy":
            k, expr = part.split("=", 1)
            vals[k] = eval(expr.strip("'"), {"W": w, "H": h})
    return [(vals[f"x{i}"], vals[f"y{i}"]) for i in range(4)]


@pytest.mark.parametrize("level", sorted(VISIBLE_LEVELS))
@pytest.mark.parametrize("w,h", [(300, 300), (1080, 1350), (1080, 1920), (1920, 1080),
                                 (400, 900), (900, 400)])
def test_corners_always_inside_image(level, w, h):
    """Os 4 cantos ficam dentro da imagem: sem borda preta nem borda esticada."""
    from xremover.ffmpeg_cmd import _visible_variation
    import random
    for seed in range(1500):
        filt = _visible_variation(random.Random(seed), level, (w, h))
        for x, y in _corners(filt, w, h):
            assert 0 <= x <= w and 0 <= y <= h, (level, w, h, seed, x, y)
        # Também sem dims (assume até 2:1) para as proporções cobertas.
        if max(w / h, h / w) <= 2.0:
            filt = _visible_variation(random.Random(seed), level, None)
            for x, y in _corners(filt, w, h):
                assert 0 <= x <= w and 0 <= y <= h, (level, w, h, seed, x, y, "sem dims")


def test_video_keeps_size_and_changes(tmp_path, tools, sample_video):
    runner = FileRunner(*tools)
    outs = []
    for i in range(2):
        dst = tmp_path / f"v{i}.mp4"
        res = runner.run(sample_video, dst, "video", lambda _p: None,
                         quality="rapida", visible_level="media")
        assert res.ok, res.error
        outs.append(dst)
    assert _size(tools[1], outs[0]) == _size(tools[1], outs[1]) == (320, 240)
    a = rgb_frame(tools[0], outs[0], video=True)
    b = rgb_frame(tools[0], outs[1], video=True)
    assert sum(abs(x - y) for x, y in zip(a, b)) / len(a) > 4


def test_transparency_preserved_with_variation(tmp_path, tools, media_dir):
    src = _gen(tools[0], [
        "-f", "lavfi", "-i",
        "color=black@0.0:s=200x200,format=rgba,drawbox=x=50:y=50:w=80:h=80:color=red@1:t=fill",
        "-frames:v", "1"], media_dir / "transp_visivel.png")
    dst = tmp_path / "out.png"
    assert FileRunner(*tools).run(src, dst, "image", lambda _p: None, visible_level="media").ok
    pix = subprocess.run([tools[1], "-v", "error", "-show_entries", "stream=pix_fmt",
                          "-of", "csv=p=0", str(dst)], capture_output=True, text=True).stdout
    assert pix.strip() == "rgba"
