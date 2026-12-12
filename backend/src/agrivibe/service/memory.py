"""Reading and deleting what is saved about a farmer."""

import logging
from typing import cast

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.store.base import BaseStore

from agrivibe.agents.orchestrator.memory import (
    FACTS_KEY,
    checkpoint_thread_id,
    facts_namespace,
    read_facts,
    threads_namespace,
)

logger = logging.getLogger(__name__)

# How many thread index items to fetch per store search while forgetting.
_PAGE = 100


class MemoryUnavailable(Exception):
    """The store could not be reached."""


class MemoryService:
    """Shows a farmer their saved facts, and forgets the farmer on request."""

    def __init__(self, store: BaseStore, checkpointer: BaseCheckpointSaver | None):
        """Initializes the service.

        Args:
            store: The farmers' long-term memory: their facts and the index of their conversations.
            checkpointer: Where the conversations themselves are saved. None skips deleting them.
        """
        self.store = store
        self.checkpointer = checkpointer

    async def facts(self, user_id: str) -> dict | None:
        """Returns the farmer's saved facts, or None when nothing is saved.

        Raises:
            MemoryUnavailable: The store could not be read.
        """
        try:
            facts = await read_facts(self.store, user_id)
        except Exception as error:
            logger.exception("Could not read the saved facts")
            raise MemoryUnavailable from error
        return dict(cast(dict, facts)) if facts is not None else None

    async def forget(self, user_id: str) -> tuple[bool, int]:
        """Deletes the farmer's facts, then each of their conversations and its index entry.

        Safe to repeat: a second call finds nothing and deletes nothing. A conversation's
        index entry is removed only after its checkpoints, so a call that fails part way
        can be retried.

        Returns:
            Whether facts were deleted, and how many conversations were.

        Raises:
            MemoryUnavailable: The store could not be read or written.
        """
        try:
            facts_ns = facts_namespace(user_id)
            deleted_facts = await self.store.aget(facts_ns, FACTS_KEY) is not None
            if deleted_facts:
                await self.store.adelete(facts_ns, FACTS_KEY)
            deleted_threads = 0
            threads_ns = threads_namespace(user_id)
            # Each page is deleted before the next search, so the search always starts at the top.
            while items := await self.store.asearch(threads_ns, limit=_PAGE):
                for item in items:
                    if self.checkpointer is not None:
                        await self.checkpointer.adelete_thread(checkpoint_thread_id(user_id, item.key))
                    await self.store.adelete(threads_ns, item.key)
                    deleted_threads += 1
        except Exception as error:
            logger.exception("Could not forget the farmer")
            raise MemoryUnavailable from error
        return deleted_facts, deleted_threads
