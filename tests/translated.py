"""A translated block is found by the source block it came from: it has an
id of its own, and records its source's in `@canonical`."""


def _all(blocks: dict):
    for block_id, block in blocks.items():
        yield block_id, block
        for holder in (block, block.get("data") or {}):
            if isinstance(holder.get("blocks"), dict):
                yield from _all(holder["blocks"])


def block(translation, source_id: str) -> dict:
    """The block of `translation` translated from the block `source_id`."""
    found = [
        b for _, b in _all(translation.blocks or {}) if b.get("@canonical") == source_id
    ]
    assert len(found) == 1, f"{len(found)} blocks from {source_id}"
    return found[0]


def layout(translation) -> list[str]:
    """The page's layout, as the source blocks its blocks came from."""
    return [
        translation.blocks[i]["@canonical"] for i in translation.blocks_layout["items"]
    ]
