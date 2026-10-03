import threading

from tests.conftest import ffprobe_info
from xremover.runner import FileRunner, temp_path_for


def test_video_metadata_removed(tmp_path, sample_video, tools):
    before = ffprobe_info(tools[1], sample_video)
    assert "SECRET" in str(before)  # garante que o teste é significativo

    dst = tmp_path / "out" / "V 1.mp4"
    prog = []
    r = FileRunner(*tools).run(sample_video, dst, "video", prog.append)
    assert r.ok, r.error
    assert dst.exists() and not temp_path_for(dst).exists()

    info = ffprobe_info(tools[1], dst)
    assert "SECRET" not in str(info)
    fmt_tags = {k.lower() for k in info["format"].get("tags", {})}
    assert not fmt_tags & {"title", "comment", "location", "encoder", "creation_time"}
    assert info["format"]["format_name"].startswith("mov,mp4")
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert v["codec_name"] == "h264" and v["width"] % 2 == 0 and v["height"] % 2 == 0
    assert any(s["codec_type"] == "audio" and s["codec_name"] == "aac" for s in info["streams"])
    assert prog and prog[-1] == 100.0


def test_jpg_metadata_removed(tmp_path, sample_jpg, tools):
    raw_in = sample_jpg.read_bytes()
    assert b"SECRETCAM" in raw_in and b"Exif" in raw_in
    dst = tmp_path / "F 1.jpg"
    r = FileRunner(*tools).run(sample_jpg, dst, "image", lambda p: None)
    assert r.ok, r.error
    raw = dst.read_bytes()
    assert raw.startswith(b"\xff\xd8")
    assert b"SECRETCAM" not in raw and b"Exif" not in raw and b"Lavc" not in raw


def test_png_metadata_removed(tmp_path, sample_png, tools):
    dst = tmp_path / "F 1.png"
    r = FileRunner(*tools).run(sample_png, dst, "image", lambda p: None)
    assert r.ok, r.error
    assert b"SECRET" not in dst.read_bytes()


def test_invalid_input_fails_cleanly(tmp_path, tools):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    dst = tmp_path / "V 1.mp4"
    r = FileRunner(*tools).run(bad, dst, "video", lambda p: None)
    assert not r.ok and not r.cancelled and r.error
    assert not dst.exists() and not temp_path_for(dst).exists()


def test_cancel(tmp_path, long_video, tools):
    runner = FileRunner(*tools)
    dst = tmp_path / "V 1.mp4"
    threading.Timer(1.5, runner.cancel).start()
    r = runner.run(long_video, dst, "video", lambda p: None)
    assert r.cancelled and not r.ok
    assert not dst.exists() and not temp_path_for(dst).exists()
