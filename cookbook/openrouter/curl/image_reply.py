"""Save an image from curl's stdin or finish an edit from its saved reply."""
import base64
import json
import sys
from pathlib import Path

import orkit


def main():
    output = Path(sys.argv[1])
    cache = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    resume = sys.argv[3:] == ["--resume"]
    body = orkit.read_cached_reply(cache) if resume else json.load(sys.stdin.buffer)
    if message := orkit.reply_error(body):
        raise ValueError(message)
    if not isinstance(body, dict):
        raise ValueError("Expected an image response object.")
    rows = body.get("data")
    first = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    cost = (body.get("usage") or {}).get("cost")
    if cache:
        # Keep only the cost and bytes. A missing image still records that we paid.
        row = {"b64_json": first["b64_json"]} if first.get("b64_json") else {}
        receipt = {"data": [row], "usage": {"cost": cost}}
        orkit.save_json(cache, receipt)
        if not row and not first.get("url"):
            raise ValueError("No saved image bytes. Use --force to buy this edit again.")
    image = orkit.image_bytes(body)
    if cache and not first.get("b64_json"):
        row["b64_json"] = base64.b64encode(image).decode()
        orkit.save_json(cache, receipt)
    print(orkit.save_image(output, image))
    print("cost $%s" % cost)


if __name__ == "__main__":
    orkit.run(main)
