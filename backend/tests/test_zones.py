import asyncio

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.users.domain.entities.user import User
from app.modules.users.presentation.dependencies import require_admin_or_identity_admin
from app.modules.zones.application.ports.cell_indexer import CellIndexer
from app.modules.zones.application.ports.zone_repository import ZoneRepository
from app.modules.zones.application.use_cases.manage_zones import ZoneService
from app.modules.zones.domain.entities.zone import (
    InvalidZoneError,
    Zone,
    ZoneAlreadyExistsError,
    ZoneNotFoundError,
    normalize_geometry,
    normalize_services,
    normalize_slug,
)
from app.modules.zones.infrastructure import h3_cell_indexer
from app.modules.zones.infrastructure.h3_cell_indexer import H3CellIndexer
from app.modules.zones.presentation import dependencies as zone_dependencies
from app.modules.zones.presentation.dependencies import get_zone_service, require_zones_reader
from app.shared.configuration.settings import settings

SQUARE = [[-4.03, 5.33], [-4.02, 5.33], [-4.02, 5.34], [-4.03, 5.34], [-4.03, 5.33]]
POLYGON = {"type": "Polygon", "coordinates": [SQUARE]}


# ---- domain -------------------------------------------------------------------------


def test_polygon_becomes_a_multipolygon() -> None:
    clean = normalize_geometry(POLYGON)

    assert clean["type"] == "MultiPolygon"
    assert clean["coordinates"] == [[SQUARE]]


@pytest.mark.parametrize(
    ("geometry", "words"),
    [
        ({"type": "Point", "coordinates": [-4.0, 5.3]}, "Polygon or MultiPolygon"),
        ({"type": "Polygon", "coordinates": []}, "no ring"),
        ({"type": "Polygon", "coordinates": [SQUARE[:3]]}, "at least 4"),
        ({"type": "Polygon", "coordinates": [SQUARE[:-1] + [[-4.0, 5.0]]]}, "closed"),
        ({"type": "Polygon", "coordinates": [[[5.33, -4.03]] * 4]}, "outside the allowed box"),
        ({"type": "Polygon", "coordinates": [[[float("nan"), 5.3]] * 4]}, "finite"),
        ({"type": "Polygon", "coordinates": [[["a", 5.3]] * 4]}, "finite"),
        ("not a dict", "GeoJSON object"),
    ],
)
def test_bad_geometry_is_refused_with_a_reason(geometry, words) -> None:
    with pytest.raises(InvalidZoneError, match=words) as error:
        normalize_geometry(geometry)

    assert error.value.field == "geometry"


def test_swapped_latitude_and_longitude_is_caught() -> None:
    swapped = [[lat, lng] for lng, lat in SQUARE]

    with pytest.raises(InvalidZoneError, match="longitude comes first"):
        normalize_geometry({"type": "Polygon", "coordinates": [swapped]})


def test_services_all_wins_and_unknown_is_refused() -> None:
    assert normalize_services(["DiddiGo", "all"]) == ["all"]
    assert normalize_services(["diddisend", "diddigo", "diddigo"]) == ["diddigo", "diddisend"]
    with pytest.raises(InvalidZoneError):
        normalize_services([])
    with pytest.raises(InvalidZoneError, match="uber"):
        normalize_services(["uber"])


def test_slug_rules() -> None:
    assert normalize_slug(" Abidjan-Plateau ") == "abidjan-plateau"
    for bad in ("", "a", "-start", "has space", "x" * 64):
        with pytest.raises(InvalidZoneError):
            normalize_slug(bad)


# ---- H3 indexer -----------------------------------------------------------------------


def test_cells_cover_the_polygon_at_resolution_9() -> None:
    import h3

    cells = H3CellIndexer().cells_for_geometry(normalize_geometry(POLYGON))

    assert len(cells) > 5
    assert all(h3.get_resolution(cell) == 9 for cell in cells)
    assert cells == sorted(set(cells))


def test_a_tiny_zone_still_has_one_cell() -> None:
    tiny = {"type": "Polygon", "coordinates": [[[-4.03, 5.33], [-4.0299, 5.33], [-4.0299, 5.3301], [-4.03, 5.3301], [-4.03, 5.33]]]}

    assert len(H3CellIndexer().cells_for_geometry(normalize_geometry(tiny))) == 1


def test_a_zone_with_too_many_cells_is_refused(monkeypatch) -> None:
    monkeypatch.setattr(h3_cell_indexer, "MAX_CELLS_PER_ZONE", 3)

    with pytest.raises(InvalidZoneError, match="too large"):
        H3CellIndexer().cells_for_geometry(normalize_geometry(POLYGON))


# ---- service, with in-memory fakes ---------------------------------------------------


class FakeIndexer(CellIndexer):
    def __init__(self) -> None:
        self.calls = 0

    def cells_for_geometry(self, geometry: dict) -> list[str]:
        self.calls += 1
        return ["89751916243ffff", "89751916247ffff"]


class FakeRepository(ZoneRepository):
    def __init__(self) -> None:
        self.zones: dict[int, Zone] = {}
        self.cells: dict[int, list[str]] = {}
        self.updates: list[tuple] = []

    async def create(self, zone, cells, changed_by):
        stored = Zone(**{**zone.__dict__, "id": len(self.zones) + 1, "cell_count": len(cells)})
        self.zones[stored.id] = stored
        self.cells[stored.id] = cells
        return stored

    async def get(self, zone_id):
        return self.zones.get(zone_id)

    async def get_by_slug(self, slug):
        return next((zone for zone in self.zones.values() if zone.slug == slug), None)

    async def list_zones(self, *, zone_type, service, active, with_geometry):
        return [
            zone
            for zone in self.zones.values()
            if (zone_type is None or zone.type == zone_type)
            and (active is None or zone.active is active)
            and (service is None or "all" in zone.services or service in zone.services)
        ]

    async def update(self, zone_id, changes, cells, changed_by, note):
        self.updates.append((zone_id, changes, cells, changed_by, note))
        zone = self.zones.get(zone_id)
        if zone is None:
            return None
        self.zones[zone_id] = Zone(**{**zone.__dict__, **changes})
        return self.zones[zone_id]

    async def lookup(self, points, *, service, types):
        return [list(self.zones.values())[:1] for _ in points]

    async def history(self, zone_id):
        return [{"action": "created"}]


def _service() -> tuple[ZoneService, FakeRepository, FakeIndexer]:
    repository, indexer = FakeRepository(), FakeIndexer()
    return ZoneService(repository, indexer), repository, indexer


def _create(service: ZoneService, slug: str = "abidjan", **extra):
    return asyncio.run(
        service.create(
            slug=slug,
            name="Abidjan",
            zone_type="service_area",
            services=["all"],
            geometry=POLYGON,
            created_by="admin@example.com",
            **extra,
        )
    )


def test_create_normalises_and_computes_the_cells() -> None:
    service, repository, indexer = _service()

    zone = _create(service, slug=" Abidjan ")

    assert zone.slug == "abidjan"
    assert zone.geometry["type"] == "MultiPolygon"
    assert repository.cells[zone.id] == ["89751916243ffff", "89751916247ffff"]
    assert indexer.calls == 1


def test_duplicate_slug_is_refused() -> None:
    service, _, _ = _service()
    _create(service)

    with pytest.raises(ZoneAlreadyExistsError):
        _create(service)


def test_update_recomputes_cells_only_when_the_geometry_changes() -> None:
    service, repository, indexer = _service()
    zone = _create(service)

    asyncio.run(service.update(zone.id, {"name": "Abidjan 2"}, changed_by="a"))
    assert repository.updates[-1][2] is None and indexer.calls == 1

    asyncio.run(service.update(zone.id, {"geometry": POLYGON}, changed_by="a", note="moved"))
    assert repository.updates[-1][2] == ["89751916243ffff", "89751916247ffff"]
    assert indexer.calls == 2


def test_update_refuses_nothing_to_change_and_unknown_zone() -> None:
    service, _, _ = _service()
    zone = _create(service)

    with pytest.raises(InvalidZoneError):
        asyncio.run(service.update(zone.id, {}))
    with pytest.raises(ZoneNotFoundError):
        asyncio.run(service.update(999, {"active": False}))
    with pytest.raises(ZoneNotFoundError):
        asyncio.run(service.get(999))


def test_deactivate_by_update() -> None:
    service, repository, _ = _service()
    zone = _create(service)

    asyncio.run(service.update(zone.id, {"active": False}, changed_by="a"))

    assert repository.zones[zone.id].active is False
    assert asyncio.run(service.list_zones()) == []  # inactive hidden by default
    assert len(asyncio.run(service.list_zones(active=None))) == 1


@pytest.mark.parametrize("points", [[], [(5.3, -4.0)] * 101, [(95.0, -4.0)]])
def test_lookup_limits(points) -> None:
    service, _, _ = _service()

    with pytest.raises(InvalidZoneError):
        asyncio.run(service.lookup(points))


# ---- HTTP: auth and error mapping ------------------------------------------------------

client = TestClient(app)
ADMIN = User(id=1, email="admin@example.com", role="admin")


@pytest.fixture
def api():
    service, repository, indexer = _service()
    app.dependency_overrides[get_zone_service] = lambda: service
    yield service, repository
    app.dependency_overrides.clear()


def _as_admin_and_reader() -> None:
    app.dependency_overrides[require_admin_or_identity_admin] = lambda: ADMIN
    app.dependency_overrides[require_zones_reader] = lambda: object()


BODY = {"slug": "abidjan", "name": "Abidjan", "type": "service_area", "services": ["diddigo"], "geometry": POLYGON}


def test_create_read_list_lookup_update_flow(api) -> None:
    _as_admin_and_reader()

    created = client.post("/api/v1/zones", json=BODY)
    assert created.status_code == 201
    zone_id = created.json()["id"]
    assert created.json()["created_by"] == "admin@example.com"

    assert client.get(f"/api/v1/zones/{zone_id}").json()["slug"] == "abidjan"
    assert [zone["id"] for zone in client.get("/api/v1/zones").json()] == [zone_id]
    assert client.get("/api/v1/zones?type=no_go").json() == []

    one = client.get("/api/v1/zones/lookup?lat=5.335&lng=-4.025").json()
    assert one["zones"][0]["slug"] == "abidjan"
    many = client.post(
        "/api/v1/zones/lookup", json={"points": [{"lat": 5.335, "lng": -4.025}, {"lat": 5.0, "lng": -4.0}]}
    ).json()
    assert len(many["results"]) == 2

    patched = client.patch(f"/api/v1/zones/{zone_id}", json={"active": False, "note": "closed"})
    assert patched.status_code == 200 and patched.json()["active"] is False
    assert client.get(f"/api/v1/zones/{zone_id}/history").json() == [{"action": "created"}]


def test_errors_have_a_code_and_the_right_status(api) -> None:
    _as_admin_and_reader()
    client.post("/api/v1/zones", json=BODY)

    duplicate = client.post("/api/v1/zones", json=BODY)
    assert (duplicate.status_code, duplicate.json()["code"]) == (409, "zone_already_exists")

    bad = client.post("/api/v1/zones", json={**BODY, "slug": "other", "geometry": {"type": "Point", "coordinates": [0, 0]}})
    assert (bad.status_code, bad.json()["code"], bad.json()["field"]) == (422, "invalid_zone", "geometry")

    missing = client.get("/api/v1/zones/999")
    assert (missing.status_code, missing.json()["code"]) == (404, "zone_not_found")

    assert client.patch("/api/v1/zones/1", json={}).status_code == 422
    assert client.post("/api/v1/zones/lookup", json={"points": []}).status_code == 422


def test_zone_routes_need_authentication(api) -> None:
    for method, path in (
        ("get", "/api/v1/zones"),
        ("get", "/api/v1/zones/1"),
        ("get", "/api/v1/zones/lookup?lat=5.3&lng=-4.0"),
        ("post", "/api/v1/zones"),
        ("patch", "/api/v1/zones/1"),
        ("get", "/api/v1/zones/1/history"),
    ):
        response = getattr(client, method)(path)
        assert response.status_code == 401, (method, path)


def test_a_service_token_with_the_zones_scope_can_read_but_not_write(api, monkeypatch) -> None:
    seen = {}

    def fake_decode(token, *, x_client_id, required_scopes):
        seen["scopes"] = required_scopes
        return object()

    monkeypatch.setattr(settings, "identity_jwks_url", "https://identity.test/jwks.json")
    monkeypatch.setattr(zone_dependencies, "decode_identity_service_token", fake_decode)
    headers = {"Authorization": "Bearer service-token", "X-Client-ID": "diddigo-staging"}

    assert client.get("/api/v1/zones", headers=headers).status_code == 200
    assert seen["scopes"] == frozenset({"diddimap:zones:read"})
    assert client.post("/api/v1/zones", json=BODY, headers=headers).status_code == 401


# ---- import script (dry run: no database) ---------------------------------------------


def test_import_script_dry_run_checks_a_file(tmp_path) -> None:
    import json
    import subprocess
    import sys
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    good = tmp_path / "zones.geojson"
    good.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {"slug": "abidjan", "name": "Abidjan", "type": "service_area"},
                        "geometry": POLYGON,
                    }
                ],
            }
        )
    )
    bad = tmp_path / "bad.geojson"
    bad.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "properties": {"slug": "x"}, "geometry": POLYGON}
                ],
            }
        )
    )

    ok = subprocess.run(
        [sys.executable, "-m", "scripts.import_zones", str(good), "--dry-run"],
        cwd=backend, capture_output=True, text=True,
    )
    refused = subprocess.run(
        [sys.executable, "-m", "scripts.import_zones", str(bad), "--dry-run"],
        cwd=backend, capture_output=True, text=True,
    )

    assert ok.returncode == 0 and "Dry run: 1 zone(s) are valid" in ok.stdout
    assert refused.returncode != 0 and "Feature 0" in refused.stderr
