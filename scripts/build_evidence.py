#!/usr/bin/env python3
"""Build out/evidence-<a|b>.json from the masked idealo log, without a model.

The data agent only picks the product and writes out/pick-<a|b>.json:
  {"wish": "...", "productRef": "...", "label_word": "Bike", "note": "why this match"}
Everything else is computed from out/tool-log.jsonl.

Manual: python3 build_evidence.py out/pick-a.json
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

MAX_OFFERS = 12


def eur(value):
    """"1.299,00 €" -> 1299.0; None when there is no number."""
    if isinstance(value, (int, float)):
        return float(value)
    text = re.sub(r"[^\d.,-]", "", str(value or ""))
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def money(value):
    return "%.2f EUR" % value


def read_log(path):
    records = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                records.append(json.loads(line))
            except ValueError:
                continue
    return records


def collect(records, ref):
    """Return (search result, details, offers by key, price history) for one product."""
    search, details, history, offers = {}, {}, {}, {}
    for record in records:
        response = record.get("response")
        if not isinstance(response, dict):
            continue
        tool = record.get("tool")
        if tool == "search_products":
            for item in response.get("results") or []:
                if item.get("productRef") == ref:
                    search = item
            continue
        if (record.get("args") or {}).get("productRef") != ref:
            continue
        if tool == "get_product_details":
            details = response
        elif tool == "get_product_price_history":
            history = response.get("priceTrend") or {}
        if tool in ("get_product_details", "get_product_offers"):
            for offer in response.get("offers") or []:
                offers[offer.get("key") or json.dumps(offer, sort_keys=True)] = offer
    return search, details, list(offers.values()), history


def convert_offer(raw):
    price = eur(raw.get("price"))
    if price is None:
        return None
    shipping = eur(raw.get("minShippingCost")) or 0.0
    shop = raw.get("shop") or {}
    rating = shop.get("rating") or {}
    delivery = raw.get("delivery") or {}
    return {
        "price": price, "shipping": shipping, "total_price": round(price + shipping, 2),
        "delivery": {"earliest": delivery.get("earlyDeliveryDate"), "latest": delivery.get("lateDeliveryDate"),
                     "status": delivery.get("deliveryStatus")},
        "rating": {"avg": rating.get("avg"), "count": rating.get("count") or 0},
        "marketplace": bool(shop.get("isMarketplace")),
        "invoice": any((p or {}).get("costCode") == "INV" for p in raw.get("payments") or []),
        "return_days": raw.get("freeReturnDays"),
        "buy_url": raw.get("relocatorUrl"),
        "_freshness": raw.get("freshness"),
    }


def convert_history(trend, details):
    points = []
    source = trend.get("history")
    cents = not source
    if cents:
        source = (details.get("priceTrend") or {}).get("history") or []
    for point in source:
        price = point.get("price")
        price = price / 100 if cents and isinstance(price, (int, float)) else eur(price)
        date = point.get("dateTimeISO")
        if not date and point.get("dateTime"):
            date = datetime.fromtimestamp(point["dateTime"] / 1000, timezone.utc).isoformat()
        if price is not None and date:
            points.append({"date": date[:10], "price": price})
    points.sort(key=lambda p: p["date"])
    if not points:
        return {"series": [], "points": 0}
    prices = [p["price"] for p in points]
    low = min(points, key=lambda p: p["price"])
    jump = None
    for before, after in zip(points, points[1:]):
        change = abs(after["price"] - before["price"])
        if change and (jump is None or change > abs(jump["to"] - jump["from"])):
            jump = {"date": after["date"], "from": before["price"], "to": after["price"]}
    stats = trend.get("statistics") or {}
    current = eur(stats.get("currentPrice"))
    return {
        "min": min(prices), "max": max(prices), "avg": round(sum(prices) / len(prices), 2),
        "current": prices[-1] if current is None else current,
        "low_date": (stats.get("lowestPriceDate") or low["date"])[:10],
        "jump": jump, "granularity": trend.get("samplingGranularity"), "points": len(points), "series": points,
    }


def build(pick_path):
    """Write the evidence file that belongs to pick_path and return its path."""
    out_dir = os.path.dirname(os.path.abspath(pick_path))
    side = re.search(r"pick-([ab])\.json$", pick_path).group(1)
    with open(pick_path, encoding="utf-8") as fh:
        pick = json.load(fh)
    ref = pick["productRef"]
    word = str(pick.get("label_word") or "Wish " + side.upper()).strip()
    search, details, raw_offers, trend = collect(read_log(os.path.join(out_dir, "tool-log.jsonl")), ref)

    offers = sorted(filter(None, map(convert_offer, raw_offers)), key=lambda o: o["total_price"])[:MAX_OFFERS]
    freshness = max((o.pop("_freshness") or "" for o in offers), default="")
    offers = [dict({"label": "%s Shop %d" % (word, n)}, **o) for n, o in enumerate(offers, 1)]
    history = convert_history(trend, details)
    reviews = (details.get("userReviews") or {}).get("summary") or {}
    tests = [{"provider": t.get("providerName"), "rating": t.get("ratingValue"), "variant": t.get("shortDescription")}
             for t in (details.get("testReports") or {}).get("list") or []]
    specs = {}
    for group in (details.get("productSpecification") or {}).get("groups") or []:
        for attribute in group.get("attributes") or []:
            if len(specs) < 6 and attribute.get("name"):
                specs[attribute["name"]] = attribute.get("value")
    badge = (details.get("badges") or search.get("badges") or {}).get("bargain") or {}
    autogenerated = bool((details.get("expertReview") or {}).get("autogenerated"))
    name = details.get("name") or search.get("name") or ref

    facts, warnings = [], []
    prefix = "F" if side == "a" else "L"

    def fact(text, source):
        facts.append({"id": "%s%d" % (prefix, len(facts) + 1), "text": text, "source": source})
        return facts[-1]["id"]

    def warn(kind, text, source):
        warnings.append({"type": kind, "text": text, "fact": fact(text, source)})

    fact("Selected product: %s. %s" % (name, pick.get("note") or ""), "search_products")
    if badge.get("discountRate") is not None:
        fact("Discount badge: %s%% (tags: %s)." % (badge["discountRate"], ", ".join(badge.get("tags") or []) or "none"),
             "get_product_details")
    if offers:
        first = offers[0]
        rating = first["rating"]
        rated = "unrated" if rating["avg"] is None else "rated %s from %s ratings" % (rating["avg"], rating["count"])
        fact("Cheapest total %s at %s; %d offers collected." % (money(first["total_price"]), first["label"], len(offers)),
             "get_product_offers")
        fact("%s: %s, invoice %s, free return days %s, delivery by %s." % (
            first["label"], rated, "yes" if first["invoice"] else "no", first["return_days"] or "not stated",
            first["delivery"]["latest"] or "not stated"), "get_product_offers")
        if len(offers) > 1:
            gap = offers[1]["total_price"] - first["total_price"]
            pct = 100 * gap / offers[1]["total_price"] if offers[1]["total_price"] else 0
            text = "Next offer: %s at %s, %s more (cheapest is %.1f%% below)." % (
                money(offers[1]["total_price"]), offers[1]["label"], money(gap), pct)
            if pct > 25:
                warn("price_outlier", text, "get_product_offers")
            else:
                fact(text, "get_product_offers")
        if rating["avg"] is not None and (rating["avg"] < 3.5 or rating["count"] < 50):
            warn("shop_rating", "%s has a weak rating basis: %s from %s ratings." % (
                first["label"], rating["avg"], rating["count"]), "get_product_offers")
        if not first["invoice"]:
            warn("no_invoice", "%s offers no invoice payment." % first["label"], "get_product_offers")
        better = next((o for o in offers if o["invoice"] and (o["rating"]["avg"] or 0) >= 3.5
                       and o["rating"]["count"] >= 50), None)
        if better and better is not first:
            fact("Cheapest offer with invoice and rating of 3.5+ (50+ ratings): %s at %s, rated %s from %s, delivery by %s." % (
                better["label"], money(better["total_price"]), better["rating"]["avg"], better["rating"]["count"],
                better["delivery"]["latest"] or "not stated"), "get_product_offers")
    if history["points"]:
        fact("30-day history: min %s (%s), max %s, average %s, current %s." % (
            money(history["min"]), history["low_date"], money(history["max"]), money(history["avg"]),
            money(history["current"])), "get_product_price_history")
        if history["jump"]:
            jump = history["jump"]
            fact("Largest price step: %s to %s on %s." % (money(jump["from"]), money(jump["to"]), jump["date"]),
                 "get_product_price_history")
    if reviews.get("totalReviewCount"):
        fact("User reviews: average %s from %s reviews." % (reviews.get("averageRating"), reviews["totalReviewCount"]),
             "get_product_details")
    else:
        fact("No user reviews for this product.", "get_product_details")
    if tests:
        fact("Test reports: " + "; ".join("%s %s (%s)" % (t["provider"], t["rating"], t["variant"]) for t in tests[:3]) + ".",
             "get_product_details")
    else:
        fact("No test reports for this product.", "get_product_details")
    if autogenerated:
        warn("autogenerated_text", "The expert text for this product is autogenerated.", "get_product_details")

    evidence = {
        "wish": pick.get("wish"), "mode": "live",
        "product": {"name": name, "productRef": ref, "url": details.get("url") or search.get("url"),
                    "badge": {"discount": badge.get("discountRate"), "tags": badge.get("tags") or []}},
        "price_as_of": freshness or None,
        "offers": [dict(o, buy_url=o["buy_url"] if n < 3 else None) for n, o in enumerate(offers)],
        "history": history, "specs": specs, "tests": tests[:3], "expert_text_autogenerated": autogenerated,
        "user_reviews": {"avg": reviews.get("averageRating"), "count": reviews.get("totalReviewCount"),
                         "distribution": [{"rating": d.get("rating"), "count": d.get("count"),
                                           "percent": d.get("roundedPercentage")}
                                          for d in reviews.get("ratingDistribution") or []]},
        "image_url": (details.get("imageUrls") or [search.get("imageUrl")])[0],
        "warning_signs": warnings, "facts": facts,
    }
    target = os.path.join(out_dir, "evidence-%s.json" % side)
    with open(target + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(evidence, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(target + ".tmp", target)
    return target


if __name__ == "__main__":
    print("built " + build(sys.argv[1]))
