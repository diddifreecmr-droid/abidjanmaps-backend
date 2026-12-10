from redis.asyncio import Redis


def create_redis(url: str) -> Redis:
    """Async client for the shared redis-cache (account `diddimap`). Strings, not bytes."""
    return Redis.from_url(url, decode_responses=True)
