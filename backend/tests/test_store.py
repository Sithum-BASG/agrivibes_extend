import pytest
from langgraph.store.memory import InMemoryStore

from agrivibe.core.store import open_store


async def test_open_store_without_url_is_in_memory():
    async with open_store("") as store:
        assert isinstance(store, InMemoryStore)


async def test_open_store_bad_url_raises_clear_error():
    with pytest.raises(RuntimeError) as caught:
        async with open_store("postgresql://u:secret@127.0.0.1:9/x"):
            pass
    error = caught.value
    assert "Could not reach Postgres at 127.0.0.1" in str(error)
    assert "docker compose up -d postgres" in str(error)
    assert "secret" not in str(error)
