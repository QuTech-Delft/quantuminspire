import inspect
import os
from pathlib import Path
from typing import Optional

import pytest
from _pytest.monkeypatch import MonkeyPatch
from pydantic import PrivateAttr

from quantuminspire.api import Api


class TestBaseDirMixin:
    _override_base_dir: Optional[Path] = PrivateAttr(default=None)

    @classmethod
    def base_dir(cls) -> Path:
        assert cls._override_base_dir is not None
        return cls._override_base_dir


@pytest.fixture(autouse=True)
def clean_qi2_env(monkeypatch: MonkeyPatch) -> None:
    """Make sure QI2_ variables in a developer's shell (e.g. QI2_DEV_HOST) don't leak into the tests."""
    for name in os.environ:
        if name.upper().startswith("QI2_"):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def mock_refresh_auth_tokens(request: pytest.FixtureRequest, monkeypatch: MonkeyPatch) -> None:
    if request.node.get_closest_marker("keep_auth_tokens_wrapper"):
        return

    for name, method in inspect.getmembers(Api, predicate=inspect.isfunction):
        if hasattr(method, "__wrapped__"):
            monkeypatch.setattr(Api, name, method.__wrapped__)
