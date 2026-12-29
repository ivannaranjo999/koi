"""config.py is split by responsibility (T-508): the parts stand alone, and the secrets state has one owner."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from koi import config, config_builders, config_secrets, config_sections, config_template, remote_data

PARTS = (config_sections, config_builders, config_secrets, config_template)


@pytest.mark.parametrize("part", PARTS, ids=lambda m: m.__name__)
def test_each_part_imports_on_its_own_without_config(part):
    code = f"import sys, {part.__name__}; sys.exit('koi.config' in sys.modules)"
    src = str(Path(config.__file__).parents[1])
    assert subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": src}).returncode == 0


def test_loaded_env_values_are_tracked_in_config_secrets(tmp_path):
    env = tmp_path / "x.env"
    env.write_text("KOI_T508_DUMMY=dummy\n")
    config_secrets.load_dotenv(env)
    assert config_secrets._from_files == {"KOI_T508_DUMMY": "dummy"}
    assert "KOI_T508_DUMMY" not in config_secrets._from_files  # the import-time dict, not the one the code uses
    assert config_secrets._real_env("KOI_T508_DUMMY") is None


def test_remote_data_reads_the_live_names():
    config_secrets._from_files["KOI_T508_DUMMY"] = "dummy"
    assert "KOI_T508_DUMMY" in remote_data.env_file_names()
