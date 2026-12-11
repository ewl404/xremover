"""Testes do efeito visual "Tech / Digital"."""
import os
import subprocess
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from xremover.effects import (DUOTONE_HIGH, DUOTONE_MID, DUOTONE_SHADOW, EffectParams,
                              advance_nodes, duotone_curve_points, duotone_filter, edge_mask,
                              plexus_links, plexus_nodes)
from xremover.ffmpeg_cmd import build_command


# ------------------------------- 1. duotone -------------------------------- #

def test_duotone_gradient_endpoints():
    pts = duotone_curve_points(EffectParams())
    # Y=0 -> sombra, Y=0.5 -> meio, Y=1 -> luz (normalizado 0..1, por canal).
    assert pts["r"][0] == (0.0, DUOTONE_SHADOW[0] / 255)
    assert pts["g"][0] == (0.0, DUOTONE_SHADOW[1] / 255)
    assert pts["b"][0] == (0.0, DUOTONE_SHADOW[2] / 255)
    assert pts["g"][1] == (0.5, DUOTONE_MID[1] / 255)
    assert pts["r"][2] == (1.0, DUOTONE_HIGH[0] / 255)
    assert pts["b"][2] == (1.0, DUOTONE_HIGH[2] / 255)


def test_duotone_custom_colors_extremes():
    p = EffectParams(shadow=(0, 0, 0), mid=(128, 128, 128), high=(255, 255, 255))
    pts = duotone_curve_points(p)
    assert pts["r"][0][1] == 0.0 and pts["r"][2][1] == 1.0
    f = duotone_filter(p)
    assert "format=gray" in f and "curves=" in f and "eq=contrast=1.1500" in f


# ------------------------------ 2. edge mask ------------------------------- #

def test_edge_mask_center_clean_edges_full():
    assert edge_mask(0.5, 0.5) == 0.0            # centro limpo
    assert edge_mask(0.0, 0.0) > 0.95            # cantos ~1
    assert edge_mask(1.0, 1.0) > 0.95


def test_edge_mask_monotonic_from_center():
    a = edge_mask(0.5, 0.5)
    b = edge_mask(0.5, 0.75)
    c = edge_mask(0.5, 1.0)
    assert a <= b <= c


def test_edge_mask_custom_center():
    assert edge_mask(0.2, 0.2, center=(0.2, 0.2)) == 0.0


# ------------------------------ 3. plexus ---------------------------------- #

def test_plexus_deterministic_with_seed():
    a = plexus_nodes(80, seed=42)
    b = plexus_nodes(80, seed=42)
    assert a == b                                # mesma seed -> mesmos nós
    assert plexus_nodes(80, seed=43) != a        # seed diferente -> diferente
    assert len(a) == 80


def test_plexus_links_deterministic_and_wellformed():
    nodes = plexus_nodes(60, seed=7)
    la = plexus_links(nodes, 0.15)
    lb = plexus_links(plexus_nodes(60, seed=7), 0.15)
    assert la == lb
    assert all(i < j and 0.0 <= s <= 1.0 for i, j, s in la)


def test_advance_nodes_deterministic_and_wraps():
    nodes = plexus_nodes(12, seed=1)
    assert advance_nodes(nodes, 0.0) == nodes
    adv = advance_nodes(nodes, 0.5)
    assert adv == advance_nodes(nodes, 0.5)
    assert all(0.0 <= n.x < 1.0 and 0.0 <= n.y < 1.0 for n in adv)


# -------------------------- 4. build_command ------------------------------- #

def test_effect_adds_filter_complex_images(tmp_path):
    ov = tmp_path / "ov.png"
    ov.write_bytes(b"x")
    cmd = build_command("ffmpeg", Path("a.jpg"), Path("b.jpg"), "image",
                        effect=EffectParams(enabled=True), overlay_path=ov, seed=1)
    s = " ".join(cmd)
    assert "-filter_complex" in s and "blend=all_mode=screen" in s and "curves=" in s
    assert "[out]" in s and str(ov) in s


def test_effect_off_is_default_pipeline():
    off = " ".join(build_command("ffmpeg", Path("a.jpg"), Path("b.jpg"), "image", seed=1))
    assert "-filter_complex" not in off and "-vf" in off


def test_effect_video_adds_filter_complex(tmp_path):
    ov = tmp_path / "ov_%05d.png"
    cmd = build_command("ffmpeg", Path("a.mov"), Path("b.mp4"), "video",
                        effect=EffectParams(enabled=True), overlay_path=ov,
                        overlay_fps=12.0, seed=1)
    s = " ".join(cmd)
    assert "-filter_complex" in s and "blend=all_mode=screen" in s and "curves=" in s
    assert "[outv]" in s and "-map 0:a?" in s          # vídeo do filtro + áudio original
    assert "-framerate 12" in s and str(ov) in s        # sequência do overlay como 2ª entrada
    assert "libx264" in s and "filter_units=remove_types=6" in s  # codec/limpeza mantidos


def test_effect_video_off_uses_vf():
    off = " ".join(build_command("ffmpeg", Path("a.mov"), Path("b.mp4"), "video", seed=1))
    assert "-filter_complex" not in off and "-vf" in off


def test_render_overlay_sequence_deterministic(qapp, tmp_path):
    from xremover.effects import render_overlay_sequence
    p = EffectParams(enabled=True)
    a = tmp_path / "a"
    b = tmp_path / "b"
    assert render_overlay_sequence((160, 240), a, p, frames=8) is not None
    assert render_overlay_sequence((160, 240), b, p, frames=8) is not None
    for i in range(8):
        assert (a / f"ov_{i:05d}.png").read_bytes() == (b / f"ov_{i:05d}.png").read_bytes()


def test_effect_video_end_to_end(qapp, tools, tmp_path):
    """Gera um mp4, aplica o efeito e confere saída válida e diferente."""
    from xremover.effects import render_overlay_sequence
    ffmpeg = tools[0]
    src = tmp_path / "src.mp4"
    r0 = subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi",
                         "-i", "testsrc2=s=240x426:r=24:d=1", "-pix_fmt", "yuv420p", str(src)],
                        capture_output=True, text=True)
    assert r0.returncode == 0, r0.stderr
    seq = tmp_path / "seq"
    pat = render_overlay_sequence((240, 426), seq, EffectParams(enabled=True), frames=16)
    assert pat is not None
    out = tmp_path / "out.mp4"
    cmd = build_command(ffmpeg, src, out, "video", effect=EffectParams(enabled=True),
                        overlay_path=pat, overlay_fps=12.0, seed=7)
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert out.exists() and out.stat().st_size > 0
    assert out.read_bytes() != src.read_bytes()


# --------------------- 5. render QPainter + ffmpeg real --------------------- #

@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtGui import QGuiApplication
    return QGuiApplication.instance() or QGuiApplication([])


def test_render_overlay_is_deterministic(qapp):
    from xremover.effects import render_overlay
    p = EffectParams(enabled=True)
    assert render_overlay(200, 320, p) == render_overlay(200, 320, p)


def test_render_overlay_has_content(qapp):
    from xremover.effects import render_overlay
    img = render_overlay(240, 240, EffectParams(enabled=True))
    # não é tudo preto: algum pixel tem luz do overlay.
    lit = any(img.pixelColor(x, y).lightness() > 10
              for x in range(0, 240, 7) for y in range(0, 240, 7))
    assert lit


def test_effect_end_to_end_png(qapp, tools, sample_png, tmp_path):
    from xremover.effects import render_overlay_png
    ffmpeg = tools[0]
    p = EffectParams(enabled=True)
    ov = tmp_path / "ov.png"
    assert render_overlay_png(sample_png, ov, p) is not None
    assert ov.exists() and ov.stat().st_size > 0

    out = tmp_path / "out.png"
    cmd = build_command(ffmpeg, sample_png, out, "image", effect=p, overlay_path=ov, seed=7)
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert out.exists() and out.stat().st_size > 0
    assert out.read_bytes() != sample_png.read_bytes()


def test_effect_off_restores_default_output(qapp, tools, sample_png, tmp_path):
    """Efeito desligado: o comando não deve conter nada do efeito."""
    ffmpeg = tools[0]
    out = tmp_path / "plain.png"
    cmd = build_command(ffmpeg, sample_png, out, "image",
                        effect=EffectParams(enabled=False), overlay_path=None, seed=7)
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "blend=all_mode=screen" not in " ".join(cmd)


def test_per_pass_opacity_within_range():
    import random
    from xremover.effects import randomize_per_pass
    p = EffectParams(enabled=True, line_opacity=0.2, line_opacity_max=0.6,
                     bokeh_opacity=0.1, bokeh_opacity_max=0.3)
    rng = random.Random(5)
    picks = [randomize_per_pass(p, rng) for _ in range(200)]
    lines = [q.line_opacity for q in picks]
    bokehs = [q.bokeh_opacity for q in picks]
    assert all(0.2 <= v <= 0.6 for v in lines) and all(0.1 <= v <= 0.3 for v in bokehs)
    assert max(lines) - min(lines) > 0.3 and max(bokehs) - min(bokehs) > 0.15  # varia de verdade
    assert len({q.seed for q in picks}) == 200  # posição da rede/bokeh nova a cada passada


def test_per_pass_fixed_when_no_range():
    import random
    from xremover.effects import randomize_per_pass
    p = EffectParams(enabled=True, line_opacity=0.4, bokeh_opacity=0.25)
    q = randomize_per_pass(p, random.Random(1))
    assert (q.line_opacity, q.bokeh_opacity) == (0.4, 0.25) and q.seed != p.seed
    same = EffectParams(enabled=True, line_opacity=0.5, line_opacity_max=0.5)
    assert randomize_per_pass(same, random.Random(2)).line_opacity == 0.5
