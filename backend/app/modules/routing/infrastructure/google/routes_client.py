"""Small client for the Google Routes API (computeRoutes), duration only.

The API key travels in a header, never in the URL, so it cannot end up in an access log.
"""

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

    async def traffic_duration_s(self, start: Coordinate, end: Coordinate, travel_mode: str) -> int:
        """Duration in seconds with live traffic (TRAFFIC_AWARE). Only this field is asked for."""
        body = {
            "origin": {"location": {"latLng": {"latitude": start.lat, "longitude": start.lng}}},
            "destination": {"location": {"latLng": {"latitude": end.lat, "longitude": end.lng}}},
            "travelMode": travel_mode,
            "routingPreference": "TRAFFIC_AWARE",
        }
        headers = {
            "X-Goog-Api-Key": self._api_key,
            "X-Goog-FieldMask": "routes.duration",
        }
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
        return _parse_duration(response)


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
