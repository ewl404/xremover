"""Teste de escala: 1000 arquivos reais pela interface (lento — ative com XREMOVER_SLOW=1)."""
import ctypes
import ctypes.wintypes
import os
import shutil
import subprocess
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from tests.conftest import ffprobe_info
from xremover.app import create_app
from xremover.ui.file_model import DONE
from xremover.ui.main_window import MainWindow, list_folder

pytestmark = pytest.mark.skipif(os.environ.get("XREMOVER_SLOW") != "1",
                                reason="teste lento; use XREMOVER_SLOW=1")

N_VIDEOS, N_IMAGES = 700, 300


class PMC(ctypes.Structure):
    _fields_ = [("cb", ctypes.wintypes.DWORD), ("PageFaultCount", ctypes.wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def _rss_mb() -> float:
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
    k32.K32GetProcessMemoryInfo.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(PMC), ctypes.wintypes.DWORD]
    k32.K32GetProcessMemoryInfo.restype = ctypes.wintypes.BOOL
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    assert k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc.WorkingSetSize / 1024 / 1024


def test_thousand_files_end_to_end(tools, tmp_path):
    ffmpeg, ffprobe = tools
    src_dir = tmp_path / "TWITTER"
    src_dir.mkdir()
    seed_v = tmp_path / "seed.mp4"
    seed_i = tmp_path / "seed.jpg"
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=15:duration=1",
                    "-f", "lavfi", "-i", "sine=duration=1", "-shortest", "-c:v", "libx264", "-c:a", "aac",
                    "-metadata", "title=SECRETO", "-metadata", "creation_time=2020-01-01T00:00:00Z", str(seed_v)],
                   check=True)
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240",
                    "-frames:v", "1", str(seed_i)], check=True)
    for i in range(N_VIDEOS):
        shutil.copyfile(seed_v, src_dir / f"Twitter_video_{i:04d}_ssstwitter_com_nome_bem_grande.mp4")
    for i in range(N_IMAGES):
        shutil.copyfile(seed_i, src_dir / f"IMG_{i:04d}_foto_baixada.jpg")

    create_app([])
    w = MainWindow(ffmpeg, ffprobe, "9.0", settings=QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    w._show_summary = lambda *a: None
    notes = []
    w.notifier.tray.showMessage = lambda *a: notes.append(a)
    w.notifier.tray.isVisible = lambda: True
    w.show()

    files = list_folder(src_dir)
    assert w.add_paths(files) == (1000, 0)
    out = tmp_path / "PROCESSADOS"
    w.out_edit.setText(str(out))
    w.name_edit.setText("VIDEO-TAL-1")
    rss_start = _rss_mb()

    t0 = time.monotonic()
    w.start_processing()
    worst_gap, last = 0.0, time.monotonic()
    while w.running and time.monotonic() - t0 < 3600:
        QApplication.processEvents()
        now = time.monotonic()
        worst_gap = max(worst_gap, now - last)
        last = now
        time.sleep(0.01)
    elapsed = time.monotonic() - t0
    rss_end = _rss_mb()
    print(f"\n1000 arquivos em {elapsed:.0f}s ({elapsed / 1000:.2f}s/arquivo); "
          f"pior travamento da UI {worst_gap * 1000:.0f} ms; memoria {rss_start:.0f} -> {rss_end:.0f} MB")
    assert rss_start > 10, "medicao de memoria invalida"

    assert not w.running
    assert all(i.status == DONE for i in w.model.items)
    names = sorted(p.name for p in out.iterdir())
    expected = sorted([f"VIDEO-TAL-1 {n}{'.jpg' if f.suffix == '.jpg' else '.mp4'}"
                       for n, f in enumerate(files, start=1)])
    assert names == expected, "nomes fora do padrão"
    assert len(notes) == 1 and "1000 arquivo" in notes[0][1]
    assert worst_gap < 0.5, "a interface travou"
    assert rss_end - rss_start < 150, "uso de memória cresceu demais"
    for n in (1, 250, 500, 700, 701, 1000):
        f = next(out.glob(f"VIDEO-TAL-1 {n}.*"))
        info = ffprobe_info(ffprobe, f)
        assert "SECRETO" not in str(info) and "creation_time" not in str(info), f.name
    w.notifier.hide()
    w.hide()
