import pytest

from app.store import Store


@pytest.fixture
def store() -> Store:
    """A fresh store per test, loaded from the real data/ folder (read-only)."""
    return Store.from_directory()
