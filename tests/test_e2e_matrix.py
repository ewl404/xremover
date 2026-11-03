"""Matriz ponta a ponta: todos os formatos suportados, nomes difíceis, arquivos quebrados.

Cada arquivo de entrada é gerado com metadados "sensíveis" e o resultado é verificado
com ffprobe + leitura dos bytes + decodificação completa.
"""
import struct
import subprocess
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from tests.conftest import ffprobe_info, flip_rgb, rgb_frame
from xremover.media import classify
from xremover.naming import plan_output_paths
from xremover.runner import FileRunner, temp_path_for

SECRET = "SECRETO-FOR404"
META = ["-metadata", f"title={SECRET}", "-metadata", f"comment={SECRET}",
        "-metadata", f"artist={SECRET}", "-metadata", "creation_time=2020-01-02T03:04:05Z",
        "-metadata", "location=+12.3456-045.6789/"]
SENSITIVE_KEYS = {"title", "comment", "artist", "creation_time", "location", "encoder",
                  "date", "make", "model", "description", "copyright", "album", "genre"}
ALLOWED_FORMAT_TAGS = {"major_brand", "minor_version", "compatible_brands"}
ALLOWED_STREAM_TAGS = {"language", "handler_name", "vendor_id"}
GENERIC_HANDLERS = {"VideoHandler", "SoundHandler"}


@dataclass
class Case:
    name: str
    args: list = field(default_factory=list)
    kind: str = "video"
    audio_tracks: int = 1
    expect_ok: bool = True
    visual_size: tuple | None = None  # (w, h) esperado após rotação/ajuste
    post: str | None = None  # processamento extra após gerar


VIDEO_SRC = ["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=2"]
AUDIO_SRC = ["-f", "lavfi", "-i", "sine=frequency=440:duration=2"]

CASES = [
    Case("01 iPhone vídeo.mov", VIDEO_SRC + AUDIO_SRC + ["-shortest", "-c:v", "libx264", "-c:a", "aac"] + META,
         visual_size=(320, 240)),
    Case("02 Vídeo ação café 🎬.mkv", VIDEO_SRC + AUDIO_SRC + ["-shortest", "-c:v", "libx264", "-c:a", "aac"] + META,
         post="chapters"),
    Case("03 [1080p] (final) – cópia.avi", VIDEO_SRC + AUDIO_SRC + ["-shortest", "-c:v", "mpeg4", "-c:a", "libmp3lame"] + META),
    Case("04 clip.webm", VIDEO_SRC + AUDIO_SRC + ["-shortest", "-c:v", "libvpx-vp9", "-deadline", "realtime",
                                                  "-c:a", "libopus"] + META),
    Case("05 clip.m4v", VIDEO_SRC + AUDIO_SRC + ["-shortest", "-c:v", "libx264", "-c:a", "aac"] + META),
    Case("06 clip.wmv", VIDEO_SRC + AUDIO_SRC + ["-shortest", "-c:v", "wmv2", "-c:a", "wmav2"] + META),
    Case("07 clip.flv", VIDEO_SRC + AUDIO_SRC + ["-shortest", "-c:v", "flv1", "-c:a", "aac"] + META),
    Case("08 clip.3gp", ["-f", "lavfi", "-i", "testsrc2=size=176x144:rate=15:duration=2"] + AUDIO_SRC
         + ["-shortest", "-c:v", "libx264", "-c:a", "aac", "-ar", "16000"] + META),
    Case("09 clip.ts", VIDEO_SRC + AUDIO_SRC + ["-shortest", "-c:v", "libx264", "-c:a", "aac"] + META),
    Case("10 sem áudio.mp4", VIDEO_SRC + ["-c:v", "libx264"] + META, audio_tracks=0),
    Case("11 dois áudios.mkv", VIDEO_SRC + AUDIO_SRC + ["-f", "lavfi", "-i", "sine=frequency=880:duration=2",
                                                        "-map", "0", "-map", "1", "-map", "2", "-shortest",
                                                        "-c:v", "libx264", "-c:a", "aac"] + META, audio_tracks=2),
    Case("12 dimensões ímpares.mp4", ["-f", "lavfi", "-i", "testsrc2=size=321x241:rate=25:duration=2"]
         + ["-c:v", "libx264", "-pix_fmt", "yuv444p"] + META, audio_tracks=0, visual_size=(320, 240)),
    Case("13 10bit.mp4", VIDEO_SRC + ["-c:v", "libx264", "-pix_fmt", "yuv420p10le"] + META, audio_tracks=0),
    Case("14 celular girado.mp4", VIDEO_SRC + AUDIO_SRC + ["-shortest", "-c:v", "libx264", "-c:a", "aac"] + META,
         post="rotate90", visual_size=(240, 320)),
    Case("15 vertical.mp4", ["-f", "lavfi", "-i", "testsrc2=size=360x640:rate=30:duration=2"] + AUDIO_SRC
         + ["-shortest", "-c:v", "libx264", "-c:a", "aac"] + META, visual_size=(360, 640)),
    Case("16 com legenda.mkv", VIDEO_SRC + AUDIO_SRC + ["-shortest", "-c:v", "libx264", "-c:a", "aac"] + META,
         post="subtitle"),
    Case("17 " + "nome muito grande " * 9 + ".mp4", VIDEO_SRC + ["-c:v", "libx264"] + META, audio_tracks=0),
    # Imagens
    Case("20 foto câmera.jpg", ["-f", "lavfi", "-i", "testsrc=size=400x300", "-frames:v", "1"],
         kind="image", post="exif", visual_size=(400, 300)),
    Case("21 foto em pé.jpeg", ["-f", "lavfi", "-i", "testsrc=size=400x200", "-frames:v", "1"],
         kind="image", post="exif_rot6", visual_size=(200, 400)),
    Case("22 print.png", ["-f", "lavfi", "-i", "testsrc=size=300x200", "-frames:v", "1"],
         kind="image", post="png_text", visual_size=(300, 200)),
    Case("23 figura.webp", ["-f", "lavfi", "-i", "testsrc=size=300x200", "-frames:v", "1", "-c:v", "libwebp"],
         kind="image", visual_size=(300, 200)),
    Case("24 bitmap.bmp", ["-f", "lavfi", "-i", "testsrc=size=300x200", "-frames:v", "1"],
         kind="image", visual_size=(300, 200)),
    Case("25 scan.tiff", ["-f", "lavfi", "-i", "testsrc=size=300x200", "-frames:v", "1"],
         kind="image", visual_size=(300, 200)),
    Case("26 scan2.tif", ["-f", "lavfi", "-i", "testsrc=size=300x200", "-frames:v", "1"],
         kind="image", visual_size=(300, 200)),
    # Quebrados
    Case("30 vazio.mp4", expect_ok=False, post="empty"),
    Case("31 cortado pela metade.mp4", VIDEO_SRC + ["-c:v", "libx264"], expect_ok=False, post="truncate"),
    Case("32 texto renomeado.jpg", kind="image", expect_ok=False, post="text"),
]


def _exif(make: bytes, orientation: int | None = None) -> bytes:
    entries = []
    data_off = 8 + 2 + 12 * (2 if orientation else 1) + 4
    value = make + b"\x00"
    entries.append(struct.pack("<HHII", 0x010F, 2, len(value), data_off))
    if orientation:
        entries.append(struct.pack("<HHIHH", 0x0112, 3, 1, orientation, 0))
    ifd = struct.pack("<H", len(entries)) + b"".join(entries) + struct.pack("<I", 0)
    tiff = b"II*\x00" + struct.pack("<I", 8) + ifd + value
    payload = b"Exif\x00\x00" + tiff
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


def _png_text(data: bytes, key: bytes, text: bytes) -> bytes:
    body = key + b"\x00" + text
    chunk = struct.pack(">I", len(body)) + b"tEXt" + body + struct.pack(">I", zlib.crc32(b"tEXt" + body))
    return data[:33] + chunk + data[33:]  # depois de assinatura (8) + IHDR (25)


def _ff(ffmpeg, args, out):
    subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *args, str(out)], check=True)


@pytest.fixture(scope="module")
def matrix(tools, tmp_path_factory):
    ffmpeg = tools[0]
    d = tmp_path_factory.mktemp("matriz")
    paths = {}
    for c in CASES:
        p = d / c.name
        if c.post == "empty":
            p.write_bytes(b"")
        elif c.post == "text":
            p.write_text("isto não é uma imagem", encoding="utf-8")
        elif c.post in ("rotate90", "chapters", "subtitle", "truncate"):
            raw = d / f"raw_{p.suffix.lstrip('.')}_{len(paths)}{p.suffix}"
            _ff(ffmpeg, c.args, raw)
            if c.post == "rotate90":
                _ff(ffmpeg, ["-display_rotation", "90", "-i", str(raw), "-c", "copy",
                             "-metadata", f"title={SECRET}"], p)
            elif c.post == "chapters":
                meta = d / "chapters.txt"
                meta.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\n"
                                f"title={SECRET}\n", encoding="utf-8")
                _ff(ffmpeg, ["-i", str(raw), "-i", str(meta), "-map_metadata", "0", "-map_chapters", "1",
                             "-c", "copy"], p)
            elif c.post == "subtitle":
                srt = d / "sub.srt"
                srt.write_text(f"1\n00:00:00,000 --> 00:00:01,500\n{SECRET}\n", encoding="utf-8")
                _ff(ffmpeg, ["-i", str(raw), "-i", str(srt), "-map", "0", "-map", "1", "-c", "copy",
                             "-c:s", "srt"], p)
            elif c.post == "truncate":
                data = raw.read_bytes()
                p.write_bytes(data[: len(data) // 3])
            raw.unlink()
        else:
            _ff(ffmpeg, c.args, p)
            if c.post == "exif":
                data = p.read_bytes()
                p.write_bytes(data[:2] + _exif(SECRET.encode()) + data[2:])
            elif c.post == "exif_rot6":
                data = p.read_bytes()
                p.write_bytes(data[:2] + _exif(SECRET.encode(), orientation=6) + data[2:])
            elif c.post == "png_text":
                p.write_bytes(_png_text(p.read_bytes(), b"Comment", SECRET.encode()))
        paths[c.name] = p
    return paths


@pytest.fixture(scope="module")
def processed(matrix, tools, tmp_path_factory):
    """Processa toda a matriz uma vez, na ordem, com nomes planejados como na UI."""
    out = tmp_path_factory.mktemp("saida") / "PROCESSADOS"
    srcs = [matrix[c.name] for c in CASES]
    dsts = plan_output_paths(srcs, out, "VIDEO-TAL")
    runner = FileRunner(*tools)
    results = {}
    for c, src, dst in zip(CASES, srcs, dsts):
        prog = []
        results[c.name] = (runner.run(src, dst, classify(src), prog.append,
                                     mirror_media=True, audio_noise=True), dst, prog)
    return out, results


def test_matrix_inputs_really_have_metadata(matrix, tools):
    for c in CASES:
        if not c.expect_ok or c.kind == "image":
            continue
        text = str(ffprobe_info(tools[1], matrix[c.name]))
        assert SECRET in text or "location" in text, c.name


@pytest.mark.parametrize("case", [c for c in CASES if c.expect_ok], ids=lambda c: c.name)
def test_output_clean_and_valid(case, processed, tools, matrix):
    _, results = processed
    result, dst, prog = results[case.name]
    assert result.ok, f"{case.name}: {result.error}"
    assert dst.exists() and dst.stat().st_size > 0
    assert not temp_path_for(dst).exists()

    raw = dst.read_bytes()
    assert SECRET.encode() not in raw, "texto secreto encontrado nos bytes"
    assert b"Lavf" not in raw and b"Lavc" not in raw, "assinatura do ffmpeg nos bytes"

    info = ffprobe_info(tools[1], dst)
    fmt_tags = set(info["format"].get("tags", {}))
    assert fmt_tags <= ALLOWED_FORMAT_TAGS, fmt_tags
    for s in info["streams"]:
        tags = s.get("tags", {})
        assert set(tags) <= ALLOWED_STREAM_TAGS, tags
        assert not {k.lower() for k in tags} & SENSITIVE_KEYS
        if "handler_name" in tags:
            assert tags["handler_name"] in GENERIC_HANDLERS, tags["handler_name"]
        assert not s.get("side_data_list"), s.get("side_data_list")

    # decodificação completa sem erros
    dec = subprocess.run([tools[0], "-v", "error", "-i", str(dst), "-f", "null", "-"],
                         capture_output=True, text=True)
    assert dec.returncode == 0 and not dec.stderr.strip(), dec.stderr

    video = [s for s in info["streams"] if s["codec_type"] == "video"]
    assert len(video) == 1
    v = video[0]
    if case.visual_size:
        assert (v["width"], v["height"]) == case.visual_size

    if case.kind == "video":
        assert dst.suffix == ".mp4"
        assert info["format"]["format_name"].startswith("mov,mp4")
        assert v["codec_name"] == "h264" and v["pix_fmt"] == "yuv420p"
        assert v["width"] % 2 == 0 and v["height"] % 2 == 0
        audio = [s for s in info["streams"] if s["codec_type"] == "audio"]
        assert len(audio) == case.audio_tracks
        assert all(a["codec_name"] == "aac" for a in audio)
        assert not [s for s in info["streams"] if s["codec_type"] in ("subtitle", "data")]
        chapters = subprocess.run([tools[1], "-v", "error", "-show_chapters", "-of", "csv", str(dst)],
                                  capture_output=True, text=True).stdout.strip()
        assert chapters == ""
        assert abs(float(info["format"]["duration"]) - 2.0) < 0.25
        assert prog and prog[-1] == 100.0 and all(0 <= p <= 100 for p in prog)
        moov, mdat = raw.find(b"moov"), raw.find(b"mdat")
        assert 0 < moov < mdat, "faststart: moov deve vir antes de mdat"
    else:
        assert dst.suffix == case.name[case.name.rfind("."):].lower()
        assert b"Exif" not in raw and b"tEXt" not in raw
        before = rgb_frame(tools[0], matrix[case.name])
        after = rgb_frame(tools[0], dst)
        expected = flip_rgb(before, v["width"])
        assert len(after) == len(expected)
        error = sum(abs(a - b) for a, b in zip(after, expected)) / len(after)
        wrong_error = sum(abs(a - b) for a, b in zip(after, before)) / len(after)
        assert error < 8 and error < wrong_error / 4, (case.name, error, wrong_error)


@pytest.mark.parametrize("case", [c for c in CASES if not c.expect_ok], ids=lambda c: c.name)
def test_broken_inputs_fail_cleanly(case, processed):
    out, results = processed
    result, dst, _ = results[case.name]
    assert not result.ok and not result.cancelled and result.error.strip()
    assert not dst.exists() and not temp_path_for(dst).exists()


def test_matrix_names_sequential(processed):
    out, results = processed
    expected_ok = []
    for i, c in enumerate(CASES, start=1):
        ext = ".mp4" if c.kind == "video" else c.name[c.name.rfind("."):].lower()
        if c.expect_ok:
            expected_ok.append(f"VIDEO-TAL {i}{ext}")
    assert sorted(p.name for p in out.iterdir()) == sorted(expected_ok)
