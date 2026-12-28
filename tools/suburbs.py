"""Turns a LINZ "NZ Suburbs and Localities" GeoJSON export into the smaller suburbs.json.

Usage: python3 tools/suburbs.py export.geojson

Keeps suburbs, rural localities and islands (not bays or lakes), and drops points
that make no visible difference, so the page loads quickly.
Source: Land Information New Zealand, CC BY 4.0.
"""
import json, math, sys

TOLERANCE = 0.0002   # in degrees, about 20 m


def simplify(line):
    """Douglas-Peucker: keep only the points that change the shape."""
    keep = {0, len(line) - 1}
    todo = [(0, len(line) - 1)]
    while todo:
        first, last = todo.pop()
        (ax, ay), (bx, by) = line[first], line[last]
        length = math.hypot(bx - ax, by - ay)
        furthest, best = None, TOLERANCE
        for i in range(first + 1, last):
            x, y = line[i]
            away = (abs((bx - ax) * (ay - y) - (ax - x) * (by - ay)) / length if length
                    else math.hypot(x - ax, y - ay))
            if away > best:
                furthest, best = i, away
        if furthest:
            keep.add(furthest)
            todo += [(first, furthest), (furthest, last)]
    return [[round(line[i][0], 5), round(line[i][1], 5)] for i in sorted(keep)]


def main(export):
    features = []
    for feature in json.load(open(export, encoding="utf-8"))["features"]:
        about, shape = feature["properties"], feature["geometry"]
        if about["type"] not in ("Suburb", "Locality", "Island"):
            continue
        pieces = shape["coordinates"] if shape["type"] == "MultiPolygon" else [shape["coordinates"]]
        pieces = [[ring for ring in map(simplify, piece) if len(ring) >= 4] for piece in pieces]
        pieces = [piece for piece in pieces if piece]
        if pieces:
            features.append({"type": "Feature", "properties": {"name": about["name"]},
                             "geometry": {"type": "MultiPolygon", "coordinates": pieces}})
    with open("suburbs.json", "w", encoding="utf-8") as out:
        json.dump({"type": "FeatureCollection", "features": features}, out,
                  ensure_ascii=False, separators=(",", ":"))
    print(len(features), "areas")


if __name__ == "__main__":
    main(sys.argv[1])
