import hashlib
import math

import pytest

from tests.conftest import audio_samples, ffprobe_info
from xremover.runner import FileRunner


@pytest.mark.parametrize("enabled", [False, True])
def test_noise_preserves_audio_tracks_channels_and_duration(tmp_path, tools, audio_test_video, enabled):
    original_hash = hashlib.sha256(audio_test_video.read_bytes()).digest()
    dst = tmp_path / "noise.mp4"
    result = FileRunner(*tools).run(audio_test_video, dst, "video", lambda p: None,
                                   audio_noise=enabled)
    assert result.ok, result.error
    info = ffprobe_info(tools[1], dst)
    assert "SECRET" not in str(info)
    tracks = [s for s in info["streams"] if s["codec_type"] == "audio"]
    assert [s["channels"] for s in tracks] == [2, 1]
    assert all(s["codec_name"] == "aac" and s["sample_rate"] == "48000" for s in tracks)
    assert all(abs(float(s["duration"]) - 1) < 0.05 for s in tracks)
    assert abs(float(info["format"]["duration"]) - 1) < 0.05
    stereo = audio_samples(tools[0], dst)
    left = stereo[::2]
    rms = math.sqrt(sum(v * v for v in left) / len(left))
    assert 0.00001 < rms < 0.001 if enabled else rms < 0.000001
    assert max(abs(v) for v in stereo) < 0.5

    for stream, channels, channel in [(0, 2, 1), (1, 1, 0)]:
        before = audio_samples(tools[0], audio_test_video, stream)[channel::channels]
        after = audio_samples(tools[0], dst, stream)[channel::channels][:len(before)]
        assert len(after) == len(before)
        before_energy = sum(v * v for v in before)
        after_energy = sum(v * v for v in after)
        correlation = sum(a * b for a, b in zip(before, after)) / math.sqrt(before_energy * after_energy)
        assert correlation > 0.99
        assert 0.98 < math.sqrt(after_energy / before_energy) < 1.02
    assert hashlib.sha256(audio_test_video.read_bytes()).digest() == original_hash
