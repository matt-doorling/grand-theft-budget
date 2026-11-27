#!/usr/bin/env python3
"""Build out/verdict.html from the verdict template, out/verdict.json and the idealo call log.

Hook mode (default): reads the PostToolUse payload from stdin and acts only when
a Write targets a file ending in out/verdict.json. Silent, always exits 0.

Manual mode: python3 build_page.py --cwd <dir> builds from <dir>/out and prints
one line: "built <path>" or the error.
"""
import base64
import json
import os
import re
import sys

from build_evidence import build as build_evidence
from export_live import export

TEMPLATE_REL_PATH = os.path.join("skills", "arbiter", "verdict-template.html")
PLACEHOLDER_RE = re.compile(r"/\*(VERDICT_JSON|TOOL_LOG_JSON)\*/")
EXCERPT_CHARS = 2500
VERDICT_SUFFIX = "out/verdict.json"


ASSET_REL_DIR = os.path.join("skills", "arbiter", "assets")
# url(assets/x.jpg), url('assets/x.jpg'), url("assets/x.jpg") and src="assets/x.jpg" (also single quotes)
ASSET_REF_RE = re.compile(
    r"""(?P<pre>url\(\s*['"]?|src\s*=\s*['"])assets/(?P<name>[\w-]+\.(?:jpe?g|png|webp|svg))(?P<post>['"]?\s*\)|['"])""",
    re.IGNORECASE,
)
MIME_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}


def plugin_root():
    """Plugin root via CLAUDE_PLUGIN_ROOT, or the folder above this script."""
    root = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if not root:
        here = os.path.dirname(os.path.abspath(__file__))
        root = os.path.join(here, "..")
    return root


def template_path():
    """Locate the template via CLAUDE_PLUGIN_ROOT, or relative to this script."""
    return os.path.join(plugin_root(), TEMPLATE_REL_PATH)


def inline_assets(text):
    """Replace local asset references with base64 data URIs. Missing files stay unchanged."""
    assets_dir = os.path.join(plugin_root(), ASSET_REL_DIR)

    def replace(match):
        name = match.group("name")
        mime = MIME_TYPES[os.path.splitext(name)[1].lower()]
        try:
            with open(os.path.join(assets_dir, name), "rb") as fh:
                data = base64.b64encode(fh.read()).decode("ascii")
        except OSError:
            return match.group(0)
        return "%sdata:%s;base64,%s%s" % (match.group("pre"), mime, data, match.group("post"))

    return ASSET_REF_RE.sub(replace, text)


def embed_json(obj):
    """Serialize obj so it is safe inside a <script> block."""
    text = json.dumps(obj, ensure_ascii=False)
    # "</" can only occur inside JSON strings, where "<\/" decodes to the same
    # text, so this keeps the value intact while preventing an early </script>.
    return text.replace("</", "<\\/")


def compact_log(log_path):
    """Turn tool-log.jsonl into a short list with a response excerpt per call."""
    records = []
    if not os.path.isfile(log_path):
        return records
    with open(log_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            response = rec.get("response")
            records.append({
                "t": rec.get("t"),
                "tool": rec.get("tool"),
                "args": rec.get("args"),
                "excerpt": json.dumps(response, indent=2, ensure_ascii=False)[:EXCERPT_CHARS],
                "bytes": len(json.dumps(response)),
            })
    return records


EVIDENCE_FILES = {"A": "evidence-a.json", "B": "evidence-b.json"}
LOW_RATING = 3.5
LOW_RATING_COUNT = 50
BIG_PRICE_GAP_PCT = 25


def load_evidence(out_dir, name):
    """Return the parsed evidence file, or None when it is missing or broken."""
    try:
        with open(os.path.join(out_dir, name), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def is_empty(value):
    """True for None, empty strings/lists/dicts, and dicts whose values are all empty."""
    if value is None or value == "" or value == [] or value == {}:
        return True
    if isinstance(value, dict):
        return all(is_empty(v) for v in value.values())
    return False


def fill(target, key, value):
    """Set target[key] from evidence, but only if the judge left it missing or empty."""
    if value is not None and is_empty(target.get(key)):
        target[key] = value


def wish_key(wish, index):
    """Map a verdict wish to "A" or "B" via its person/wish field, else by position."""
    for field in ("person", "wish"):
        value = str(wish.get(field) or "").strip().upper()
        if value in EVIDENCE_FILES:
            return value
    return "AB"[index] if index < 2 else None


def offer_total(offer):
    total = offer.get("total_price")
    if total is None:
        total = (offer.get("price") or 0) + (offer.get("shipping") or 0)
    return float(total)


def build_ladder(offers):
    ladder = []
    for offer in sorted(offers, key=offer_total):
        rating = offer.get("rating") or {}
        avg = rating.get("avg")
        if avg is None:
            flag = "unrated"
        elif avg < LOW_RATING or offer.get("invoice") is False:
            flag = "warning"
        else:
            flag = "ok"
        ladder.append({
            "label": offer.get("label"),
            "total": offer_total(offer),
            "rating_avg": avg,
            "rating_count": rating.get("count"),
            "invoice": offer.get("invoice"),
            "flag": flag,
        })
    return ladder


def build_offer_signal(offers):
    ordered = sorted(offers, key=offer_total)
    cheapest_total = offer_total(ordered[0])
    ties = [o for o in ordered if offer_total(o) == cheapest_total]
    # among offers tied on price prefer the best documented one: invoice, stated returns, then rating
    def documented(o):
        r = o.get("rating") or {}
        return (o.get("invoice") is True, o.get("return_days") is not None, r.get("avg") or 0, r.get("count") or 0)
    cheapest = max(ties, key=documented)
    higher = [offer_total(o) for o in ordered if offer_total(o) > cheapest_total]
    next_total = min(higher) if higher else None
    gap_pct = round(100 * (next_total - cheapest_total) / next_total, 1) if next_total else None

    rating = cheapest.get("rating") or {}
    avg = rating.get("avg")
    count = rating.get("count")
    warnings = 0
    if avg is not None and avg < LOW_RATING:
        warnings += 1
    if avg is not None and count is not None and count < LOW_RATING_COUNT:
        warnings += 1
    if cheapest.get("invoice") is False:
        warnings += 1
    if cheapest.get("marketplace") and avg is None:
        warnings += 1
    if cheapest.get("return_days") is None:
        warnings += 1
    if gap_pct is not None and gap_pct > BIG_PRICE_GAP_PCT:
        warnings += 1

    return {
        "cheapest_total": cheapest_total,
        "next_total": next_total,
        "gap_pct": gap_pct,
        "rating": {"avg": avg, "count": count},
        "invoice": cheapest.get("invoice"),
        "return_days": cheapest.get("return_days"),
        "warning_count": warnings,
    }


def build_user_reviews(evidence):
    reviews = evidence.get("user_reviews") or {}
    raw = reviews.get("distribution") or []
    total = sum(int(d.get("count") or 0) for d in raw)
    distribution = []
    for d in raw:
        count = int(d.get("count") or 0)
        percent = d.get("percent")
        if percent is None:
            percent = round(100 * count / total) if total else 0
        distribution.append({"rating": d.get("rating"), "count": count, "percent": percent})
    avg = reviews.get("avg")
    count = reviews.get("count")
    if avg is None and count is None and not distribution:
        return {"avg": None, "count": None, "distribution": []}
    return {"avg": avg, "count": count, "distribution": distribution}


def enrich_wish(wish, evidence):
    """Fill missing wish fields from evidence. Computes everything first, then applies."""
    offers = [o for o in (evidence.get("offers") or []) if isinstance(o, dict)]
    image_url = evidence.get("image_url")
    history = [{"date": p["date"], "price": p["price"]}
               for p in ((evidence.get("history") or {}).get("series") or [])]
    user_reviews = build_user_reviews(evidence)
    price = ladder = offer_signal = None
    if offers:
        price = min(offer_total(o) for o in offers)
        ladder = build_ladder(offers)
        offer_signal = build_offer_signal(offers)

    fill(wish, "image_url", image_url)
    fill(wish, "price", price)
    fill(wish, "history_series", history)
    fill(wish, "ladder", ladder)
    if offer_signal is not None:
        current = wish.get("offer_signal")
        if not isinstance(current, dict):
            current = {}
            wish["offer_signal"] = current
        for key, value in offer_signal.items():
            if is_empty(current.get(key)):
                current[key] = value
    product = wish.get("product_signal")
    if not isinstance(product, dict):
        product = {}
        wish["product_signal"] = product
    product.setdefault("tests", [])
    product.setdefault("note", "")
    fill(product, "user_reviews", user_reviews)


def enrich_verdict(verdict, out_dir):
    """Enrich verdict["wishes"] in memory. Judge values win; broken evidence is skipped silently."""
    wishes = verdict.get("wishes")
    if not isinstance(wishes, list):
        return verdict
    for index, wish in enumerate(wishes):
        if not isinstance(wish, dict):
            continue
        key = wish_key(wish, index)
        if key is None:
            continue
        evidence = load_evidence(out_dir, EVIDENCE_FILES[key])
        if evidence is None:
            continue
        try:
            enrich_wish(wish, evidence)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return verdict


def complete_verdict(verdict, out_dir):
    """Add what the judge leaves out because the evidence files already hold it:
    buy_url and price_as_of per merchant, source and kind per number."""
    evidence = {key: load_evidence(out_dir, name) or {} for key, name in EVIDENCE_FILES.items()}
    sources = {f.get("id"): f.get("source") for e in evidence.values()
               for f in e.get("facts") or [] if isinstance(f, dict)}
    for number in verdict.get("numbers") or []:
        if not isinstance(number, dict):
            continue
        number.setdefault("kind", "evidence")
        if not number.get("source"):
            found = [sources.get(i) for i in number.get("facts") or []]
            number["source"] = ", ".join(dict.fromkeys(s for s in found if s))
    for merchant in verdict.get("merchants") or []:
        if not isinstance(merchant, dict):
            continue
        data = evidence.get(merchant.get("wish")) or {}
        for offer in data.get("offers") or []:
            if isinstance(offer, dict) and offer.get("label") == merchant.get("label"):
                if offer.get("buy_url"):
                    merchant["buy_url"] = offer["buy_url"]
                if data.get("price_as_of"):
                    merchant["price_as_of"] = data["price_as_of"]
                break
    return verdict


def build_in(out_dir):
    """Build out_dir/verdict.html and return its path."""
    with open(os.path.join(out_dir, "verdict.json"), encoding="utf-8") as fh:
        verdict = json.load(fh)
    verdict = complete_verdict(verdict, out_dir)
    # Written back, because the live page reads verdict.json directly.
    target = os.path.join(out_dir, "verdict.json")
    with open(target + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(verdict, fh, ensure_ascii=False, indent=1)
    os.replace(target + ".tmp", target)
    verdict = enrich_verdict(verdict, out_dir)
    with open(template_path(), encoding="utf-8") as fh:
        template = fh.read()
    if "/*VERDICT_JSON*/" not in template:
        raise ValueError("template lacks the /*VERDICT_JSON*/ placeholder")
    # Inline images in the template only, so verdict data is never rewritten.
    template = inline_assets(template)

    values = {
        "VERDICT_JSON": embed_json(verdict),
        "TOOL_LOG_JSON": embed_json(compact_log(os.path.join(out_dir, "tool-log.jsonl"))),
    }
    # Single pass, so replaced text is never scanned for placeholders again.
    html = PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], template)

    out_path = os.path.join(out_dir, "verdict.html")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return out_path


def hook_main():
    payload = json.load(sys.stdin)
    if payload.get("tool_name") != "Write":
        return
    file_path = (payload.get("tool_input") or {}).get("file_path") or ""
    path = os.path.abspath(file_path)
    out_dir = os.path.dirname(path)
    if os.path.basename(out_dir) != "out":
        return
    # The verdict file's own folder is the out/ directory to build from.
    try:
        if path.replace("\\", "/").endswith(VERDICT_SUFFIX):
            build_in(out_dir)
        elif re.search(r"pick-[ab]\.json$", path):
            build_evidence(path)
    finally:
        export(out_dir)  # refresh the live page after every file of the run


def manual_main(cwd):
    out_dir = os.path.join(os.path.abspath(cwd), "out")
    print("built " + build_in(out_dir))
    export(out_dir)


if __name__ == "__main__":
    if "--cwd" in sys.argv:
        try:
            manual_main(sys.argv[sys.argv.index("--cwd") + 1])
            sys.exit(0)
        except Exception as exc:
            print("error: %s" % exc)
            sys.exit(1)
    try:
        hook_main()
    except Exception:
        pass
    sys.exit(0)
