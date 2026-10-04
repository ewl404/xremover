"""Adaptações de plataforma (macOS) que podem ser verificadas em qualquer sistema."""
import os
import stat
import sys

import pytest

from xremover import ffmpeg_cmd
from xremover.ui.style import STYLESHEET, for_platform


def test_stylesheet_unchanged_outside_mac():
    assert for_platform(STYLESHEET, "win32") == STYLESHEET


def test_stylesheet_on_mac_converts_pt_to_px_and_drops_windows_fonts():
    qss = for_platform(STYLESHEET, "darwin")
    assert "pt;" not in qss
    assert "Segoe" not in qss and "Consolas" not in qss
    assert "Menlo" in qss
    assert "font-size: 13px;" in qss       # 10pt → 13px (mesmo tamanho visual)
    assert "font-size: 27px;" in qss       # título 20pt
    assert for_platform("font-size: 8.5pt;", "darwin") == "font-size: 11px;"


def test_frozen_mac_bundle_finds_embedded_ffmpeg(tmp_path, monkeypatch):
    """No .app, o PyInstaller põe os binários em Contents/Frameworks (= sys._MEIPASS)."""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    frameworks = tmp_path / "Frameworks"
    frameworks.mkdir()
    tool = frameworks / exe
    tool.write_bytes(b"")
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(frameworks), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "MacOS" / "Xremover"))
    assert ffmpeg_cmd.find_tool("ffmpeg") == str(tool)


@pytest.mark.skipif(os.name == "nt", reason="diretórios do Homebrew só existem fora do Windows")
def test_homebrew_dir_used_when_not_in_path(tmp_path, monkeypatch):
    brew = tmp_path / "homebrew" / "bin"
    brew.mkdir(parents=True)
    tool = brew / "ffmpeg"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(ffmpeg_cmd, "_POSIX_DIRS", (str(brew),))
    assert ffmpeg_cmd.find_tool("ffmpeg") == str(tool)


def test_install_hint_matches_platform():
    expected = "brew install ffmpeg" if sys.platform == "darwin" else "winget install Gyan.FFmpeg"
    assert ffmpeg_cmd.INSTALL_HINT == expected
