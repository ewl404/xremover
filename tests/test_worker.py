from pathlib import Path

from xremover.worker import BatchWorker, Job


def test_batch_continues_after_failure(tmp_path, sample_jpg, tools):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"garbage")
    jobs = [
        Job(0, bad, tmp_path / "out" / "X 1.mp4", "video"),
        Job(1, sample_jpg, tmp_path / "out" / "X 2.jpg", "image"),
    ]
    w = BatchWorker(jobs, *tools)
    started, finished, done = [], [], []
    w.file_started.connect(started.append)
    w.file_finished.connect(lambda i, ok, err: finished.append((i, ok, bool(err))))
    w.batch_finished.connect(lambda ok, failed, cancelled: done.append((ok, failed, cancelled)))
    w.run()  # síncrono no teste
    assert started == [0, 1]
    assert finished == [(0, False, True), (1, True, False)]
    assert done == [(1, 1, False)]
    assert (tmp_path / "out" / "X 2.jpg").exists()


def test_cancel_before_run_marks_cancelled(tmp_path, sample_jpg, tools):
    w = BatchWorker([Job(0, sample_jpg, tmp_path / "X 1.jpg", "image")], *tools)
    done = []
    w.batch_finished.connect(lambda ok, failed, cancelled: done.append((ok, failed, cancelled)))
    w.cancel()
    w.run()
    assert done == [(0, 0, True)]
    assert not (tmp_path / "X 1.jpg").exists()
