"""Shared runtime state across user and admin handlers."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import time

from bot.bot_api import BotApiClient
from bot.config import Config
from bot.database import Database
from bot.nightheast_api import NightheastFile


@dataclass
class PendingBatch:
    user_id: int
    files: list[NightheastFile]
    terabox_url: str = ""
    access_code: str = ""
    selected: set[int] = field(default_factory=set)
    created_at: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        if not self.selected and self.files:
            self.selected = set(range(len(self.files)))


@dataclass
class AdminPrompt:
    mode: str
    menu_msg_id: int | None = None


@dataclass
class UserPrompt:
    mode: str
    menu_msg_id: int | None = None


class AppState:
    """Container for shared bot services and in-memory transient state."""

    def __init__(
        self,
        config: Config,
        db: Database,
        bot_api: BotApiClient,
    ) -> None:
        self.config = config
        self.db = db
        self.bot_api = bot_api
        self.bot_username: str = ""
        self.download_semaphore = asyncio.Semaphore(config.max_concurrent_downloads)
        self.active_user_tasks: set[int] = set()
        self.pending_batches: dict[str, PendingBatch] = {}
        self.admin_prompts: dict[int, AdminPrompt] = {}
        self.user_prompts: dict[int, UserPrompt] = {}

    def prune_batches(self, max_age_seconds: float = 3600.0) -> None:
        now = time.monotonic()
        expired = [
            token
            for token, batch in self.pending_batches.items()
            if (now - batch.created_at) > max_age_seconds
        ]
        for token in expired:
            self.pending_batches.pop(token, None)
