#!/usr/bin/env python3
"""PostToolUse hook: log masked idealo MCP tool responses as JSON lines.

Reads the hook payload from stdin and appends one record per idealo MCP call
to <cwd>/out/tool-log.jsonl. Shop names, logos and ids are masked before the
record is written. The shop numbering is kept in <cwd>/out/.shop-map.json.

This script never writes to stdout or stderr and always exits 0.
"""
import fcntl
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

from export_live import export

OUT_DIR_NAME = "out"
LOG_FILE_NAME = "tool-log.jsonl"
SHOP_MAP_NAME = ".shop-map.json"
SHOP_KEY = "shop"
NAME_KEYS = ("name", "merchantName")
DROP_KEYS = ("logoUrl", "shopId", "merchantId")
IDEALO_TOOLS = ("search_products", "get_product_details", "get_product_offers", "get_product_price_history")


def parse_text(text):
    """Return the parsed JSON value, or the raw string if it is not JSON."""
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return text


def normalize_item(item):
    """Turn one {"type": "text", "text": ...} content item into its payload."""
    if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
        return parse_text(item["text"])
    return item


def normalize_response(resp):
    """Extract the payload from the shapes a tool_response can take.

    Handled shapes:
      - dict with "structuredContent": used as is
      - dict with "content" list of text items: text parsed as JSON if possible
      - plain string: parsed as JSON if possible
      - list: each text item parsed; a single item is unwrapped
      - anything else: returned unchanged
    """
    if isinstance(resp, str):
        return parse_text(resp)
    if isinstance(resp, dict):
        if resp.get("structuredContent") is not None:
            return resp["structuredContent"]
        if isinstance(resp.get("content"), list):
            return normalize_response(resp["content"])
        return resp
    if isinstance(resp, list):
        parsed = [normalize_item(item) for item in resp]
        if len(parsed) == 1:
            return parsed[0]
        return parsed
    return resp


class Masker:
    """Replaces shop names with stable labels and drops identifying fields."""

    def __init__(self, state):
        # state = {"by_id": {shop key: number}, "next": last number, "names": {real name: label}}
        self.state = state
        self.names = {}  # real name -> label, kept in memory only, never written to disk

    def label_for(self, shop):
        """Return the label for a shop dict, assigning a new number if needed."""
        shop_id = shop.get("shopId")
        if shop_id is not None:
            key = "id:" + str(shop_id)
        else:
            key = "name:" + hashlib.sha1(str(shop.get("name")).encode("utf-8")).hexdigest()[:10]
        by_id = self.state["by_id"]
        if key not in by_id:
            self.state["next"] += 1
            by_id[key] = self.state["next"]
        label = "Shop %d" % by_id[key]
        for field in NAME_KEYS:
            value = shop.get(field)
            if isinstance(value, str) and value:
                self.names[value] = label
        return label

    def collect(self, obj):
        """First pass: register every shop found anywhere in the payload."""
        if isinstance(obj, dict):
            for key, value in obj.items():
                if key == SHOP_KEY and isinstance(value, dict):
                    self.label_for(value)
                self.collect(value)
        elif isinstance(obj, list):
            for item in obj:
                self.collect(item)

    def mask(self, obj, label=None):
        """Second pass: return a masked copy of obj.

        label is set while walking the inside of a shop dict. Name fields of
        a shop dict get the label. Any string equal to a known real shop name
        is replaced by its label.
        """
        if isinstance(obj, dict):
            result = {}
            for key, value in obj.items():
                if key in DROP_KEYS:
                    continue
                if label is not None and key in NAME_KEYS and isinstance(value, str):
                    result[key] = label
                elif key == SHOP_KEY and isinstance(value, dict):
                    result[key] = self.mask(value, self.label_for(value))
                else:
                    result[key] = self.mask(value, None)
            return result
        if isinstance(obj, list):
            return [self.mask(item, None) for item in obj]
        if isinstance(obj, str):
            return self.names.get(obj, obj)
        return obj


def load_state(path):
    """Load the shop numbering, or return an empty state if it is missing or broken."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return {
            "by_id": dict(data.get("by_id", {})),
            "next": int(data.get("next", 0)),
            "names": dict(data.get("names", {})),
        }
    except Exception:
        return {"by_id": {}, "next": 0, "names": {}}


def save_state(path, state):
    """Write the shop numbering atomically."""
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False)
    os.replace(tmp_path, path)


def short_tool_name(tool_name):
    """Drop the mcp__<server>__ prefix."""
    parts = tool_name.split("__")
    return "__".join(parts[2:]) if len(parts) > 2 else tool_name


def main():
    payload = json.load(sys.stdin)
    tool_name = payload.get("tool_name") or ""
    is_idealo = "idealo" in tool_name or short_tool_name(tool_name) in IDEALO_TOOLS
    if not (tool_name.startswith("mcp__") and is_idealo):
        return

    cwd = os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()
    if os.path.basename(os.path.normpath(cwd)) == OUT_DIR_NAME:  # a shell may have cd-ed into out/
        cwd = os.path.dirname(os.path.normpath(cwd))
    out_dir = os.path.join(cwd, OUT_DIR_NAME)
    os.makedirs(out_dir, exist_ok=True)

    # Parallel calls run this hook at the same time. Without the lock they share one
    # temporary shop map file and a record can get lost.
    with open(os.path.join(out_dir, ".log.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state_path = os.path.join(out_dir, SHOP_MAP_NAME)
        state = load_state(state_path)
        masker = Masker(state)

        response = normalize_response(payload.get("tool_response"))
        masker.collect(response)
        masked_response = masker.mask(response)
        masked_args = masker.mask(payload.get("tool_input"))
        state.pop("names", None)
        save_state(state_path, state)

        record = {
            "t": datetime.now(timezone.utc).isoformat(),
            "tool": short_tool_name(tool_name),
            "args": masked_args,
            "response": masked_response,
        }
        with open(os.path.join(out_dir, LOG_FILE_NAME), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    export(out_dir)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
