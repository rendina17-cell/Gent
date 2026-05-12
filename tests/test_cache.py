# tests/test_cache.py
import threading
import pytest
import backend.cache as cache_mod


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    cache_mod._local = threading.local()
    yield
    conn = getattr(cache_mod._local, "conn", None)
    if conn:
        conn.close()
    cache_mod._local = threading.local()


def test_get_returns_none_on_miss():
    key = cache_mod.make_key({"make": "generac", "service_type": "annual"})
    assert cache_mod.get(key) is None


def test_put_and_get_roundtrip():
    key = cache_mod.make_key({"make": "generac", "model": "22kw", "service_type": "annual"})
    result = {"parts": [{"name": "Oil filter", "category": "Filters"}]}
    cache_mod.put(key, result)
    assert cache_mod.get(key) == result


def test_make_key_normalizes_case():
    key1 = cache_mod.make_key({"make": "Generac", "service_type": "Annual"})
    key2 = cache_mod.make_key({"make": "generac", "service_type": "annual"})
    assert key1 == key2


def test_make_key_treats_none_and_empty_as_equal():
    key1 = cache_mod.make_key({"make": "generac", "repair_target": None})
    key2 = cache_mod.make_key({"make": "generac", "repair_target": ""})
    assert key1 == key2


def test_put_overwrites_existing_key():
    key = cache_mod.make_key({"make": "generac", "service_type": "annual"})
    cache_mod.put(key, {"parts": []})
    cache_mod.put(key, {"parts": [{"name": "New"}]})
    assert cache_mod.get(key) == {"parts": [{"name": "New"}]}
