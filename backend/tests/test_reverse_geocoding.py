"""GET /geocoding/reverse (ticket 385)."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.map_data.presentation import reverse_geocoding_api as reverse_module
from app.modules.zones.domain.entities.zone import ZoneError
from app.modules.zones.presentation.dependencies import get_zone_service

URL = "/api/v1/geocoding/reverse"


class FakePlaces:
    items: list = []
    seen: dict = {}

    def __init__(self, session) -> None:
        pass

    async def nearby(self, **kwargs):
        FakePlaces.seen = kwargs
        return FakePlaces.items


class FakeRoads:
    items: list = []
    seen: dict = {}

    def __init__(self, session) -> None:
        pass

    async def nearby(self, **kwargs):
        FakeRoads.seen = kwargs
        return FakeRoads.items


class FakeAddresses:
    items: list = []
    seen: dict = {}

    def __init__(self, session) -> None:
        pass

    async def nearby(self, **kwargs):
        FakeAddresses.seen = kwargs
        return FakeAddresses.items


class FakeZones:
    answer: list = []
    error: Exception | None = None
    seen: dict = {}

    async def lookup(self, points, **kwargs):
        FakeZones.seen = {"points": points, **kwargs}
        if FakeZones.error:
            raise FakeZones.error
        return [FakeZones.answer]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(reverse_module, "SQLAlchemyPlaceRepository", FakePlaces)
    monkeypatch.setattr(reverse_module, "SQLAlchemyRoadRepository", FakeRoads)
    monkeypatch.setattr(reverse_module, "SQLAlchemyAddressRepository", FakeAddresses)

    async def fake_location(place, session):
        return {"lat": place.lat, "lng": place.lng}

    async def fake_geometry(road, session):
        return {"type": "LineString", "coordinates": [[-4.0, 5.3], [-4.01, 5.31]]}

    monkeypatch.setattr(reverse_module, "_place_location", fake_location)
    monkeypatch.setattr(reverse_module, "_road_geometry", fake_geometry)

    async def fake_session():
        yield object()

    app.dependency_overrides[reverse_module.get_async_session] = fake_session
    app.dependency_overrides[get_zone_service] = lambda: FakeZones()
    FakePlaces.items, FakeRoads.items, FakeAddresses.items = [], [], []
    FakeZones.answer, FakeZones.error = [], None
    yield TestClient(app)
    app.dependency_overrides.clear()


def _place(place_id, name, distance):
    place = SimpleNamespace(
        id=place_id, name=name, category="market", lat=5.33, lng=-4.02, validation_status="validated"
    )
    return place, distance


def test_nothing_around_answers_200_with_empty_lists(client):
    response = client.get(URL, params={"lat": 5.33, "lng": -4.02})

    assert response.status_code == 200
    body = response.json()
    assert body["places"] == [] and body["road"] is None and body["zones"] == []
    assert body["query"] == {"lat": 5.33, "lng": -4.02, "radius_m": 100}


def test_places_road_and_commune_are_returned(client):
    FakePlaces.items = [_place(1, "Marché", 12.34), _place(2, "Pharmacie", 80.0)]
    FakeRoads.items = [(SimpleNamespace(id=9, name="Boulevard"), 5.55)]
    FakeZones.answer = [SimpleNamespace(slug="abidjan-cocody", name="Cocody", type="region")]

    body = client.get(URL, params={"lat": 5.33, "lng": -4.02}).json()

    assert [p["name"] for p in body["places"]] == ["Marché", "Pharmacie"]
    assert body["places"][0]["distance_m"] == 12.3
    assert body["road"]["name"] == "Boulevard" and body["road"]["distance_m"] == 5.5
    assert body["zones"] == [{"slug": "abidjan-cocody", "name": "Cocody", "type": "region"}]


def test_defaults_and_parameters_reach_the_repositories(client):
    client.get(URL, params={"lat": 5.33, "lng": -4.02, "radius_m": 250, "limit": 5})

    assert FakePlaces.seen == {"lat": 5.33, "lng": -4.02, "radius_m": 250, "limit": 5}
    assert FakeRoads.seen["limit"] == 1


def test_only_public_zone_types_are_asked(client):
    client.get(URL, params={"lat": 5.33, "lng": -4.02})

    assert FakeZones.seen["types"] == ["region"]


def test_a_zone_error_does_not_break_the_answer(client):
    FakeZones.error = ZoneError("broken")

    response = client.get(URL, params={"lat": 5.33, "lng": -4.02})

    assert response.status_code == 200 and response.json()["zones"] == []


@pytest.mark.parametrize(
    "params",
    [
        {"lat": 5.33},
        {"lat": 91, "lng": -4.0},
        {"lat": 5.3, "lng": -4.0, "radius_m": 501},
        {"lat": 5.3, "lng": -4.0, "radius_m": 0},
        {"lat": 5.3, "lng": -4.0, "limit": 11},
        {"lat": 5.3, "lng": -4.0, "limit": 0},
    ],
)
def test_bad_parameters_are_refused(client, params):
    assert client.get(URL, params=params).status_code == 422


def test_address_is_built_from_landmark_street_and_commune(client):
    FakePlaces.items = [_place(1, "Cathédrale Saint Paul", 8.7)]
    FakeRoads.items = [(SimpleNamespace(id=9, name="Avenue Jean-Paul II"), 97.7)]
    FakeZones.answer = [SimpleNamespace(slug="abidjan-plateau", name="Plateau", type="region")]

    address = client.get(URL, params={"lat": 5.33, "lng": -4.02}).json()["address"]

    assert address["formatted"] == "Près de Cathédrale Saint Paul, Avenue Jean-Paul II, Plateau"
    assert address["street"] == "Avenue Jean-Paul II" and address["street_distance_m"] == 97.7
    assert address["landmark"] == "Cathédrale Saint Paul" and address["commune"] == "Plateau"
    assert address["house_number"] is None and address["precision"] == "street"


def test_address_precision_goes_down_with_the_data(client):
    FakeZones.answer = [SimpleNamespace(slug="abidjan-plateau", name="Plateau", type="region")]
    assert client.get(URL, params={"lat": 5.3, "lng": -4.0}).json()["address"]["precision"] == "zone"
    assert client.get(URL, params={"lat": 5.3, "lng": -4.0}).json()["address"]["formatted"] == "Plateau"

    FakeZones.answer = []
    address = client.get(URL, params={"lat": 5.3, "lng": -4.0}).json()["address"]
    assert address["precision"] == "none" and address["formatted"] is None

    FakePlaces.items = [_place(1, "Marché", 5.0)]
    assert client.get(URL, params={"lat": 5.3, "lng": -4.0}).json()["address"]["precision"] == "landmark"


def _address(distance=12.0, number="39", street="Boulevard Hassan II"):
    row = SimpleNamespace(
        id=5, house_number=number, street=street, suburb=None, city="Cocody", source="MCLU/PADA"
    )
    return row, distance


def test_a_real_address_beats_the_landmark_and_street(client):
    FakeAddresses.items = [_address()]
    FakePlaces.items = [_place(1, "Marché", 5.0)]
    FakeRoads.items = [(SimpleNamespace(id=9, name="Autre rue"), 20.0)]
    FakeZones.answer = [SimpleNamespace(slug="abidjan-cocody", name="Cocody", type="region")]

    body = client.get(URL, params={"lat": 5.33, "lng": -4.02}).json()

    assert body["address"]["precision"] == "address"
    assert body["address"]["formatted"] == "39 Boulevard Hassan II, Cocody"
    assert body["address"]["house_number"] == "39" and body["address"]["street"] == "Boulevard Hassan II"
    assert body["address"]["street_distance_m"] == 12.0
    assert body["nearest_address"]["source"] == "MCLU/PADA"
    assert FakeAddresses.seen == {"lat": 5.33, "lng": -4.02, "radius_m": 50, "limit": 1}


def test_no_address_point_means_no_nearest_address(client):
    body = client.get(URL, params={"lat": 5.33, "lng": -4.02}).json()

    assert body["nearest_address"] is None and body["address"]["house_number"] is None


def test_a_suburb_equal_to_the_commune_is_said_once(client):
    row, distance = _address()
    row.suburb = "cocody"
    FakeAddresses.items = [(row, distance)]
    FakeZones.answer = [SimpleNamespace(slug="abidjan-cocody", name="Cocody", type="region")]

    address = client.get(URL, params={"lat": 5.33, "lng": -4.02}).json()["address"]

    assert address["formatted"] == "39 Boulevard Hassan II, cocody"


def test_a_different_suburb_is_kept(client):
    row, distance = _address()
    row.suburb = "Riviera"
    FakeAddresses.items = [(row, distance)]
    FakeZones.answer = [SimpleNamespace(slug="abidjan-cocody", name="Cocody", type="region")]

    address = client.get(URL, params={"lat": 5.33, "lng": -4.02}).json()["address"]

    assert address["formatted"] == "39 Boulevard Hassan II, Riviera, Cocody"
