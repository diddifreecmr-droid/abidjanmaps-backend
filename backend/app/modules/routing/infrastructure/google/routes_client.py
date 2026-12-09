"""Small client for the Google Routes API (computeRoutes), duration only.

The API key travels in a header, never in the URL, so it cannot end up in an access log.
"""

from dataclasses import dataclass

import httpx

from app.modules.routing.domain.entities.coordinate import Coordinate
from app.shared.configuration.settings import Settings, settings as default_settings


class ProviderConfigurationError(ValueError):
    """A provider is selected but not configured (for example no API key)."""


class GoogleRoutesError(Exception):
    """The call to Google failed. `reason` is a short, loggable word."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class GoogleRoute:
    geometry: dict
    distance_m: int
    duration_s: int


class GoogleRoutesClient:
    def __init__(self, *, api_key: str, base_url: str, timeout_s: float) -> None:
        self._api_key = api_key
        self._url = f"{base_url.rstrip('/')}/directions/v2:computeRoutes"
        self._timeout_s = timeout_s

    @classmethod
    def from_settings(cls, current: Settings | None = None) -> "GoogleRoutesClient":
        current = current or default_settings
        if not current.google_maps_api_key:
            raise ProviderConfigurationError("GOOGLE_MAPS_API_KEY is not set")
        return cls(
            api_key=current.google_maps_api_key,
            base_url=current.google_routes_base_url,
            timeout_s=current.google_timeout_seconds,
        )

    def _body(self, start: Coordinate, end: Coordinate, travel_mode: str, preference: str) -> dict:
        return {
            "origin": {"location": {"latLng": {"latitude": start.lat, "longitude": start.lng}}},
            "destination": {"location": {"latLng": {"latitude": end.lat, "longitude": end.lng}}},
            "travelMode": travel_mode,
            "routingPreference": preference,
        }

    async def _post(self, body: dict, field_mask: str) -> httpx.Response:
        headers = {"X-Goog-Api-Key": self._api_key, "X-Goog-FieldMask": field_mask}
        try:
            async with httpx.AsyncClient(timeout=self._timeout_s) as client:
                response = await client.post(self._url, json=body, headers=headers)
        except httpx.TimeoutException as exc:
            raise GoogleRoutesError("timeout") from exc
        except httpx.RequestError as exc:
            raise GoogleRoutesError("network_error") from exc

        if response.status_code == 429:
            raise GoogleRoutesError("quota")
        if response.status_code in (401, 403):
            raise GoogleRoutesError("auth")
        if response.status_code >= 500:
            raise GoogleRoutesError("server_error")
        if response.status_code >= 400:
            raise GoogleRoutesError("bad_request")
        return response

    async def traffic_duration_s(self, start: Coordinate, end: Coordinate, travel_mode: str) -> int:
        """Duration in seconds with live traffic (TRAFFIC_AWARE). Only this field is asked for."""
        body = self._body(start, end, travel_mode, "TRAFFIC_AWARE")
        return _parse_duration(await self._post(body, "routes.duration"))

    async def compute_routes(
        self, start: Coordinate, end: Coordinate, travel_mode: str, *, alternatives: bool
    ) -> list[GoogleRoute]:
        """Routes without traffic (cheapest preference): geometry, distance and duration."""
        body = self._body(start, end, travel_mode, "TRAFFIC_UNAWARE")
        body["polylineEncoding"] = "GEO_JSON_LINESTRING"
        if alternatives:
            body["computeAlternativeRoutes"] = True
        mask = "routes.duration,routes.distanceMeters,routes.polyline.geoJsonLinestring"
        return _parse_routes(await self._post(body, mask))


def _seconds(raw: object) -> int:
    # Google gives durations as a string of seconds, for example "480s".
    seconds = float(str(raw).removesuffix("s"))
    if seconds < 0:
        raise ValueError("negative duration")
    return round(seconds)


def _parse_routes(response: httpx.Response) -> list[GoogleRoute]:
    try:
        raw_routes = response.json().get("routes") or []
        routes = []
        for raw in raw_routes:
            geometry = raw["polyline"]["geoJsonLinestring"]
            if geometry.get("type") != "LineString" or len(geometry["coordinates"]) < 2:
                raise ValueError("bad geometry")
            routes.append(
                GoogleRoute(
                    geometry={"type": "LineString", "coordinates": geometry["coordinates"]},
                    distance_m=round(float(raw["distanceMeters"])),
                    duration_s=_seconds(raw["duration"]),
                )
            )
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise GoogleRoutesError("invalid_response") from exc
    return routes


def _parse_duration(response: httpx.Response) -> int:
    try:
        routes = response.json().get("routes") or []
        raw = routes[0]["duration"]
        # Google gives durations as a string of seconds, for example "480s".
        seconds = float(str(raw).removesuffix("s"))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise GoogleRoutesError("invalid_response") from exc
    if seconds < 0:
        raise GoogleRoutesError("invalid_response")
    return round(seconds)
