# Architecture modulaire

Le backend est un monolithe modulaire : une seule application FastAPI et une seule base
PostgreSQL, mais le code est organise par responsabilite metier.

```text
app/
  modules/
    routing/       Calcul, OSRM, prix, alternatives et scoring.
    map_data/      Routes, lieux, alias et catalogue geographique.
    local_enrichment/  Signalements, validation et publication terrain.
    users/         Comptes, authentification et autorisations.
    journeys/      Collecte de traces GPS Map Core, pas de courses DiddiGo.
  shared/          Composants techniques communs, volontairement limites.
```

Chaque module contient ses couches `domain`, `application`, `infrastructure` et
`presentation` quand elles sont necessaires. Un module ne doit pas acceder directement
aux details internes d'un autre module : il passe par un port ou un DTO explicite.

La persistance suit la meme regle:

- `map_data` possede les modeles ORM et mappers de roads, places et historiques;
- `local_enrichment` possede les modeles ORM de route_reports et de leur historique;
- `users` possede le modele ORM et le repository des comptes;
- `journeys` possede les modeles ORM des traces GPS Map Core et positions GPS;
- `shared` possede uniquement la classe Base et la session SQLAlchemy;
- Alembic importe les modeles des modules pour construire une metadata unique.

Les anciens chemins horizontaux `app/domain`, `app/application`, `app/infrastructure` et
`app/presentation` ont ete supprimes. Le nouveau code metier doit etre ajoute dans
`app/modules/<metier>/`. La configuration, la session base de donnees, le logging et les
health checks communs vivent dans `app/shared/`. `app/bootstrap/` assemble les modules
sans contenir de regle metier.

Cette organisation garde la simplicite d'un monolithe aujourd'hui et prepare une future
separation en services sans imposer maintenant les couts des microservices.

## Authentification et autorisations

Le module `users` est vertical et autonome. Le domaine definit l'utilisateur et ses
roles, l'application orchestre creation et authentification, l'infrastructure fournit
SQLAlchemy, Argon2 et JWT, puis la presentation expose les endpoints HTTP.

Les lectures, les taxonomies et le calcul d'itineraire restent publics. Creer ou
modifier une route, un lieu ou un signalement exige un jeton Bearer valide. Les actions
`validate` et `reject`, ainsi que la gestion des comptes, exigent le role `admin`.

L'auteur d'une proposition, d'une modification ou d'une revue vient toujours du compte
authentifie. Un client ne peut donc pas falsifier `reported_by`, `changed_by` ou
`reviewed_by` dans son JSON.

Les routes admin `/map-trace-insights/*` acceptent aussi un jeton utilisateur DiddiFreeID
(`require_admin_or_identity_admin`, `users/infrastructure/security/identity_token_service.py`):
RS256 via `IDENTITY_JWKS_URL`, emetteur `IDENTITY_ISSUER`, `role=admin`, `status=active`,
pas de jeton service, pas de `aud`. Cet admin n'a pas de ligne locale: `reviewed_by` reste
vide et le relecteur est ecrit dans `review_note`. Les autres routes admin restent
reservees au jeton local.

Les mots de passe ne sont jamais stockes en clair: `pwdlib` utilise Argon2. Les jetons
sont signes avec `AUTH_SECRET_KEY` et expirent apres `AUTH_TOKEN_EXPIRE_MINUTES`.
La cle de developpement doit etre remplacee par un secret aleatoire avant tout
deploiement.

## Zones

Le module `zones` (domaine, application, infrastructure, presentation, comme les autres) est
la source de verite des zones du produit: zones de service, zones interdites, regions.
Une zone a un `slug` unique, un `type` (`service_area`, `no_go`, `region`), des `services`
(`diddigo`, `diddisend`, `diddifood` ou `all`), une geometrie MultiPolygon (PostGIS, index
GiST), `active` et `version` (qui monte quand la geometrie, le type ou les services changent
vraiment). `zone_cells` garde les cellules H3 de resolution 9 qui couvrent chaque zone
(reconstruites a chaque changement de geometrie; une zone plus petite qu'une cellule garde la
cellule de son premier sommet); elles serviront aux cumuls de la carte de chaleur. Les
ecritures passent par `require_admin_or_identity_admin`; les lectures et la recherche de zone
par point (`/zones/lookup`, jusqu'a 100 points) acceptent un jeton service avec le scope
`diddimap:zones:read` ou un admin. Un polygone non valide (auto-intersection) est refuse avec
la raison donnee par PostGIS. La boite `COVERAGE_*` reste en place: la remplacer par des
zones `service_area` change le comportement de `409 out_of_coverage` et aura son propre
ticket. Import: `python -m scripts.import_zones fichier.geojson [--dry-run]`.
## Fournisseurs de routage

Le moteur d'itineraire (`RoutingEngine`) et l'estimateur de trafic (`TrafficEstimator`) sont
des ports. `routing/infrastructure/provider_factory.py` choisit l'adaptateur depuis les
reglages `ROUTING_PROVIDER` (defaut `osrm`) et `TRAFFIC_PROVIDER` (defaut `none`: pas de
temps avec trafic). Un nom inconnu arrete le demarrage (`validate_provider_settings`, appele
dans `create_app`). `ALLOW_PROVIDER_OVERRIDE` (defaut `false`) est reserve a un futur champ de
requete; il n'est pas encore utilise. Les cas d'usage recoivent l'adaptateur, ils ne le
choisissent pas. Les deux ports sont `async` (norme 9.17); l'adaptateur OSRM utilise
`httpx.AsyncClient`.

## Itineraire Google (fournisseur de routage)

`ROUTING_PROVIDER=google` (ou `routing_provider` dans la requete si `ALLOW_PROVIDER_OVERRIDE`
est vrai) donne un itineraire 100 % Google: geometrie GeoJSON, distance et duree sans trafic
(Routes API `computeRoutes`, `TRAFFIC_UNAWARE`, `polylineEncoding=GEO_JSON_LINESTRING`),
jamais un melange avec OSRM; le consommateur doit l'afficher sur des tuiles Google. La reponse
porte `provider` (`osrm` ou `google`). Les profils `car` et `truck` utilisent `DRIVE`;
`motorcycle` est refuse (400), jamais remplace par une route voiture (support Google non
verifie). Une panne de Google donne les erreurs de routage habituelles (503, 504, 502): pas de
bascule silencieuse vers OSRM. Pour `/routes/proposals`, le rapprochement avec les routes OSM
(rapports terrain, penalites) n'est pas fait pour une geometrie Google: `enrichment_status`
vaut `skipped`, `enrichment` est `null` et l'eligibilite du vehicule est `null` (inconnue).
Le port `RoutingEngine.calculate_routes` recoit maintenant le profil.

## Temps avec trafic

`POST /route` accepte `traffic: true` (defaut `false`). Apres le calcul de l'itineraire
(OSRM, inchange), `EstimateTraffic` interroge le port `TrafficEstimator`; l'adaptateur
`google` (`infrastructure/google/`, Routes API `computeRoutes`, `TRAFFIC_AWARE`, champ
`routes.duration` seulement) donne `traffic_duration_s`. La reponse garde `route.duration_s`
(temps normal) et ajoute `traffic_duration_s` (ou `null`) et `traffic_status`
(`not_requested`, `ok`, `unavailable`). Une panne de Google, un quota, un delai depasse
(`GOOGLE_TIMEOUT_SECONDS`) ou un profil sans mode Google (`motorcycle`, non verifie) donnent
`unavailable`; le devis n'echoue jamais. `traffic_provider` dans la requete n'est pris en
compte que si `ALLOW_PROVIDER_OVERRIDE=true`; un nom inconnu donne 422 `unknown_provider`.
La cle `GOOGLE_MAPS_API_KEY` voyage dans un en-tete, jamais dans l'URL ni les logs. Le prix
n'utilise pas le temps avec trafic.

## Cache du temps avec trafic

Chaque appel a Google coute de l'argent et `POST /route` est public. `CachedTrafficEstimator`
(`routing/infrastructure/traffic_cache.py`) garde l'estimation en memoire du processus, par
fournisseur + profil + cellule H3 du depart + cellule H3 de l'arrivee (resolution
`TRAFFIC_CACHE_CELL_RESOLUTION`, defaut 9, cellules d'environ 175 m: deux trajets dont les
extremites sont dans les memes cellules partagent une reponse, ecart possible de l'ordre de
350 m par extremite). Duree `TRAFFIC_CACHE_TTL_SECONDS` (defaut 300, 0 = coupe); un echec
(`unavailable`) est garde `TRAFFIC_CACHE_NEGATIVE_TTL_SECONDS` (defaut 30) pour ne pas marteler
Google en cas de quota ou de cle refusee. Des demandes identiques simultanees partagent un seul
appel. Borne a `TRAFFIC_CACHE_MAX_ENTRIES` (defaut 5000, la plus ancienne sort). Pas de Redis:
l'API tourne en un seul processus. Une ligne de log par recherche: `traffic.cache
outcome=hit|miss|coalesced`. Les conditions de Google sur le stockage des resultats ne sont pas
verifiees.

## Correlation des requetes

`app/core/observability/` (copie du squelette de service, norme section 10) lit ou cree
`X-Request-ID` (regex `[A-Za-z0-9._-]{1,128}`, alias `X-Correlation-ID` seulement si
l'id est absent), le garde dans un ContextVar, le renvoie sur toute reponse (500 compris),
ecrit une ligne d'acces JSON par requete (`http.request.completed` / `.failed`) et lit
`traceparent`. Les appels httpx sortants (OSRM) envoient `X-Request-ID` (hook global,
D9: tous les hotes). `CorrelatedJWKClient` fait de meme pour la recuperation JWKS.
Les couches domaine et application ne connaissent plus `request_id`. Traces OTLP actives
seulement si `OTEL_EXPORTER_OTLP_ENDPOINT` est defini. Uvicorn tourne avec
`--no-access-log`. `X-Response-Time-Ms` est garde (`app/core/response_time.py`).

## Recherche sans accents

Les recherches de lieux (nom, nom vernaculaire, alias) et de routes (nom) ignorent la
casse et les accents: `lycee` = `lycée` = `LYCÉE`. La comparaison utilise
`immutable_unaccent(lower(colonne)) LIKE immutable_unaccent(lower('%q%'))`
(`map_data/infrastructure/persistence/text_search.py`). La migration `20261209_0013`
cree l'extension `unaccent`, la fonction `immutable_unaccent` et trois index GIN trigram
sur cette expression. Un index `ILIKE` classique ne serait pas utilise.

## Publication des enrichissements

Toute nouvelle route, tout nouveau lieu et tout nouveau signalement public est cree avec
le statut `proposed`. Une action administrative le fait ensuite passer a `validated` ou
`rejected`. Le module `routing` ne lit que les routes et signalements `validated` pour
construire le score d'un itineraire.

Le cas d'usage `RouteReportWorkflow` orchestre cette transition sans mettre la regle
metier dans le controleur FastAPI. Les repositories enregistrent les changements dans
les tables d'historique, avec l'auteur de la revue et une note optionnelle.

Les modifications passent par les cas d'usage `UpdateRoad`, `UpdatePlace` et
`RouteReportWorkflow.update`. Un objet deja valide qui est modifie repasse
automatiquement a `proposed`: son ancienne validation ne couvre pas la nouvelle valeur.
Pour les lieux, `verified` est donc remis a `false` jusqu'a la prochaine validation.

## Profils vehicule

La primitive partagee `VehicleContext` contient le profil, la largeur et le poids du
vehicule demande. Les profils canoniques sont `car`, `motorcycle` et `truck`.
`map_data` stocke les profils autorises, la largeur utile et le tonnage maximal de chaque
route. `routing` compare ces contraintes au contexte avant de classer les alternatives.

OSRM continue a produire des alternatives avec son profil `driving`. Le backend applique
ensuite les contraintes locales. Une alternative incompatible reste visible avec
`eligible=false` et un fort malus pour rendre la decision explicable pendant la Phase 2.

Le rapprochement entre une geometrie OSRM et les donnees locales utilise `ST_DWithin`
avec une tolerance configurable en metres. Cette tolerance evite de perdre une
information quand deux traces de la meme route ne sont pas superposees au centimetre.
Les colonnes geographiques possedent deja des index PostGIS GIST crees par GeoAlchemy.

Le fichier `phase2_roads.json` fournit un petit jeu de donnees de demonstration. Il est
charge par un script idempotent: une cle et une version de seed empechent les doublons.
Ces donnees servent a valider les regles, pas a constituer la future base de production.

## Collecte GPS Map Core Phase 3

Le module `journeys` ouvre la Phase 3 sans transformer le backend en plateforme VTC.
Son objectif est de collecter des traces GPS exploitables par le Map Core.
Le vocabulaire public utilise `map-traces` pour eviter la confusion avec les
futures courses DiddiGo.

Un utilisateur connecte peut demarrer une trace terrain, envoyer des positions GPS par batch,
terminer la trace et la relire. Les positions sont stockees en PostGIS `POINT`
afin de preparer les futures analyses spatiales: ecarts route prevue/reelle, troncons
lents, routes contournees et suggestions d'enrichissement.

Cette premiere version ne modifie pas encore automatiquement le scoring. Elle produit
des donnees propres; l'analyse et les suggestions automatiques viendront ensuite.
