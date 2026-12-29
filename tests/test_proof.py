import json
import os

import pytest

from koi import config as config_mod, config_sections, paths, proof, settings


def mk(tmp_path):
    out = tmp_path / "out"
    (out / "proof").mkdir(parents=True)
    (out / "shots").mkdir()
    return out, tmp_path / "dest"


def test_collect_text_images_shots(tmp_path):
    out, dest = mk(tmp_path)
    (out / "proof" / "cli.txt").write_text("$ koi\nok\n")
    (out / "proof" / "a.png").write_bytes(b"png")
    (out / "shots" / "s.png").write_bytes(b"png2")
    (out / "shots" / "notes.txt").write_text("text in shots is not proof")
    c = proof.collect(out, dest, 7, "programmer")
    assert {f["name"] for f in c.files} == {"cli.txt", "a.png", "s.png"}
    assert (dest / "r7-cli.txt").read_text() == "$ koi\nok\n"
    run = proof.latest(dest)
    assert run["run"] == 7 and run["role"] == "programmer" and len(run["files"]) == 3
    assert any("notes.txt" in s for s in c.skipped)


def test_bad_names_symlinks_dotfiles(tmp_path):
    out, dest = mk(tmp_path)
    (out / "proof" / ".hidden.txt").write_text("x")
    (out / "proof" / "x.exe").write_text("x")
    (out / "proof" / "dir.txt").mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("s")
    os.symlink(secret, out / "proof" / "link.txt")
    c = proof.collect(out, dest, 1, "programmer")
    assert c.files == [] and len(c.skipped) == 4
    assert not dest.exists()


def test_limits(tmp_path):
    out, dest = mk(tmp_path)
    for i in range(15):
        (out / "proof" / f"f{i:02}.txt").write_text("x")
    (out / "proof" / "big.png").write_bytes(b"0" * (proof.MAX_IMAGE + 1))
    c = proof.collect(out, dest, 1, "uiux")
    assert len(c.files) == proof.MAX_FILES
    assert c.skipped == [f"proof/big.png: image over {proof.MAX_IMAGE} bytes", "kept 0 of 1 pictures, 12 of 15 text files"]
    out2, dest2 = mk(tmp_path / "b")
    (out2 / "proof" / "long.txt").write_text("line\n" * 30_000)
    c = proof.collect(out2, dest2, 1, "programmer")
    text = (dest2 / "r1-long.txt").read_text()
    assert text.endswith(proof.CUT_LINE + "\n") and len(text) <= proof.MAX_TEXT + 40
    assert c.files[0]["bytes"] == len(text.encode())


def test_index_appends_and_survives_corrupt(tmp_path):
    out, dest = mk(tmp_path)
    (out / "proof" / "a.txt").write_text("one")
    proof.collect(out, dest, 1, "programmer")
    proof.collect(out, dest, 2, "uiux")
    assert [r["run"] for r in proof.index(dest)] == [2, 1]
    (dest / "proof.json").write_text("{broken")
    assert proof.index(dest) == []
    proof.collect(out, dest, 3, "programmer")
    assert [r["run"] for r in proof.index(dest)] == [3]


def test_missing_out_dir(tmp_path):
    c = proof.collect(tmp_path / "nope", tmp_path / "dest", 1, "programmer")
    assert c.files == [] and c.skipped == []
    assert proof.latest(tmp_path / "dest") is None


def test_read_excerpt_copy_latest(tmp_path):
    out, dest = mk(tmp_path)
    (out / "proof" / "a.txt").write_text("\n".join(str(i) for i in range(30)))
    (out / "proof" / "b.png").write_bytes(b"png")
    proof.collect(out, dest, 4, "programmer")
    assert proof.read(dest, "r4-b.png") == (b"png", "image/png")
    assert proof.read(dest, "r4-a.txt")[1].startswith("text/plain")
    ex = proof.excerpt(dest, "r4-a.txt", lines=5)
    assert ex.splitlines()[:5] == ["0", "1", "2", "3", "4"] and "25 more" in ex
    got = proof.copy_latest(dest, tmp_path / "ctx" / "proof")
    assert sorted(got) == ["a.txt", "b.png"] and (tmp_path / "ctx" / "proof" / "b.png").read_bytes() == b"png"
    assert proof.copy_latest(tmp_path / "none", tmp_path / "t") == []


def test_read_rejects(tmp_path):
    out, dest = mk(tmp_path)
    (out / "proof" / "a.txt").write_text("x")
    proof.collect(out, dest, 1, "programmer")
    (tmp_path / "x.txt").write_text("outside")
    os.symlink(tmp_path / "x.txt", dest / "link.txt")
    (dest / "r1-a.bin").write_text("x")
    for bad in ("../x.txt", "link.txt", "r1-a.bin", "missing.txt", ".a.txt", "a\\b.txt", ""):
        with pytest.raises(FileNotFoundError):
            proof.read(dest, bad)


def test_no_proof_reason():
    assert proof.no_proof_reason({"no_proof": "docs only change"}, {"no_proof": "meta reason here"}) == "docs only change"
    assert proof.no_proof_reason({}, {"no_proof": "  internal \n refactor "}) == "internal refactor"
    assert proof.no_proof_reason({"no_proof": "short"}, {"no_proof": "from the ticket header"}) == "from the ticket header"
    assert proof.no_proof_reason({"no_proof": "short"}, {}) == ""
    assert len(proof.no_proof_reason({"no_proof": "x" * 500}, {})) == 300
    assert proof.no_proof_reason({"no_proof": 5}, {}) == ""


def test_proofs_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("KOI_HOME", str(tmp_path))
    assert paths.proofs_dir("demo") == paths.project_state_dir("demo") / "proofs"


def test_config_proof():
    assert config_mod.ProofConfig().mode == "require"
    assert config_mod._build_proof(None).mode == "require"
    assert config_mod._build_proof({"mode": "warn", "url": "http://x/"}).url == "http://x/"
    with pytest.raises(ValueError):
        config_mod._build_proof({"mode": "sometimes"})
    with pytest.raises(ValueError):
        config_mod._build_proof({"bogus": 1})


def test_settings_registry():
    assert settings.find("proof.mode").choices == config_sections.PROOF_MODES
    assert settings.find("proof.run_command") and settings.find("proof.url")


def test_every_listed_name_reads_back(tmp_path):
    out, dest = mk(tmp_path)
    (out / "proof" / "cli.txt").write_text("$ koi\nok\n")
    (out / "proof" / "x.png").write_bytes(b"p1")
    (out / "shots" / "x.png").write_bytes(b"p2")  # renamed to shots-x.png
    proof.collect(out, dest, 7, "programmer")
    (out / "proof" / "cli.txt").write_text("second\n")
    proof.collect(out, dest, 8, "uiux")
    for run in proof.index(dest):
        for f in run["files"]:
            data, mime = proof.read(dest, f["stored"])
            assert len(data) == f["bytes"] and mime
            assert f["stored"] == f"r{run['run']}-{f['name']}"
            if f["kind"] == "text":
                assert proof.excerpt(dest, f["stored"]).strip()
    assert proof.read(dest, proof.latest(dest)["files"][0]["stored"])[0] == b"second\n"


def test_index_backfills_stored_for_old_entries(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "r3-a.txt").write_text("old")
    (dest / "proof.json").write_text('{"runs": [{"run": 3, "role": "programmer", "files": [{"name": "a.txt", "kind": "text", "bytes": 3}, 5]}]}')
    files = proof.latest(dest)["files"]
    assert files == [{"name": "a.txt", "kind": "text", "bytes": 3, "stored": "r3-a.txt"}]
    assert proof.read(dest, files[0]["stored"])[0] == b"old"
    assert proof.copy_latest(dest, tmp_path / "t") == ["a.txt"]


@pytest.mark.parametrize("sub,name", [("proof", "notes.txt"), ("shots", "page.png")])
def test_collect_refuses_linked_directory(tmp_path, sub, name):
    host, out = tmp_path / "host", tmp_path / "out"
    host.mkdir()
    out.mkdir()
    (host / name).write_bytes(b"host only")
    (out / sub).symlink_to(host, target_is_directory=True)
    res = proof.collect(out, tmp_path / "store", 1, "programmer")
    assert res.files == []
    assert res.skipped == [f"{sub}/: linked directory"]
    assert not (tmp_path / "store").exists()
