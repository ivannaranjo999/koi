"""`koi doctor` warnings for data mounts (T-419)."""
from koi import doctor, mounts_doctor
from koi.store import Store


def details(cfg):
    return [c.detail for c in mounts_doctor.check_mounts(cfg)]


def test_nothing_configured_no_warnings(cfg):
    for value in (None, []):
        cfg.runner.mounts = value
        assert mounts_doctor.check_mounts(cfg) == []


def test_risky_paths(cfg, tmp_path):
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * (2 * 1024 * 1024))
    env = tmp_path / "prod.env"
    env.write_text("A=1")
    rw = tmp_path / "rw.txt"
    rw.write_text("x")
    cfg.runner.mounts = [str(big), str(env), {"path": str(rw), "mode": "rw"}, str(tmp_path / "gone")]
    cfg.runner.mounts_rw = True
    cfg.runner.mount_copy_max_mb = 1
    checks = mounts_doctor.check_mounts(cfg)
    assert all(c.status == "warn" for c in checks)
    text = " / ".join(c.detail for c in checks)
    assert "over 1 MB" in text and "refused" in text and "is rw" in text and "missing" in text


def test_ok_path_is_silent(cfg, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x")
    cfg.runner.mounts = [str(f)]
    assert details(cfg) == []


def test_slow_copies_use_the_last_ten_real_copies(cfg, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x")
    cfg.runner.mounts = [str(f)]
    store = Store(cfg.db_path)

    def add(seconds, method="cp-reflink", n=10):
        for _ in range(n):
            store.event("mount_copy", f"/p: mode=snapshot method={method} seconds={seconds}")

    add(45.0)
    add(0.0, "mount")  # direct mounts copy nothing and must not hide slow copies
    assert [c.name for c in mounts_doctor.check_mounts(cfg)] == ["slow data copies"]
    add(1.0)
    assert details(cfg) == []


def test_hooked_into_run_checks(cfg, tmp_path, monkeypatch):
    cfg.runner.mounts = [str(tmp_path / "gone")]
    monkeypatch.setattr(doctor, "_run", lambda *a, **k: None)
    assert any(c.name == "data mounts" for c in doctor.run_checks(cfg))
