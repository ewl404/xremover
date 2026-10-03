from pathlib import Path

from xremover.ffmpeg_cmd import build_command, parse_progress_line


def _pairs(cmd):
    return " ".join(cmd)


def test_video_command_matches_user_settings():
    c = build_command("ffmpeg", Path("in.mov"), Path("out.mp4"), "video")
    s = _pairs(c)
    for frag in [
        "-map_metadata -1", "-map_chapters -1", "-map 0:v:0", "-map 0:a?",
        "-c:v libx264", "-preset medium", "-crf 18", "-c:a aac", "-b:a 192k",
        "-movflags +faststart", "-pix_fmt yuv420p", "-fflags +bitexact",
        "-progress pipe:1",
    ]:
        assert frag in s, frag
    assert c[0] == "ffmpeg"
    assert c[-1] == "out.mp4"
    assert c[c.index("-i") + 1] == "in.mov"


def test_image_commands():
    jpg = build_command("ffmpeg", Path("a.jpg"), Path("b.jpg"), "image")
    assert "-map_metadata" in jpg and "-q:v" in jpg and "libx264" not in jpg
    assert "-frames:v" in jpg
    webp = build_command("ffmpeg", Path("a.webp"), Path("b.webp"), "image")
    assert "libwebp" in webp
    png = build_command("ffmpeg", Path("a.png"), Path("b.png"), "image")
    assert "-q:v" not in png and "libwebp" not in png


def test_parse_progress():
    assert parse_progress_line("out_time_us=2500000") == 2.5
    assert parse_progress_line("out_time_ms=1000000") == 1.0
    assert parse_progress_line("out_time_us=N/A") is None
    assert parse_progress_line("frame=10") is None
    assert parse_progress_line("") is None
