"""The settings code is split over modules behind `koi.settings`: each imports on its own and RESET exists once."""

import subprocess
import sys

import pytest

from koi import settings, settings_schema

PARTS = ("settings_schema", "settings_sections", "settings_registry", "settings_values", "settings_text",
         "settings_page")


@pytest.mark.parametrize("name", PARTS)
def test_imports_alone_and_without_the_hub(name):
    code = f"import sys, koi.{name}; sys.exit('koi.settings' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def test_reset_is_the_same_object():
    assert settings.RESET is settings_schema.RESET
