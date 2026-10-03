from pathlib import Path

from xremover.naming import plan_output_paths, sanitize_base_name


def test_sanitize():
    assert sanitize_base_name("  VIDEO:TAL?*  ") == "VIDEOTAL"
    assert sanitize_base_name("abc. . ") == "abc"
    assert sanitize_base_name("<>|") == ""
    assert sanitize_base_name("VIDEO-TAL-1") == "VIDEO-TAL-1"


def test_plan_sequential_shared(tmp_path):
    ins = [Path("x.mov"), Path("y.jpg"), Path("z.mp4")]
    out = plan_output_paths(ins, tmp_path, "VID")
    assert [p.name for p in out] == ["VID 1.mp4", "VID 2.jpg", "VID 3.mp4"]
    assert all(p.parent == tmp_path for p in out)


def test_plan_skips_existing(tmp_path):
    (tmp_path / "vid 1.png").write_bytes(b"")
    (tmp_path / "VID 3.mp4").write_bytes(b"")
    out = plan_output_paths([Path("a.mp4"), Path("b.mp4"), Path("c.mp4")], tmp_path, "VID")
    assert [p.name for p in out] == ["VID 2.mp4", "VID 4.mp4", "VID 5.mp4"]


def test_plan_ignores_similar_names(tmp_path):
    (tmp_path / "VID 10.mp4").write_bytes(b"")
    (tmp_path / "VID 1 copy.mp4").write_bytes(b"")
    out = plan_output_paths([Path("a.mp4")], tmp_path, "VID")
    assert out[0].name == "VID 1.mp4"


def test_plan_missing_dir_ok(tmp_path):
    out = plan_output_paths([Path("a.jpg")], tmp_path / "new", "X")
    assert out[0].name == "X 1.jpg"


def test_plan_1000_files(tmp_path):
    out = plan_output_paths([Path(f"{i}.mp4") for i in range(1000)], tmp_path, "X")
    assert out[-1].name == "X 1000.mp4"
    assert len({p.name for p in out}) == 1000
