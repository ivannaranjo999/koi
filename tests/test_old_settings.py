"""A project file of an older koi, with the section of the removed Telegram support (T-605)."""

import os

from engine_helpers import FixedBudget
from koi import config, doctor, paths
from koi.engine import Engine
from koi.projects import init_project

from conftest import FakeRunner

OLD = "telegram:\n  chat_ids: [1]\n"


def test_koi_starts_with_the_old_section_and_doctor_names_the_file(repo, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    init_project(repo, "demo")
    assert doctor.check_old_settings(config.load("demo")) == []
    path = paths.project_config("demo")
    path.write_text(path.read_text() + OLD)
    paths.ensure_secret_file(paths.secrets_env(), "")
    paths.secrets_env().write_text("TELEGRAM_BOT_TOKEN=123:abc\n")

    cfg = config.load("demo")
    Engine(cfg, runner=FakeRunner(lambda r, s: None), budget=FixedBudget()).tick()

    [check] = doctor.check_old_settings(cfg)
    assert check.ok and not check.required and str(path) in check.detail and "telegram" in check.detail
    assert "TELEGRAM_BOT_TOKEN" not in os.environ  # a token left in an .env file reaches no agent
