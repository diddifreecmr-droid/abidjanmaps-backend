-- Builds the commune split of the District of Abidjan (ticket 384).
-- Inputs (two tables you load first, SRID 4326 geometries, see README.md):
--   osm(rid bigint, name text, g geometry) : OpenStreetMap admin_level 8 commune relations
--                                           (the 10 city communes; names without a ' L' suffix)
--   hdx(name text, g geometry)              : HDX COD-AB level 3 polygons ('Abidjan' block + sub-prefectures)
-- Output: table `final` (10 communes) and split_final.tsv. The 4 sub-prefectures are taken from hdx as they are.
-- Needs PostGIS 3. Run with psql from a folder you can write to.
DROP TABLE IF EXISTS core, blk, clipped, pieces, assign, final;
CREATE TABLE core AS SELECT rid,name,ST_MakeValid(g) g FROM osm WHERE name NOT LIKE '% L%';
CREATE TABLE blk AS SELECT ST_MakeValid(g) g FROM hdx WHERE name='Abidjan';
CREATE TABLE clipped AS SELECT c.rid,c.name, ST_CollectionExtract(ST_MakeValid(ST_Intersection(c.g,b.g)),3) g FROM core c, blk b;
CREATE TABLE pieces AS SELECT row_number() OVER () pid, d.geom g FROM (SELECT (ST_Dump(ST_Difference(b.g,(SELECT ST_Union(g) FROM clipped)))).geom FROM blk b) d;
CREATE TABLE assign AS
 SELECT p.pid, (SELECT c.name FROM clipped c
   ORDER BY ST_Length(ST_Intersection(ST_Boundary(p.g),ST_Boundary(c.g))) DESC, ST_Distance(p.g,c.g) ASC LIMIT 1) AS name
 FROM pieces p;
CREATE TABLE final AS
 SELECT c.rid, c.name,
  ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Union(c.g,
    COALESCE((SELECT ST_Union(p.g) FROM pieces p JOIN assign a ON a.pid=p.pid WHERE a.name=c.name), ST_GeomFromText('POLYGON EMPTY',4326)))),3)) g
 FROM clipped c;
\echo '--- pieces left over after clipping (slivers of the HDX block no OSM commune covers)'
SELECT count(*) AS n, round((sum(ST_Area(g::geography))/1e6)::numeric,1) AS total_km2, round((max(ST_Area(g::geography))/1e6)::numeric,1) AS biggest_km2 FROM pieces;
\echo '--- per commune: OSM area, after split, shift'
SELECT o.name, round((ST_Area(o.g::geography)/1e6)::numeric,1) AS osm_km2, round((ST_Area(f.g::geography)/1e6)::numeric,1) AS split_km2, ST_IsValid(f.g) AS valid
FROM core o JOIN final f USING (rid) ORDER BY o.name;
\echo '--- split result vs the HDX block'
SELECT round((ST_Area(b.g::geography)/1e6)::numeric,1) AS block_km2,
 round((ST_Area((SELECT ST_Union(g) FROM final)::geography)/1e6)::numeric,1) AS union_of_split_km2,
 round((ST_Area(ST_SymDifference(b.g,(SELECT ST_Union(g) FROM final))::geography)/1e6)::numeric,3) AS symdiff_km2 FROM blk b;
\echo '--- overlaps between split communes (km2, only > 0.001)'
SELECT a.name, b.name, round((ST_Area(ST_Intersection(a.g,b.g)::geography)/1e6)::numeric,4) AS overlap_km2
FROM final a JOIN final b ON a.rid<b.rid AND ST_Intersects(a.g,b.g) WHERE ST_Area(ST_Intersection(a.g,b.g)::geography)>1000 ORDER BY 3 DESC LIMIT 10;
\echo '--- whole district: 10 split communes + 4 HDX sub-prefectures'
WITH parts AS (SELECT name, g FROM final UNION ALL SELECT name, ST_MakeValid(g) FROM hdx WHERE name<>'Abidjan')
SELECT count(*) AS zones, round((sum(ST_Area(g::geography))/1e6)::numeric,1) AS sum_km2,
 round((ST_Area(ST_Union(g)::geography)/1e6)::numeric,1) AS union_km2 FROM parts;
\copy (SELECT name, ST_AsGeoJSON(g,6) FROM final ORDER BY name) TO 'split_final.tsv' WITH (FORMAT text)
