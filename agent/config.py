"""Runtime configuration shared by the scout components."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScoutConfig:
    """Tunable limits and endpoints. Defaults are deliberately conservative."""

    model: str = "qwen2.5-coder:7b"
    ollama_url: str = "http://localhost:11434"
    max_steps: int = 15
    session_page_limit: int = 30
    domain_page_limit: int = 10
    delay_range: tuple[float, float] = (2.0, 6.0)
    allow_instagram: bool = False
    instagram_hosts: tuple[str, ...] = ("instagram.com",)
    user_agent: str = "boheme-scout/0.1 (read-only artist research)"
    max_text_chars: int = 4000

    def __post_init__(self) -> None:
        low, high = self.delay_range
        if low < 0 or high < low:
            raise ValueError(f"delay_range must satisfy 0 <= min <= max, got {self.delay_range}")
        if self.max_steps < 1:
            raise ValueError(f"max_steps must be at least 1, got {self.max_steps}")
        if self.session_page_limit < 1 or self.domain_page_limit < 1:
            raise ValueError("page limits must be at least 1")

    def is_instagram(self, netloc: str) -> bool:
        """Return True when ``netloc`` belongs to a configured Instagram host."""
        host = netloc.lower()
        return any(host == h or host.endswith("." + h) for h in self.instagram_hosts)
