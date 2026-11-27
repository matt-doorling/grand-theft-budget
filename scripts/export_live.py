#!/usr/bin/env python3
"""Export the running analysis for the live page, which needs no server.

Writes <out>/data.js (a snapshot of the run files, loaded by the page through
a <script> tag, because browsers block fetch on file:// pages) and copies the
live page and its images next to it. Open <out>/live.html in a browser.

Manual: python3 export_live.py <out dir>
"""
import fcntl
import json
import os
import shutil
import sys

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS_DIR = os.path.join(PLUGIN_DIR, "skills", "arbiter", "assets")
PAGE_FILES = (
    os.path.join(PLUGIN_DIR, "live", "live.html"),
    os.path.join(ASSETS_DIR, "bg.jpg"),
    os.path.join(ASSETS_DIR, "hero.jpg"),
)
DATA_FILES = ("profile-a.md", "profile-b.md", "tool-log.jsonl",
              "argument-a.md", "argument-b.md", "verdict.json")


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def export(out_dir):
    """Refresh data.js and the page files in out_dir."""
    os.makedirs(out_dir, exist_ok=True)
    # Hooks of parallel agents run at the same time: serialise, so the newest snapshot wins.
    with open(os.path.join(out_dir, ".export.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for source in PAGE_FILES:
            if os.path.isfile(source):
                shutil.copy2(source, out_dir)
        files = {}
        for name in DATA_FILES:
            text = read_text(os.path.join(out_dir, name))
            if text is not None:
                files[name] = text
        if os.path.isfile(os.path.join(out_dir, "verdict.html")):
            files["verdict.html"] = ""  # only its existence matters
        target = os.path.join(out_dir, "data.js")
        with open(target + ".tmp", "w", encoding="utf-8") as fh:
            fh.write("window.arbiterData(" + json.dumps({"files": files}) + ");\n")
        os.replace(target + ".tmp", target)


if __name__ == "__main__":
    export(os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "out"))
