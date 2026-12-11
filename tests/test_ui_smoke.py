import hashlib
import os
import subprocess
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings

from tests.conftest import audio_samples, ffprobe_info, flip_rgb, rgb_frame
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
    assert window.windowTitle() == "Xremover @forever404.exe"
    assert not window.process_btn.isEnabled()
    assert window.stack.currentWidget() is window.drop_zone
    assert window.mirror_check.isChecked()
    assert not window.noise_check.isChecked()


def test_visible_variation_selector(window, tmp_path, sample_jpg, tools, monkeypatch):
    assert window.visible_combo.currentData() == "media"  # padrão
    window.visible_combo.setCurrentIndex(window.visible_combo.findData("forte"))
    seen = []
    from xremover.runner import FileRunner
    real_run = FileRunner.run

    def spy(self, *a, **kw):
        seen.append(kw.get("visible_level"))
        return real_run(self, *a, **kw)
    monkeypatch.setattr(FileRunner, "run", spy)
    window.add_paths([sample_jpg])
    window.out_edit.setText(str(tmp_path / "out"))
    window.name_edit.setText("FOTO")
    window.start_processing()
    assert not window.visible_combo.isEnabled()
    assert _wait(lambda: not window.running)
    assert window.visible_combo.isEnabled()
    assert seen == ["forte"]
    assert window.settings.value("visible_level") == "forte"  # escolha fica salva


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


@pytest.mark.parametrize("mirror", [True, False])
@pytest.mark.parametrize("rotated", [False, True], ids=["landscape", "phone_rotation"])
def test_mirror_option_changes_images_and_videos(window, tmp_path, sample_video, sample_png,
                                               tools, mirror, rotated, monkeypatch):
    # Este teste mede o espelhamento pixel a pixel, então desliga a variação visível
    # (que muda enquadramento e cor de propósito; ela tem testes próprios).
    from xremover.runner import FileRunner
    real_run = FileRunner.run
    monkeypatch.setattr(FileRunner, "run",
                        lambda self, *a, **kw: real_run(self, *a, **{**kw, "visible_level": None}))
    src = sample_video
    if rotated:
        src = tmp_path / "celular.mov"
        subprocess.run(
            [tools[0], "-v", "error", "-display_rotation", "90", "-i", str(sample_video),
             "-c", "copy", str(src)], check=True,
        )
    original_hash = hashlib.sha256(src.read_bytes()).digest()
    out = tmp_path / "out"
    window.add_paths([src, sample_png])
    window.out_edit.setText(str(out))
    window.name_edit.setText("TESTE")
    window.mirror_check.setChecked(mirror)
    window.start_processing()
    assert not window.mirror_check.isEnabled()
    assert _wait(lambda: not window.running)
    assert window.mirror_check.isEnabled()
    assert [item.status for item in window.model.items] == [DONE, DONE]

    dst = out / "TESTE 1.mp4"
    info = ffprobe_info(tools[1], dst)
    assert "SECRET" not in str(info)
    assert any(s["codec_type"] == "audio" and s["codec_name"] == "aac" for s in info["streams"])
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == ((240, 320) if rotated else (320, 240))
    assert abs(float(info["format"]["duration"]) - 2.0) < 0.15

    before = rgb_frame(tools[0], src, video=True)
    after = rgb_frame(tools[0], dst)
    stride = video["width"] * 3
    assert len(before) == len(after) == stride * video["height"]
    flipped = flip_rgb(before, video["width"])
    expected, opposite = (flipped, before) if mirror else (before, flipped)
    # Compare decoded pixels, allowing the small loss from H.264 compression.
    error = sum(abs(a - b) for a, b in zip(after, expected)) / len(after)
    wrong_error = sum(abs(a - b) for a, b in zip(after, opposite)) / len(after)
    assert error < 8 and error < wrong_error / 4, (error, wrong_error)
    assert hashlib.sha256(dst.read_bytes()).digest() != original_hash
    assert hashlib.sha256(src.read_bytes()).digest() == original_hash

    image_dst = out / "TESTE 2.png"
    original_pixels = rgb_frame(tools[0], sample_png)
    expected_pixels = flip_rgb(original_pixels, 320) if mirror else original_pixels
    # Cada passada altera ±1 nível numa fração dos pixels (maior quando o PNG precisa
    # crescer pelo menos 10 KB), para o arquivo sair sempre novo.
    got = rgb_frame(tools[0], image_dst)
    assert len(got) == len(expected_pixels) and got != expected_pixels
    diffs = [abs(a - b) for a, b in zip(got, expected_pixels) if a != b]
    assert max(diffs) <= 1 and len(diffs) < len(got) * 0.25
    assert b"SECRET" not in image_dst.read_bytes()


@pytest.mark.parametrize("enabled", [False, True])
def test_audio_noise_option_through_ui(window, tmp_path, tools, audio_test_video, enabled):
    window.add_paths([audio_test_video])
    window.out_edit.setText(str(tmp_path / "out"))
    window.name_edit.setText("AUDIO")
    window.noise_check.setChecked(enabled)
    window.start_processing()
    assert not window.noise_check.isEnabled()
    assert _wait(lambda: not window.running)
    assert window.noise_check.isEnabled()
    assert window.model.items[0].status == DONE
    left = audio_samples(tools[0], tmp_path / "out" / "AUDIO 1.mp4")[::2]
    rms = (sum(v * v for v in left) / len(left)) ** 0.5
    assert 0.00001 < rms < 0.001 if enabled else rms < 0.000001


def test_effect_range_controls(window):
    window.effect_check.setChecked(True)
    window.op_plexus.setValue(20)
    window.op_plexus_max.setValue(70)
    window.op_bokeh_max.setValue(5)  # "até" abaixo do "de" puxa o "de" junto
    assert window.op_bokeh.value() == 5
    window.op_plexus_max.setValue(10)
    assert window.op_plexus.value() == 10
    window.op_plexus_max.setValue(70)
    p = window._effect_params()
    assert (p.line_opacity, p.line_opacity_max) == (0.10, 0.70)
    assert p.bokeh_opacity == p.bokeh_opacity_max == 0.05


def test_saved_edits_switch_and_come_back(window, tmp_path, tools):
    # Edição A: espelho ligado, Forte, efeito ligado com cor própria.
    window.mirror_check.setChecked(True)
    window.visible_combo.setCurrentIndex(window.visible_combo.findData("forte"))
    window.speed_spin.setValue(1.1)
    window.effect_check.setChecked(True)
    window.op_plexus.setValue(12)
    window.op_plexus_max.setValue(80)
    window.color_btns["mid"].setProperty("rgb", "#123456")
    assert window.save_preset("Minha edição A")
    state_a = window._edit_state()

    # Muda tudo para uma edição B e salva também.
    window.mirror_check.setChecked(False)
    window.visible_combo.setCurrentIndex(window.visible_combo.findData("leve"))
    window.speed_spin.setValue(0.9)
    window.effect_check.setChecked(False)
    assert window.save_preset("B")
    assert window._edit_state() != state_a

    # Um clique na A: volta exatamente para ela.
    idx = window.preset_combo.findData("Minha edição A")
    window.preset_combo.setCurrentIndex(idx)
    window.preset_combo.activated.emit(idx)
    assert window._edit_state() == state_a
    assert window.color_btns["mid"].property("rgb") == "#123456"
    assert window.effect_box.isVisibleTo(window)

    # Fechar e abrir de novo: as edições e a escolhida continuam lá.
    window._save_settings()
    window.settings.sync()
    again = MainWindow(*tools, ffmpeg_version="9.0",
                       settings=QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    try:
        names = [again.preset_combo.itemData(i) for i in range(again.preset_combo.count())]
        assert names == ["", "B", "Minha edição A"]
        assert again.preset_combo.currentData() == "Minha edição A"
        assert again._edit_state() == state_a
    finally:
        again.close()

    # Excluir.
    assert window.delete_preset("B")
    names = [window.preset_combo.itemData(i) for i in range(window.preset_combo.count())]
    assert names == ["", "Minha edição A"]


def test_saved_edit_does_not_touch_output_folder_or_name(window, tmp_path):
    window.out_edit.setText(str(tmp_path / "pasta1"))
    window.name_edit.setText("NOME1")
    window.save_preset("X")
    window.out_edit.setText(str(tmp_path / "pasta2"))
    window.name_edit.setText("NOME2")
    window.apply_preset("X")
    assert window.out_edit.text() == str(tmp_path / "pasta2") and window.name_edit.text() == "NOME2"


def test_old_saved_edit_with_missing_fields(window):
    import json
    window.settings.setValue("edit_presets", json.dumps({"antiga": {"mirror_media": False}}))
    window._refresh_presets()
    window.effect_check.setChecked(True)
    assert window.apply_preset("antiga")
    assert not window.mirror_check.isChecked() and window.effect_check.isChecked()
