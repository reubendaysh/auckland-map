"""Adds places from an Overpass Turbo GeoJSON export to places.json.

    python3 tools/import.py export.geojson Beaches

Skips anything already listed (same OpenStreetMap entry, or same name within 1 km)
and gives each new place the next unused id.
"""
import json, math, sys, unicodedata


def plain(name):
    text = unicodedata.normalize("NFD", name).replace("’", "'")
    return "".join(c for c in text if not unicodedata.combining(c)).lower().strip()


def metres(a, b):
    east = (a["lng"] - b["lng"]) * 111000 * math.cos(math.radians(a["lat"]))
    return math.hypot((a["lat"] - b["lat"]) * 111000, east)


def same(a, b):
    return bool(a.get("osm") and a.get("osm") == b.get("osm")) or (
        plain(a["name"]) == plain(b["name"]) and metres(a, b) < 1000)


def write(data):
    line = lambda o: "    " + json.dumps(o, ensure_ascii=False)
    with open("places.json", "w", encoding="utf-8") as f:
        f.write('{\n  "rules": %s,\n' % json.dumps(data["rules"], ensure_ascii=False))
        f.write('  "categories": [\n%s\n  ],\n' % ",\n".join(map(line, data["categories"])))
        f.write('  "places": [\n%s\n  ]\n}\n' % ",\n".join(map(line, data["places"])))


def main(export, category):
    data = json.load(open("places.json", encoding="utf-8"))
    assert category in [c["name"] for c in data["categories"]], "Add the category to places.json first"

    found = []
    for feature in json.load(open(export, encoding="utf-8"))["features"]:
        tags = feature["properties"]
        if "name" not in tags or feature["geometry"]["type"] != "Point":
            continue
        lng, lat = feature["geometry"]["coordinates"]
        place = {"name": tags["name"], "category": category, "lat": round(lat, 5),
                 "lng": round(lng, 5), "osm": tags["@id"]}
        if tags.get("wikipedia", "").startswith("en:"):
            place["wikipedia"] = tags["wikipedia"][3:]
        if "wikidata" in tags:
            place["wikidata"] = tags["wikidata"]
        found.append(place)

    # Where the export lists a place twice, keep the entry with more information
    found.sort(key=len, reverse=True)
    next_id = max(p["id"] for p in data["places"]) + 1
    new = []
    for place in found:
        old = next((p for p in data["places"] if same(p, place)), None)
        if old:   # already listed: take OpenStreetMap's position, keep the rest
            old.update({k: v for k, v in place.items() if k in ("lat", "lng", "osm")
                        or (k not in old)})
            print("Already listed:", place["name"])
        elif any(same(p, place) for p in new):
            print("Listed twice in export:", place["name"])
        else:
            new.append(place)

    for place in sorted(new, key=lambda p: plain(p["name"])):
        data["places"].append({"id": next_id, **place})
        next_id += 1
    write(data)
    print("Added", len(new))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
