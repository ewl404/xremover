"""Toda passada pelo app gera um arquivo novo, inclusive para mídia já processada."""
import hashlib
from pathlib import Path

import pytest

from xremover.ffmpeg_cmd import MIN_SIZE_CHANGE, build_command
from xremover.runner import FileRunner

from .conftest import _gen, rgb_frame


def _md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def _vf(cmd):
    return cmd[cmd.index("-vf") + 1]


def test_seed_makes_command_reproducible_and_random_otherwise():
    for src, dst, kind in [("a.png", "b.png", "image"), ("a.jpg", "b.jpg", "image"),
                           ("a.mov", "b.mp4", "video")]:
        a = build_command("ffmpeg", Path(src), Path(dst), kind, seed=1)
        assert a == build_command("ffmpeg", Path(src), Path(dst), kind, seed=1)
        assert a != build_command("ffmpeg", Path(src), Path(dst), kind, seed=2)
        assert build_command("ffmpeg", Path(src), Path(dst), kind) != \
            build_command("ffmpeg", Path(src), Path(dst), kind)


def test_variation_filters_per_format():
    png = _vf(build_command("ffmpeg", Path("a.png"), Path("b.png"), "image", mirror_media=True))
    assert png.startswith("hflip,geq=r=") and "a='alpha(X,Y)'" in png
    jpg = _vf(build_command("ffmpeg", Path("a.jpg"), Path("b.jpg"), "image"))
    assert jpg.startswith("geq=lum=")
    video = build_command("ffmpeg", Path("a.mov"), Path("b.mp4"), "video")
    assert ",eq=brightness=" in _vf(video)
    assert video[video.index("-af") + 1].startswith("volume=")


@pytest.fixture(scope="module")
def alpha_png(tools, media_dir):
    return _gen(tools[0], [
        "-f", "lavfi", "-i",
        "color=black@0.0:s=200x200,format=rgba,drawbox=x=50:y=50:w=80:h=80:color=red@1:t=fill",
        "-frames:v", "1",
    ], media_dir / "transparente.png")


@pytest.mark.parametrize("fixture,ext,kind", [
    ("sample_png", ".png", "image"),
    ("sample_jpg", ".jpg", "image"),
    ("alpha_png", ".png", "image"),
    ("sample_video", ".mp4", "video"),
])
def test_reprocessing_always_produces_a_new_file(request, tmp_path, tools, fixture, ext, kind):
    src = request.getfixturevalue(fixture)
    runner = FileRunner(*tools)

    def run(s, name):
        dst = tmp_path / f"{name}{ext}"
        res = runner.run(s, dst, kind, lambda _p: None, quality="rapida")
        assert res.ok, res.error
        return dst

    first = run(src, "p1")
    again = run(first, "p2")    # imagem/vídeo "já limpo" passando de novo
    again2 = run(again, "p3")
    same_src = run(src, "p1b")  # mesma entrada, outra execução
    hashes = [_md5(p) for p in (src, first, again, again2, same_src)]
    assert len(set(hashes)) == len(hashes), hashes

    # A diferença tem que ser invisível: erro médio de poucos níveis em 255
    # (vídeo inclui a perda do H.264; a matriz E2E tolera até 8).
    before = rgb_frame(tools[0], first, video=kind == "video")
    after = rgb_frame(tools[0], again, video=kind == "video")
    assert len(before) == len(after)
    assert sum(abs(a - b) for a, b in zip(before, after)) / len(after) < 4


@pytest.fixture(scope="module")
def big_media(tools, media_dir):
    """Mídias de tamanho realista (foto de post e vídeo curto)."""
    def img(name, extra=()):
        return _gen(tools[0], ["-f", "lavfi", "-i", "testsrc2=size=1080x1350", "-frames:v", "1",
                               *extra], media_dir / name)
    return {
        "jpg": img("post.jpg", ["-q:v", "2"]),
        "png": img("post.png"),
        "webp": img("post.webp", ["-c:v", "libwebp", "-quality", "90"]),
        "mp4": _gen(tools[0], [
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=4",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-shortest",
            "-c:v", "libx264", "-crf", "20", "-c:a", "aac",
        ], media_dir / "clip.mp4"),
    }


def _has_libwebp(ffmpeg):
    import subprocess
    out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True)
    return " libwebp " in out.stdout


@pytest.mark.parametrize("fmt", ["jpg", "png", "webp", "mp4"])
def test_size_changes_at_least_10kb_and_varies(tmp_path, tools, big_media, fmt):
    if fmt == "webp" and not _has_libwebp(tools[0]):
        pytest.skip("ffmpeg sem libwebp")
    src = big_media[fmt]
    kind = "video" if fmt == "mp4" else "image"
    runner = FileRunner(*tools)
    sizes = []
    prev = src
    for i in range(4):
        dst = tmp_path / f"out{i}.{fmt}"
        assert runner.run(prev, dst, kind, lambda _p: None, quality="rapida").ok
        change = dst.stat().st_size - prev.stat().st_size
        assert abs(change) >= MIN_SIZE_CHANGE, (i, change)
        sizes.append(dst.stat().st_size)
        prev = dst  # cada passada reprocessa a anterior
    assert len({round(s / 1024) for s in sizes}) >= 3, sizes


def test_bmp_without_size_target_still_new(tmp_path, tools, media_dir):
    src = _gen(tools[0], ["-f", "lavfi", "-i", "testsrc=size=300x200", "-frames:v", "1"],
               media_dir / "fixo.bmp")
    dst = tmp_path / "out.bmp"
    assert FileRunner(*tools).run(src, dst, "image", lambda _p: None).ok
    assert dst.stat().st_size == src.stat().st_size and _md5(dst) != _md5(src)


def test_transparency_is_preserved(tmp_path, tools, alpha_png):
    dst = tmp_path / "out.png"
    assert FileRunner(*tools).run(alpha_png, dst, "image", lambda _p: None).ok
    import subprocess
    pix = subprocess.run([tools[1], "-v", "error", "-show_entries", "stream=pix_fmt",
                          "-of", "csv=p=0", str(dst)], capture_output=True, text=True).stdout
    assert pix.strip() == "rgba"
