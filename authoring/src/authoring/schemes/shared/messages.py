"""Shared message serialization and printing for all agent schemes.

Extracts the duplicated serialize/print boilerplate into a single module.
"""

from __future__ import annotations

from autogen_core import Image


def serialize_messages(messages) -> list[dict]:
    """Convert AutoGen messages to JSON-serializable dicts."""
    out = []
    for msg in messages:
        source = getattr(msg, "source", "?")
        content = getattr(msg, "content", "")

        # Structured output: Pydantic model (e.g., ReviewDecision)
        if hasattr(content, "model_dump"):
            out.append({
                "source": source, "type": "structured",
                "content": content.model_dump(),
            })
        elif isinstance(content, str) and content.strip():
            out.append({"source": source, "type": "text", "content": content})
        elif isinstance(content, list):
            for item in content:
                if hasattr(item, "name") and hasattr(item, "arguments"):
                    out.append({
                        "source": source, "type": "tool_call",
                        "name": item.name, "arguments": item.arguments,
                    })
                elif hasattr(item, "name") and hasattr(item, "content"):
                    rc = item.content if isinstance(item.content, str) else str(item.content)
                    out.append({
                        "source": source, "type": "tool_result",
                        "name": item.name, "content": rc,
                    })
                elif isinstance(item, str):
                    out.append({"source": source, "type": "text", "content": item})
                elif isinstance(item, Image):
                    data_uri = None
                    try:
                        data_uri = item.data_uri
                    except Exception:
                        pass
                    out.append({
                        "source": source, "type": "image",
                        "content": data_uri or "[screenshot]",
                    })
    return out


def print_messages(messages) -> None:
    """Print AutoGen messages to stderr for debugging."""
    for msg in messages:
        source = getattr(msg, "source", "?")
        content = getattr(msg, "content", "")

        # Structured output: Pydantic model (e.g., ReviewDecision)
        if hasattr(content, "model_dump"):
            dumped = content.model_dump()
            print(f"  [{source}] {dumped}")
        elif isinstance(content, str) and content.strip():
            print(f"  [{source}] {content[:200]}")
        elif isinstance(content, list):
            for item in content:
                if hasattr(item, "name") and hasattr(item, "arguments"):
                    print(f"  [{source}] call: {item.name}({item.arguments[:100]}...)")
                elif hasattr(item, "name") and hasattr(item, "content"):
                    result_str = item.content[:100] if isinstance(item.content, str) else str(item.content)[:100]
                    print(f"  [{source}] result: {item.name} -> {result_str}...")
                elif isinstance(item, Image):
                    print(f"  [{source}] [screenshot image]")
                elif isinstance(item, str):
                    print(f"  [{source}] {item[:200]}")
