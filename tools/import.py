"""Adds places from an Overpass Turbo GeoJSON export to places.json.

    python3 tools/import.py export.geojson            (sorts by OpenStreetMap tags)
    python3 tools/import.py export.geojson Beaches    (puts everything in one category)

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


def names(place):
    return {plain(part) for part in place["name"].split(" / ")}


def same(a, b):
    # a regional park is one place, however far apart its pieces are
    near = 50000 if "Regional Park" in a["name"] else 1000
    return bool(a.get("osm") and a.get("osm") == b.get("osm")) or (
        bool(names(a) & names(b)) and metres(a, b) < near)


FOOD = {"cafe", "restaurant", "fast_food", "bar", "pub", "ice_cream", "food_court", "biergarten"}
KINDS = {"cafe": "Café", "fast_food": "Takeaway"}


def category_of(tags):
    """Which category an OpenStreetMap entry belongs in, or None."""
    historic, tourism, amenity = tags.get("historic"), tags.get("tourism"), tags.get("amenity")
    if tags.get("natural") == "beach": return "Beaches"
    if tags.get("waterway") == "waterfall": return "Waterfalls"
    if tags.get("route") in ("hiking", "foot"): return "Walks & parks"
    if "Regional Park" in tags.get("name", "") and ("leisure" in tags or "boundary" in tags): return "Walks & parks"
    if tags.get("leisure") == "garden": return "Gardens"
    if tourism == "camp_site": return "Campsites"
    if tags.get("leisure") in ("park", "nature_reserve"): return "Walks & parks"
    if historic in ("memorial", "monument"): return "Memorials"
    if tourism == "artwork": return "Public art"
    if amenity == "library": return "Libraries"
    if tourism in ("zoo", "aquarium", "theme_park"): return "Attractions"
    if tourism in ("museum", "gallery"): return "Museums & galleries"
    if tourism == "viewpoint": return "Lookouts"
    if historic: return "Historic sites"
    if tags.get("shop") or amenity == "marketplace": return "Shopping"
    if amenity in FOOD or tags.get("craft") in ("brewery", "winery"): return "Food & drink"
    if tourism == "attraction": return "Attractions"
    return None


def kind_of(tags):
    """The more exact type shown on the card, such as Café or Statue."""
    if tags.get("leisure") in ("park", "nature_reserve"):
        return "Park" if tags["leisure"] == "park" else "Nature reserve"
    for key in ("shop", "artwork_type", "memorial", "historic", "craft", "amenity", "tourism"):
        value = tags.get(key, "").split(";")[0]
        if value and value not in ("yes", "library", "memorial", "monument", "artwork", "attraction", "viewpoint"):
            return KINDS.get(value, value.replace("_", " ").capitalize())
    return None


def junk(tags, category):
    """Entries that match a category but aren't worth collecting."""
    name = plain(tags.get("name", ""))
    words = {"Gardens": ("community", "vegetable", "compost", "trial garden", "plant ideas"),
             "Libraries": ("toy library",), "Walks & parks": ("kayak",)}.get(category, ())
    return (len(name) < 3 or name in ("lookout", "art gallery")
            or tags.get("attraction") == "amusement_ride" or tags.get("access") == "private"
            or any(w in name for w in words))


def inside(x, y, ring):
    hit = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:]):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            hit = not hit
    return hit


def middle(geometry):
    """A point for the pin: the given one, or one inside a shape's largest piece."""
    kind, shape = geometry["type"], geometry["coordinates"]
    if kind == "Point":
        return shape
    if kind not in ("Polygon", "MultiPolygon"):
        return None

    def measure(ring):   # twice the area, and the centre of gravity
        x0, y0 = ring[0]
        area = cx = cy = 0
        for (ax, ay), (bx, by) in zip(ring, ring[1:]):
            cross = (ax - x0) * (by - y0) - (bx - x0) * (ay - y0)
            area += cross
            cx += (ax + bx - 2 * x0) * cross
            cy += (ay + by - 2 * y0) * cross
        return (abs(area), x0 + cx / (3 * area), y0 + cy / (3 * area)) if area else (0, x0, y0)

    rings = [shape[0]] if kind == "Polygon" else [piece[0] for piece in shape]
    ring = max(rings, key=lambda r: measure(r)[0])
    _, x, y = measure(ring)
    if inside(x, y, ring):
        return [x, y]
    # curved shapes: take the middle of the widest stretch across at that height
    cuts = sorted((bx - ax) * (y - ay) / (by - ay) + ax
                  for (ax, ay), (bx, by) in zip(ring, ring[1:]) if (ay > y) != (by > y))
    if len(cuts) < 2:
        return ring[0]
    left, right = max(zip(cuts[::2], cuts[1::2]), key=lambda pair: pair[1] - pair[0])
    return [(left + right) / 2, y]


def write(data):
    line = lambda o: "    " + json.dumps(o, ensure_ascii=False)
    with open("places.json", "w", encoding="utf-8") as f:
        f.write('{\n  "rules": %s,\n' % json.dumps(data["rules"], ensure_ascii=False))
        f.write('  "categories": [\n%s\n  ],\n' % ",\n".join(map(line, data["categories"])))
        f.write('  "places": [\n%s\n  ]\n}\n' % ",\n".join(map(line, data["places"])))


def main(export, category=None):
    data = json.load(open("places.json", encoding="utf-8"))
    names = [c["name"] for c in data["categories"]]
    assert category is None or category in names, "Add the category to places.json first"

    found = []
    for feature in json.load(open(export, encoding="utf-8"))["features"]:
        tags = feature["properties"]
        point = middle(feature["geometry"])
        if "name" not in tags or point is None:
            continue
        lng, lat = point
        chosen = category or category_of(tags)
        if chosen not in names:
            print("No category for:", tags["name"])
            continue
        if junk(tags, chosen):
            print("Left out:", tags["name"])
            continue
        place = {"name": tags["name"], "category": chosen, "lat": round(lat, 5),
                 "lng": round(lng, 5), "osm": tags["@id"]}
        if tags.get("wikipedia", "").startswith("en:"):
            place["wikipedia"] = tags["wikipedia"][3:]
        if kind_of(tags):
            place["kind"] = kind_of(tags)
        if "wikidata" in tags:
            place["wikidata"] = tags["wikidata"]
        found.append(place)

    # Where the export lists a place twice, keep the entry with more information
    found.sort(key=len, reverse=True)
    next_id = max(p["id"] for p in data["places"]) + 1
    new = []
    for place in found:
        old = next((p for p in data["places"] if same(p, place)), None)
        if old:   # already listed: keep what's there and fill in what's missing
            # only an entry of the same type may move the pin (a park can share a beach's name)
            fresh = ("lat", "lng", "osm") if old["category"] == place["category"] else ()
            old.update({k: v for k, v in place.items() if k in fresh or k not in old})
            # a historic building that is now known to be a museum or lookout moves there
            if old["category"] == "Historic sites" and place["category"] in ("Museums & galleries", "Lookouts"):
                old["category"] = place["category"]
                print("Moved:", old["name"], "->", old["category"])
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
    main(*sys.argv[1:3])
