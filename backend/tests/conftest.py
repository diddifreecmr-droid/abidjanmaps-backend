import sys
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_database_for_toll_lookup():
    """POST /route reads tolls from the database: tests get a lookup that answers 'no toll'."""
    from app.main import app
    from app.modules.routing.application.ports.toll_lookup import TollLookup
    from app.modules.routing.presentation.route_api import get_toll_lookup

    class NoToll(TollLookup):
        async def is_toll_on_route(self, route_geometry: dict) -> bool:
            return False

    app.dependency_overrides[get_toll_lookup] = NoToll
    yield
    app.dependency_overrides.pop(get_toll_lookup, None)
