import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings

from tests.conftest import ffprobe_info
from xremover.app import create_app
from xremover.ui.file_model import DONE, ERROR
from xremover.ui.main_window import MainWindow


@pytest.fixture
def window(tmp_path, tools):
    app = create_app([])
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)
    win = MainWindow(*tools, ffmpeg_version="9.0", settings=settings)
    win._show_summary = lambda *a: None  # não bloquear com diálogo no teste
    win.show()
    yield win
    win.notifier.hide()
    win.close()
    app.processEvents()


def _wait(cond, timeout=60):
    from PySide6.QtWidgets import QApplication
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_initial_state(window):
    assert window.windowTitle() == "Xremover @for404"
    assert not window.process_btn.isEnabled()
    assert window.stack.currentWidget() is window.drop_zone


def test_add_and_preview(window, tmp_path, sample_video, sample_jpg):
    added, skipped = window.add_paths([sample_video, sample_jpg, sample_jpg, tmp_path / "x.txt"])
    assert (added, skipped) == (2, 2)
    window.out_edit.setText(str(tmp_path / "out"))
    window.name_edit.setText("VIDEO-TAL")
    assert window.preview.text().splitlines() == ["VIDEO-TAL 1.mp4", "VIDEO-TAL 2.jpg"]
    assert window.process_btn.isEnabled()
    assert window.stat_videos.text() == "1" and window.stat_images.text() == "1"


def test_full_batch_through_ui(window, tmp_path, sample_video, sample_jpg, tools):
    bad = tmp_path / "quebrado.mp4"
    bad.write_bytes(b"lixo")
    out = tmp_path / "PROCESSADOS"
    window.add_paths([sample_video, bad, sample_jpg])
    window.out_edit.setText(str(out))
    window.name_edit.setText("VIDEO-TAL")
    window.start_processing()
    assert window.running
    assert _wait(lambda: not window.running)

    statuses = [i.status for i in window.model.items]
    assert statuses == [DONE, ERROR, DONE]
    names = sorted(p.name for p in out.iterdir())
    assert "VIDEO-TAL 1.mp4" in names and "VIDEO-TAL 3.jpg" in names
    assert "VIDEO-TAL 2.mp4" not in names
    assert any(n.startswith("xremover-log-") for n in names)
    assert not any(".tmp." in n for n in names)
    assert "SECRET" not in str(ffprobe_info(tools[1], out / "VIDEO-TAL 1.mp4"))

    # Reprocessar só tenta o que falhou e não sobrescreve nada
    assert window.process_btn.isEnabled()
    assert window.preview.text().splitlines() == ["VIDEO-TAL 2.mp4"]
