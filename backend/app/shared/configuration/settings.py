from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "AbidjanMaps Routing Service"
    app_version: str = "1.0.0"
    environment: str = "development"
    log_level: str = "INFO"
    osrm_base_url: str = "http://osrm.alphamotors-cameroun.fyi"
    osrm_username: str | None = None
    osrm_password: str | None = None
    osrm_profile: str = "driving"
    osrm_timeout_seconds: int = 5
    routing_provider: str = "osrm"
    traffic_provider: str = "none"
    allow_provider_override: bool = False
    # Heatmap worker (ticket 368): shared `redis-cache`, account `diddimap`. Empty = worker off.
    geoactivity_redis_url: str = Field(
        default="",
        validation_alias=AliasChoices("DIDDI_MAP_GEOACTIVITY_REDIS_URL", "geoactivity_redis_url"),
    )
    geoactivity_producers: str = "diddigo,diddisend,diddifood"
    geoactivity_stream_pattern: str = "{producer}.geoactivity.v1"
    geoactivity_group_pattern: str = "diddimap-{producer}-v1"
    geoactivity_dead_letter_pattern: str = "diddimap.{producer}-dead-letter.v1"
    geoactivity_batch_size: int = 100
    geoactivity_block_ms: int = 5000
    geoactivity_maintenance_seconds: int = 600
    # zone pressure: data older than this is flagged stale (ticket 369)
    pressure_stale_seconds: int = Field(default=180, ge=30, le=3600)
    # who may ask traffic=true on POST /route: off, log (warn only) or enforce (ticket 380)
    traffic_token_mode: Literal["off", "log", "enforce"] = "log"
    google_maps_api_key: str | None = None
    google_routes_base_url: str = "https://routes.googleapis.com"
    google_timeout_seconds: float = 3.0
    traffic_cache_ttl_seconds: float = 300.0
    traffic_cache_negative_ttl_seconds: float = 30.0
    traffic_cache_cell_resolution: int = 9
    traffic_cache_max_entries: int = 5000
    enrichment_match_tolerance_m: float = 15.0
    # flat toll price in XOF shown by POST /route when the route crosses a toll road
    toll_amount_xof: int = Field(default=500, ge=0)
    database_url: str = "postgresql+asyncpg://mapuser:mapdevpassword@db:5432/mapdb"
    auth_secret_key: str = "dev-only-change-this-secret-before-deployment"
    auth_token_expire_minutes: int = 480
    auth_algorithm: str = "HS256"
    diddigo_service_client_id: str | None = None
    diddigo_service_token_sha256: str | None = None
    identity_jwks_url: str | None = None
    identity_issuer: str = "diddifree-id"
    diddimap_service_audience: str = "diddimap"
    coverage_min_lat: float = 5.0
    coverage_max_lat: float = 6.0
    coverage_min_lng: float = -5.0
    coverage_max_lng: float = -3.0
    base_fare_xof: int = 500
    price_per_km_xof: int = 200
    price_per_minute_xof: int = 20
    minimum_fare_xof: int = 1000
    fare_rounding_xof: int = 50
    allowed_profile: str = "car"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
