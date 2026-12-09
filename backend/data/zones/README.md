# Abidjan zones (ticket 384)

`abidjan_zones.geojson` holds 14 zones that cover the District of Abidjan with no gap and no overlap:
10 city communes (Abobo, Adjamé, Attécoubé, Cocody, Koumassi, Marcory, Plateau, Port-Bouët, Treichville, Yopougon)
and 4 sub-prefectures (Anyama, Bingerville, Brofodoumé, Songon).
For this product all 14 are the same level: `type: region`, `services: ["all"]`, slug `abidjan-<name>`.
The `note` and `source` properties say where each one comes from.

## Import
```
cd backend
python -m scripts.import_zones data/zones/abidjan_zones.geojson --dry-run
python -m scripts.import_zones data/zones/abidjan_zones.geojson --created-by <who>
```
The import creates a zone, or updates it when the slug exists (idempotent: nothing changes if the shape is the same).

## How the file was built
1. Communes: OpenStreetMap relations (admin_level 8): Abobo 3377895, Adjamé 3377835, Attécoubé 3377820, Cocody 3363950,
   Koumassi 3377741, Marcory 3308780, Plateau 3308306, Port-Bouët 3377873, Treichville 3308305, Yopougon 3377881.
2. District envelope and the 4 sub-prefectures: HDX COD-AB Côte d'Ivoire, level 3 (the "Abidjan" block and the 4 sub-prefecture polygons).
3. `build_abidjan_zones.sql` (PostGIS): clips each OSM commune to the HDX "Abidjan" block, then gives each leftover sliver of the
   block (7 slivers, 34.6 km² in total) to the commune that shares the longest edge with it.

To rebuild: load the two inputs into a PostGIS database (`osm` and `hdx` tables, see the header of the SQL), run the SQL,
write the 10 results and the 4 HDX polygons into a FeatureCollection. The OSM geometries come from the OSM API 0.6
(`/api/0.6/relation/<id>/full`) or polygons.openstreetmap.fr; the HDX ones from the COD-AB GeoJSON zip.

## Checks done (PostGIS, 2026-12-09)
- The 10 communes cover the HDX block exactly (difference 0.000 km²); no two communes overlap.
- 14 zones add up to 2,130 km²; the official district area is 2,119 km² (0.5% off).
- Areas after the split against published figures: Abobo 69.3 (Wikipedia 69.25), Adjamé 11.7 (11.66), Attécoubé 46.1 (46.17).
  Not verified against an official table: Cocody 119.5, Koumassi 19.4, Marcory 17.9, Plateau 6.2, Port-Bouët 74.7,
  Treichville 14.7, Yopougon 165.6 (it holds a 28.6 km² sliver that is probably lagoon water).
- The outer 4 come straight from HDX; the OSM sketches of them overlap HDX only 25 to 62%, so HDX was kept.
- Boundaries are approximate. Replace them when an official source (BNETD, INS, the district) is available.

## Licences (to confirm with someone who knows licences)
- OpenStreetMap contributors, ODbL: attribution required, and share-alike may apply to a derived database.
- OCHA / HDX COD-AB, CC BY-IGO: attribution required.
