import json
import stat

from koi import devices, paths


def test_code_single_use_and_wrong():
    c = devices.new_pairing_code(now=1000)
    assert len(c) == 9 and c[4] == "-"
    assert devices.redeem("AAAA-AAAA", "x", 1001) is None
    dev_id, tok = devices.redeem(c.lower(), "phone", 1001)
    assert dev_id and tok
    assert devices.redeem(c, "phone", 1002) is None


def test_code_expires_and_max_three():
    c = devices.new_pairing_code(ttl=300, now=1000)
    assert devices.redeem(c, "x", 1301) is None
    codes = [devices.new_pairing_code(now=2000 + i) for i in range(4)]
    assert devices.redeem(codes[0], "x", 2010) is None
    assert devices.redeem(codes[3], "x", 2010)


def test_token_hashed_and_mode():
    c = devices.new_pairing_code(now=1000)
    _, tok = devices.redeem(c, "ua" * 100, 1000)
    f = paths.devices_file()
    assert tok not in f.read_text() and c.replace("-", "") not in f.read_text()
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert len(json.loads(f.read_text())["devices"][0]["label"]) <= 60


def test_check_expiry_revoke_list():
    _, t1 = devices.redeem(devices.new_pairing_code(now=0), "a", 0, ttl_days=1)
    i2, t2 = devices.redeem(devices.new_pairing_code(now=0), "b", 0, ttl_days=10)
    assert devices.check("nope", 1) is None
    assert devices.check(t1, 10)["label"] == "a"
    assert devices.check(t1, 86401) is None
    assert devices.check(t2, 86401)
    assert all("token_hash" not in d and "token" not in d for d in devices.list_devices(5))
    assert devices.revoke(i2) and devices.check(t2, 86402) is None
    assert not devices.revoke(i2)
    _, t3 = devices.redeem(devices.new_pairing_code(now=0), "c", 0)
    assert devices.revoke_all() >= 1 and devices.check(t3, 5) is None


def test_last_seen_throttled():
    _, t = devices.redeem(devices.new_pairing_code(now=0), "a", 0)
    assert devices.check(t, 30)["last_seen"] == 0
    assert devices.check(t, 61)["last_seen"] == 61


def test_corrupt_file_is_empty():
    f = paths.devices_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("{not json")
    assert devices.list_devices() == [] and devices.check("x") is None
    assert devices.new_pairing_code()


def test_rate_limiter():
    t = [0.0]
    r = devices.RateLimiter(clock=lambda: t[0])
    for _ in range(5):
        assert not r.locked("1.1.1.1")
        r.fail("1.1.1.1")
    assert r.locked("1.1.1.1") and not r.locked("2.2.2.2")
    t[0] = 601
    assert not r.locked("1.1.1.1")


def test_global_cap():
    r = devices.RateLimiter(clock=lambda: 0.0)
    for i in range(30):
        r.fail(f"10.0.0.{i}")
    assert r.locked("9.9.9.9")
