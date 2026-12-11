from array import array
import json
import struct
import subprocess
from pathlib import Path

import pytest

from xremover.ffmpeg_cmd import find_tool


@pytest.fixture(autouse=True)
def _isolated_history(tmp_path, monkeypatch):
    """Os testes nunca gravam no histórico de passadas real do usuário."""
    monkeypatch.setenv("XREMOVER_HISTORY_FILE", str(tmp_path / "historico_variacao.json"))


@pytest.fixture(scope="session")
def tools():
    ffmpeg, ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("ffmpeg/ffprobe não encontrados")
    return ffmpeg, ffprobe


def _gen(ffmpeg, args, out: Path):
    subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *args, str(out)], check=True)
    return out


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("media")


@pytest.fixture(scope="session")
def sample_video(tools, media_dir):
    return _gen(tools[0], [
        "-f", "lavfi", "-i", "testsrc=size=321x241:rate=25:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-shortest", "-c:v", "libx264", "-c:a", "aac",
        "-metadata", "title=SECRET", "-metadata", "comment=SECRET",
        "-metadata", "location=+12.3456-045.6789/",
        "-metadata:s:v", "handler_name=SECRET",
    ], media_dir / "sample video com nome gigante.mov")


@pytest.fixture(scope="session")
def long_video(tools, media_dir):
    return _gen(tools[0], [
        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=60",
        "-c:v", "libx264", "-preset", "ultrafast",
    ], media_dir / "long.mp4")


def _exif_segment(make: bytes) -> bytes:
    """Segmento APP1 EXIF mínimo com a tag Make (0x010F)."""
    value = make + b"\x00"
    ifd = struct.pack("<H", 1) + struct.pack("<HHII", 0x010F, 2, len(value), 26) + struct.pack("<I", 0)
    tiff = b"II*\x00" + struct.pack("<I", 8) + ifd + value
    payload = b"Exif\x00\x00" + tiff
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


@pytest.fixture(scope="session")
def sample_jpg(tools, media_dir):
    plain = _gen(tools[0], [
        "-f", "lavfi", "-i", "testsrc=size=320x240", "-frames:v", "1",
    ], media_dir / "plain.jpg")
    data = plain.read_bytes()
    out = media_dir / "foto.jpg"
    out.write_bytes(data[:2] + _exif_segment(b"SECRETCAM") + data[2:])
    return out


@pytest.fixture(scope="session")
def sample_png(tools, media_dir):
    return _gen(tools[0], [
        "-f", "lavfi", "-i", "testsrc=size=320x240", "-frames:v", "1",
        "-metadata", "comment=SECRET",
    ], media_dir / "foto.png")


def ffprobe_info(ffprobe, path: Path) -> dict:
    out = subprocess.run(
        [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(out.stdout)


def rgb_frame(ffmpeg, path, video=False):
    args = [ffmpeg, "-v", "error", "-i", str(path)]
    if video:
        args += ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    return subprocess.run(
        args + ["-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
        capture_output=True, check=True,
    ).stdout


def flip_rgb(pixels, width):
    stride = width * 3
    return b"".join(
        pixels[row + col:row + col + 3]
        for row in range(0, len(pixels), stride)
        for col in range(stride - 3, -1, -3)
    )


def audio_samples(ffmpeg, path, stream=0):
    out = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(path), "-map", f"0:a:{stream}",
         "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"], capture_output=True, check=True,
    )
    samples = array("f")
    samples.frombytes(out.stdout)
    return samples


@pytest.fixture(scope="session")
def audio_test_video(tools, media_dir):
    # Stereo: silence on the left and a tone on the right; a second, mono track.
    return _gen(tools[0], [
        "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=15:duration=1",
        "-f", "lavfi", "-i", "aevalsrc=0|0.4*sin(2*PI*880*t):s=48000:d=1",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
        "-map", "0:v", "-map", "1:a", "-map", "2:a",
        "-c:v", "libx264", "-c:a", "pcm_s16le", "-metadata", "title=SECRET",
    ], media_dir / "audio-tracks.mkv")
