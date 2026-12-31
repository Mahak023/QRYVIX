"""Backward-compatible entrypoint wrapping QRYVIX's LangGraph BI Agent."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

_SRC = str(Path(__file__).resolve().parent.parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from qryvix.agent import QRYVIXAgent, create_default_agent  # noqa: E402


def main() -> int:
    question = (
        " ".join(sys.argv[1:])
        if len(sys.argv) > 1
        else "Why did revenue drop in June compared to May?"
    )
    bi_agent = create_default_agent(use_sqlite_checkpointer=True)
    try:
        response = bi_agent.ask(question, thread_id=f"cli:{uuid.uuid4()}")
        print(
            f"Backend: {response.llm_backend} | Intent: {response.intent} | Latency: {response.latency_ms:.0f} ms"
        )
        print(
            f"Tokens: {response.token_usage.total_tokens} | Grounded: {response.grounding.is_grounded}"
        )
        if response.queries:
            print("\nExecuted SQL:")
            for sql in response.queries:
                print(sql)
        print("\nAnswer:")
        print(response.answer)
    finally:
        bi_agent.close()
    return 0


__all__ = ["QRYVIXAgent", "create_default_agent", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
