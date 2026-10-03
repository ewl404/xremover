from pathlib import Path

from xremover.media import classify, output_extension


def test_classify():
    assert classify(Path("a.MP4")) == "video"
    assert classify(Path("a.mov")) == "video"
    assert classify(Path("a.mkv")) == "video"
    assert classify(Path("a.JPG")) == "image"
    assert classify(Path("a.webp")) == "image"
    assert classify(Path("a.txt")) is None
    assert classify(Path("noext")) is None


def test_output_extension():
    assert output_extension(Path("a.MOV")) == ".mp4"
    assert output_extension(Path("a.mp4")) == ".mp4"
    assert output_extension(Path("a.JPEG")) == ".jpeg"
    assert output_extension(Path("a.png")) == ".png"
