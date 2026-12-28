"""Adds places from an Overpass Turbo GeoJSON export to places.json.

    python3 tools/import.py export.geojson            (sorts by OpenStreetMap tags)
    python3 tools/import.py export.geojson Beaches    (puts everything in one category)

Skips anything already listed (same OpenStreetMap entry, or same name within 1 km)
and gives each new place the next unused id.
"""
import json, math, sys, unicodedata
from collections import Counter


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
    if "Food & drink" in (a.get("category"), b.get("category")):
        near = 60   # two branches of a café down the road are two places
    return bool(a.get("osm") and a.get("osm") == b.get("osm")) or (
        bool(names(a) & names(b)) and metres(a, b) < near)


FOOD = {"cafe", "restaurant", "fast_food", "bar", "pub", "ice_cream", "food_court", "biergarten"}
FOOD_SHOPS = {"bakery", "pastry", "confectionery", "chocolate", "deli", "winery", "wine"}
MAKERS = {"brewery", "winery", "distillery"}
KINDS = {"cafe": "Café", "fast_food": "Takeaway"}
FUN = {"miniature_golf", "bowling_alley", "escape_game", "ice_rink", "trampoline_park", "amusement_arcade"}
SPORTS = {"karting", "climbing", "laser_tag", "paintball"}
CHAIN_SIZE = 5   # this many food places sharing a name counts as a chain


def is_food(tags):
    return (tags.get("amenity") in FOOD or tags.get("shop") in FOOD_SHOPS
            or tags.get("craft") in MAKERS or tags.get("microbrewery") == "yes")


def category_of(tags):
    """Which category an OpenStreetMap entry belongs in, or None."""
    historic, tourism, amenity = tags.get("historic"), tags.get("tourism"), tags.get("amenity")
    if tags.get("natural") == "beach": return "Beaches"
    if tags.get("waterway") == "waterfall": return "Waterfalls"
    if tags.get("route") in ("hiking", "foot"): return "Walks & parks"
    if "Regional Park" in tags.get("name", "") and ("leisure" in tags or "boundary" in tags): return "Walks & parks"
    if tags.get("leisure") == "garden" or tags.get("natural") == "volcano": return "Gardens & volcanoes"
    if tourism == "camp_site": return "Campsites"
    if tags.get("leisure") in ("park", "nature_reserve"): return "Walks & parks"
    if historic in ("memorial", "monument"): return "Memorials"
    if tourism == "artwork": return "Public art"
    if amenity == "library": return "Libraries"
    if tourism in ("zoo", "aquarium"): return "Paid experiences"
    if tourism in ("museum", "gallery"): return "Museums & galleries"
    if tourism == "viewpoint": return "Lookouts"
    if historic: return "Historic sites"
    if is_food(tags): return "Food & drink"
    if tags.get("shop") or amenity == "marketplace": return "Shopping"
    if tourism == "attraction": return "Attractions"
    return None


def kind_of(tags):
    """The more exact type shown on the card, such as Café or Statue."""
    if tags.get("natural") == "volcano":
        return "Volcano"
    for value in (tags.get("leisure") if tags.get("leisure") in FUN else None,
                  tags.get("sport") if tags.get("sport") in SPORTS else None):
        if value:
            return value.replace("_", " ").capitalize()
    if tags.get("leisure") in ("park", "nature_reserve"):
        return "Park" if tags["leisure"] == "park" else "Nature reserve"
    if is_food(tags):
        # name it after the tag that makes it food: a café with another shop tag is still a café
        key = next((k for k, group in (("craft", MAKERS), ("shop", FOOD_SHOPS), ("amenity", FOOD))
                    if tags.get(k) in group), None)
        kind = KINDS.get(tags[key], tags[key].replace("_", " ").capitalize()) if key else None
        cuisine = tags.get("cuisine", "").split(";")[0].strip()
        if cuisine and cuisine not in ("coffee_shop", "regional", tags.get(key or "")):
            kind = " · ".join(filter(None, [kind, cuisine.replace("_", " ").capitalize()]))
        return kind
    for key in ("shop", "artwork_type", "memorial", "historic", "craft", "amenity", "tourism"):
        value = tags.get(key, "").split(";")[0]
        if value and value not in ("yes", "library", "memorial", "monument", "artwork", "attraction", "viewpoint"):
            return KINDS.get(value, value.replace("_", " ").capitalize())
    return None


def junk(tags, category):
    """Entries that match a category but aren't worth collecting."""
    name = plain(tags.get("name", ""))
    words = {"Gardens & volcanoes": ("community", "vegetable", "compost", "trial garden", "plant ideas"),
             "Libraries": ("toy library",), "Walks & parks": ("kayak",)}.get(category, ())
    short = 2 if category == "Food & drink" else 3   # there are real cafés called M2 and O3
    # places that charge are left out; the few worth it are added to Paid experiences by hand
    paid = (tags.get("leisure") in FUN or tags.get("sport") in SPORTS
            or tags.get("amenity") in ("cinema", "theatre") or tags.get("tourism") == "zoo")
    return (paid or len(name) < short or tags.get("shop") == "vacant" or name in ("lookout", "art gallery")
            or tags.get("attraction") == "amusement_ride" or tags.get("access") in ("private", "no")
            or tags.get("tourism") == "theme_park" or tags.get("leisure") == "water_park"
            or tags.get("natural") == "cliff" or tags.get("landuse") == "construction"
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


class Index:
    """Places by name and OpenStreetMap entry: the only ones same() could match."""
    def __init__(self, places=()):
        self.found = {}
        for place in places:
            self.add(place)

    def keys(self, place):
        return [*names(place), place.get("osm")]

    def add(self, place):
        for key in self.keys(place):
            if key:
                self.found.setdefault(key, []).append(place)

    def like(self, place):
        return [p for key in self.keys(place) if key for p in self.found.get(key, [])]


def main(export, category=None):
    data = json.load(open("places.json", encoding="utf-8"))
    names = [c["name"] for c in data["categories"]]
    assert category is None or category in names, "Add the category to places.json first"

    features = json.load(open(export, encoding="utf-8"))["features"]
    branches = Counter(plain(f["properties"].get("name", "")) for f in features
                       if is_food(f["properties"]))
    skipped = Counter()

    found = []
    for feature in features:
        tags = feature["properties"]
        point = middle(feature["geometry"])
        if "name" not in tags or point is None:
            continue
        lng, lat = point
        chosen = category or category_of(tags)
        if chosen not in names:
            print("No category for:", tags["name"])
            continue
        if chosen == "Food & drink":
            if tags.get("amenity") in ("bar", "pub", "biergarten") and tags.get("craft") not in MAKERS:
                skipped["bars and pubs"] += 1
                continue
            if "brand" in tags or branches[plain(tags["name"])] >= CHAIN_SIZE and plain(tags["name"]) != "lunch bar":
                skipped["chain outlets"] += 1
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

    for what, count in skipped.items():
        print("Skipped", count, what)

    # Where the export lists a place twice, keep the entry with more information
    found.sort(key=len, reverse=True)
    next_id = max(p["id"] for p in data["places"]) + 1
    new = []
    listed, added = Index(data["places"]), Index()
    for place in found:
        old = next((p for p in listed.like(place) if same(p, place)), None)
        if old:   # already listed: keep what's there and fill in what's missing
            # only an entry of the same type may move the pin (a park can share a beach's name)
            fresh = ("lat", "lng", "osm") if old["category"] == place["category"] else ()
            old.update({k: v for k, v in place.items() if k in fresh or k not in old})
            # a historic building that is now known to be a museum or lookout moves there
            if old["category"] == "Historic sites" and place["category"] in ("Museums & galleries", "Lookouts"):
                old["category"] = place["category"]
                print("Moved:", old["name"], "->", old["category"])
            print("Already listed:", place["name"])
        elif any(same(p, place) for p in added.like(place)):
            print("Listed twice in export:", place["name"])
        else:
            new.append(place)
            added.add(place)

    for place in sorted(new, key=lambda p: plain(p["name"])):
        data["places"].append({"id": next_id, **place})
        next_id += 1
    write(data)
    print("Added", len(new))


if __name__ == "__main__":
    main(*sys.argv[1:3])
