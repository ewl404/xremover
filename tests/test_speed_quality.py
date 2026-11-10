"""Velocidade do vídeo (0,5x–2,0x) e modos de codificação."""
import subprocess
from pathlib import Path

import pytest

from xremover.ffmpeg_cmd import build_command, normalize_speed, probe_duration
from xremover.runner import FileRunner


def test_normalize_speed_limits():
    assert normalize_speed(1) == 1.0
    assert normalize_speed(1.1) == 1.1
    assert normalize_speed(0.1) == 0.5
    assert normalize_speed(9) == 2.0
    assert normalize_speed("abc") == 1.0


def test_speed_one_adds_no_filters():
    s = " ".join(build_command("ffmpeg", Path("a.mov"), Path("b.mp4"), "video", speed=1.0))
    assert "setpts" not in s and "atempo" not in s


def test_speed_filters_and_noise_chain():
    c = build_command("ffmpeg", Path("a.mov"), Path("b.mp4"), "video", speed=1.1, audio_noise=True)
    vf = c[c.index("-vf") + 1]
    af = c[c.index("-af") + 1]
    assert vf.endswith(",setpts=PTS/1.1")
    assert af.startswith("atempo=1.1,volume=") and ",aeval=" in af
    assert c.count("-af") == 1


def test_speed_ignored_for_images():
    c = build_command("ffmpeg", Path("a.jpg"), Path("b.jpg"), "image", speed=1.5)
    assert "setpts" not in " ".join(c) and "atempo" not in " ".join(c)


@pytest.mark.parametrize("quality,preset,crf", [
    ("maxima", "medium", "18"), ("equilibrada", "faster", "18"),
    ("rapida", "veryfast", "19"), ("desconhecido", "medium", "18"),
])
def test_quality_presets(quality, preset, crf):
    c = build_command("ffmpeg", Path("a.mov"), Path("b.mp4"), "video", quality=quality)
    assert c[c.index("-preset") + 1] == preset
    assert c[c.index("-crf") + 1] == crf


@pytest.mark.parametrize("speed", [0.9, 1.1])
def test_speed_changes_real_duration(tmp_path, sample_video, tools, speed):
    ffmpeg, ffprobe = tools
    dst = tmp_path / f"out_{speed}.mp4"
    progress = []
    res = FileRunner(ffmpeg, ffprobe).run(sample_video, dst, "video", progress.append,
                                          speed=speed, quality="rapida")
    assert res.ok, res.error
    src_d = probe_duration(ffprobe, sample_video)
    out_d = probe_duration(ffprobe, dst)
    assert out_d == pytest.approx(src_d / speed, rel=0.08)
    assert progress[-1] == 100.0
    streams = subprocess.run([ffprobe, "-v", "error", "-show_entries", "stream=codec_type",
                              "-of", "csv=p=0", str(dst)], capture_output=True, text=True).stdout
    assert "audio" in streams and "video" in streams
