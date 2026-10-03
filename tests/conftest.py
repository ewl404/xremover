import json
import struct
import subprocess
from pathlib import Path

import pytest

from xremover.ffmpeg_cmd import find_tool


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
