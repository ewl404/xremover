"""Comportamento da aplicação: cancelamento, fechamento, notificação, prioridade, persistência."""
import ctypes
import os
import subprocess
import threading
import time
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from xremover.app import create_app
from xremover.runner import FileRunner, temp_path_for
from xremover.ui.file_model import CANCELLED, DONE, PENDING, FileTableModel
from xremover.ui.main_window import MainWindow, expand_paths, natural_key


def test_expand_paths_files_and_folders(tmp_path):
    d = tmp_path / "pasta"
    d.mkdir()
    (d / "b 10.mp4").write_bytes(b"0")
    (d / "b 2.jpg").write_bytes(b"0")
    (d / "sub").mkdir()
    (d / "sub" / "ignorado.mp4").write_bytes(b"0")
    solo = tmp_path / "solo.mov"
    solo.write_bytes(b"0")
    got = expand_paths([solo, d, tmp_path / "nao existe.mp4"])
    assert [p.name for p in got] == ["solo.mov", "b 2.jpg", "b 10.mp4", "nao existe.mp4"]


def test_window_opens_with_initial_files(tools, tmp_path, sample_jpg, sample_video):
    create_app([])
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    w = MainWindow(*tools, ffmpeg_version="9.0", settings=s,
                   initial_paths=[sample_video, sample_jpg.parent])
    try:
        names = [i.path.name for i in w.model.items]
        assert names[0] == sample_video.name and sample_jpg.name in names
        assert w.stack.currentWidget() is w.table
    finally:
        w.notifier.hide()


def _wait(cond, timeout=120):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def _ffmpeg_count() -> int:
    if os.name != "nt":
        out = subprocess.run(["pgrep", "-x", "ffmpeg"], capture_output=True, text=True).stdout
        return len(out.split())
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq ffmpeg.exe", "/NH"],
                         capture_output=True, text=True).stdout
    return out.lower().count("ffmpeg.exe")


@pytest.fixture
def settings_path(tmp_path):
    return str(tmp_path / "settings.ini")


@pytest.fixture
def make_window(tools, settings_path):
    create_app([])
    created = []

    def factory(show_summary=False):
        s = QSettings(settings_path, QSettings.IniFormat)
        w = MainWindow(*tools, ffmpeg_version="9.0", settings=s)
        if not show_summary:
            w._show_summary = lambda *a: None
        w.show()
        created.append(w)
        return w

    yield factory
    for w in created:
        w.notifier.hide()
        w._closing = True
        if w._worker:
            w._worker.cancel()
        if w._thread:
            w._thread.quit()
            w._thread.wait(10_000)
        w.hide()
    QApplication.processEvents()


@pytest.fixture(scope="module")
def long_videos(tools, tmp_path_factory):
    d = tmp_path_factory.mktemp("longos")
    paths = []
    for i in range(3):
        p = d / f"longo {i}.mp4"
        subprocess.run([tools[0], "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=1280x720:rate=30:duration=40", "-c:v", "libx264",
                        "-preset", "ultrafast", str(p)], check=True)
        paths.append(p)
    return paths


# ---------------------------------------------------------------- cancelamento
def test_cancel_mid_batch_then_resume(make_window, long_videos, sample_jpg, tmp_path, monkeypatch):
    out = tmp_path / "out"
    w = make_window()
    w.add_paths([*long_videos, sample_jpg])
    w.out_edit.setText(str(out))
    w.name_edit.setText("X")
    w.start_processing()
    assert _wait(lambda: w.model.items[0].progress > 0, 60), "o progresso deveria avançar"
    assert not w.add_files_btn.isEnabled() and not w.name_edit.isEnabled()
    assert w.cancel_btn.isVisible() and not w.process_btn.isVisible()

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    w.request_cancel()
    assert _wait(lambda: not w.running, 30)
    statuses = [i.status for i in w.model.items]
    assert statuses == [CANCELLED, CANCELLED, CANCELLED, CANCELLED]
    assert not list(out.glob("*")) or all(".tmp." not in p.name for p in out.iterdir())
    assert list(out.iterdir()) == []
    assert w.process_btn.isVisible() and w.process_btn.isEnabled()
    assert "Cancelado" in w.overall_label.text()

    # Retomar: só a imagem para ser rápido
    w.model.remove_rows([0, 1, 2])
    w.start_processing()
    assert _wait(lambda: not w.running, 60)
    assert [i.status for i in w.model.items] == [DONE]
    assert [p.name for p in out.iterdir()] == ["X 1.jpg"]


def test_close_while_running_kills_ffmpeg(make_window, long_videos, tmp_path, monkeypatch):
    before = _ffmpeg_count()
    w = make_window()
    w.add_paths(long_videos)
    w.out_edit.setText(str(tmp_path / "out"))
    w.name_edit.setText("X")
    w.start_processing()
    assert _wait(lambda: _ffmpeg_count() > before, 30)

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    assert not w.close(), "com 'Não', a janela não deve fechar"
    assert w.running

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    assert w.close()
    assert _wait(lambda: _ffmpeg_count() == before, 15), "ffmpeg ficou rodando após fechar"
    assert not any(".tmp." in p.name for p in (tmp_path / "out").iterdir())


# ---------------------------------------------------------------- prioridade/janela
def test_ffmpeg_runs_below_normal_without_console(long_videos, tools, tmp_path, monkeypatch):
    seen = {}
    real_popen = subprocess.Popen

    def spy(*a, **k):
        seen["flags"] = k.get("creationflags", 0)
        p = real_popen(*a, **k)
        seen["proc"] = p
        return p

    monkeypatch.setattr(subprocess, "Popen", spy)
    runner = FileRunner(*tools)
    dst = tmp_path / "V 1.mp4"
    th = threading.Thread(target=runner.run, args=(long_videos[0], dst, "video", lambda p: None))
    th.start()
    for _ in range(100):
        if "proc" in seen:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    if os.name == "nt":
        handle = int(seen["proc"]._handle)
        priority = ctypes.windll.kernel32.GetPriorityClass(handle)
    else:
        priority = os.getpriority(os.PRIO_PROCESS, seen["proc"].pid)
    runner.cancel()
    th.join(15)
    if os.name == "nt":
        assert priority == 0x4000, hex(priority)  # BELOW_NORMAL_PRIORITY_CLASS
        assert seen["flags"] & subprocess.CREATE_NO_WINDOW
    else:
        assert priority >= 10, priority  # nice (macOS/Linux)
    assert not dst.exists() and not temp_path_for(dst).exists()


# ---------------------------------------------------------------- notificação
def test_notification_and_summary_on_finish(make_window, sample_jpg, tmp_path, monkeypatch):
    w = make_window()
    calls, alerts, summaries = [], [], []
    monkeypatch.setattr(w.notifier.tray, "showMessage", lambda *a: calls.append(a))
    monkeypatch.setattr(w.notifier.tray, "isVisible", lambda: True)
    monkeypatch.setattr(QApplication, "alert", lambda *a: alerts.append(a))
    w._show_summary = lambda *a: summaries.append(a)
    w.add_paths([sample_jpg])
    w.out_edit.setText(str(tmp_path / "out"))
    w.name_edit.setText("FOTO")
    w.start_processing()
    assert _wait(lambda: not w.running, 60)
    assert len(calls) == 1
    title, body = calls[0][0], calls[0][1]
    assert "concluído" in title.lower() and "1 arquivo" in body
    assert alerts, "a barra de tarefas deveria piscar"
    assert summaries and summaries[0][2] is None  # sem log quando não há erro
    assert not list((tmp_path / "out").glob("xremover-log-*"))


def test_notification_warns_on_errors(make_window, tmp_path, monkeypatch):
    bad = tmp_path / "ruim.mp4"
    bad.write_bytes(b"x" * 100)
    w = make_window()
    calls = []
    monkeypatch.setattr(w.notifier.tray, "showMessage", lambda *a: calls.append(a))
    monkeypatch.setattr(w.notifier.tray, "isVisible", lambda: True)
    w.add_paths([bad])
    w.out_edit.setText(str(tmp_path / "out"))
    w.name_edit.setText("V")
    w.start_processing()
    assert _wait(lambda: not w.running, 60)
    assert "erro" in calls[0][0].lower() and "1 com erro" in calls[0][1]
    logs = list((tmp_path / "out").glob("xremover-log-*.txt"))
    assert len(logs) == 1 and "ruim.mp4" in logs[0].read_text(encoding="utf-8")


# ---------------------------------------------------------------- persistência/validação
@pytest.mark.parametrize("mirror", [True, False])
@pytest.mark.parametrize("noise", [True, False])
def test_settings_persist_between_sessions(make_window, tmp_path, sample_jpg, mirror, noise):
    w = make_window()
    w.out_edit.setText(str(tmp_path / "destino"))
    w.name_edit.setText("MEU-NOME")
    w.mirror_check.setChecked(mirror)
    w.noise_check.setChecked(noise)
    w._save_settings()
    w2 = make_window()
    assert w2.out_edit.text() == str(tmp_path / "destino")
    assert w2.name_edit.text() == "MEU-NOME"
    assert w2.mirror_check.isChecked() is mirror
    assert w2.noise_check.isChecked() is noise


@pytest.mark.parametrize("mirror", [True, False])
def test_previous_mirror_preference_is_migrated(make_window, settings_path, mirror):
    previous = QSettings(settings_path, QSettings.IniFormat)
    previous.setValue("mirror_video", mirror)
    previous.sync()
    w = make_window()
    assert w.mirror_check.isChecked() is mirror


def test_validation_messages(make_window, sample_jpg, tmp_path):
    w = make_window()
    w.out_edit.setText("")
    w.name_edit.setText("")
    w._update_state()
    assert not w.process_btn.isEnabled() and "Adicione" in w.ready_hint.text()
    w.add_paths([sample_jpg])
    assert "pasta" in w.ready_hint.text().lower()
    w.out_edit.setText(str(tmp_path))
    w._update_state()
    assert "nome" in w.ready_hint.text().lower()
    w.name_edit.setText('???')
    assert not w.process_btn.isEnabled() and w.name_hint.isVisibleTo(w)
    w.name_edit.setText('VÍDEO:AÇÃO')
    assert w.process_btn.isEnabled()
    assert w.preview.text().splitlines()[0] == "VÍDEOAÇÃO 1.jpg"


def test_unicode_base_name_and_same_folder_as_input(make_window, sample_jpg, tmp_path):
    folder = tmp_path / "pasta única"
    folder.mkdir()
    src = folder / "VÍDEO-AÇÃO 1.jpg"  # já existe um arquivo com o nome que seria gerado
    src.write_bytes(sample_jpg.read_bytes())
    w = make_window()
    w.add_paths([src])
    w.out_edit.setText(str(folder))
    w.name_edit.setText("VÍDEO-AÇÃO")
    w.start_processing()
    assert _wait(lambda: not w.running, 60)
    assert sorted(p.name for p in folder.iterdir()) == ["VÍDEO-AÇÃO 1.jpg", "VÍDEO-AÇÃO 2.jpg"]
    assert src.read_bytes() == sample_jpg.read_bytes(), "o original não pode ser alterado"


# ---------------------------------------------------------------- lista grande
def test_thousand_rows_fast(make_window, tmp_path):
    d = tmp_path / "mil"
    d.mkdir()
    for i in range(1000):
        (d / f"clip {i}.mp4").write_bytes(b"0")
    w = make_window()
    t = time.perf_counter()
    added, skipped = w.add_paths(sorted(d.iterdir(), key=natural_key))
    w.out_edit.setText(str(tmp_path / "out"))
    w.name_edit.setText("VIDEO-TAL")
    QApplication.processEvents()
    elapsed = time.perf_counter() - t
    assert (added, skipped) == (1000, 0)
    assert elapsed < 3, f"lento: {elapsed:.2f}s"
    lines = w.preview.text().splitlines()
    assert lines[0] == "VIDEO-TAL 1.mp4" and lines[-1] == "VIDEO-TAL 1000.mp4"
    assert w.process_btn.text() == "Processar 1000 arquivo(s)"
    assert w.model.items[9].path.name == "clip 9.mp4"  # ordem natural

    t = time.perf_counter()
    w.table.selectAll()
    w.remove_selected()
    assert w.model.rowCount() == 0 and time.perf_counter() - t < 2


def test_remove_alternating_rows_fast_and_correct(make_window, tmp_path):
    d = tmp_path / "mil"
    d.mkdir()
    for i in range(1000):
        (d / f"clip {i}.mp4").write_bytes(b"0")
    w = make_window()
    w.add_paths(sorted(d.iterdir(), key=natural_key))
    w.name_edit.setText("X")
    t = time.perf_counter()
    w.model.remove_rows(range(0, 1000, 2))
    QApplication.processEvents()
    assert time.perf_counter() - t < 2
    assert w.model.rowCount() == 500
    assert [i.path.name for i in w.model.items[:3]] == ["clip 1.mp4", "clip 3.mp4", "clip 5.mp4"]
    assert w.stat_total.text() == "500"
    # chaves de duplicata liberadas só para os removidos
    assert w.model.add_paths([d / "clip 0.mp4", d / "clip 1.mp4"]) == (1, 1)
    w.model.remove_rows([0, 1, 2, 10, 11])
    assert w.model.rowCount() == 496
    assert w.model.items[0].path.name == "clip 7.mp4"


def test_model_dedup_and_remove(tmp_path, sample_jpg):
    create_app([])
    m = FileTableModel()
    if sys.platform == "win32":  # no Windows o mesmo arquivo com outra caixa é duplicata
        assert m.add_paths([sample_jpg, Path(str(sample_jpg).upper()), tmp_path / "nao_existe.mp4"]) == (1, 2)
    else:
        assert m.add_paths([sample_jpg, sample_jpg, tmp_path / "nao_existe.mp4"]) == (1, 2)
    m.remove_rows([0])
    assert m.rowCount() == 0
    assert m.add_paths([sample_jpg]) == (1, 0), "após remover, deve poder adicionar de novo"
    assert m.items[0].status == PENDING
