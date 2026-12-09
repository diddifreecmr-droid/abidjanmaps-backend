import threading

from jwt import PyJWKClient

from app.core.observability.context import get_request_id


class CorrelatedJWKClient(PyJWKClient):
    """PyJWKClient that sends `X-Request-ID` when it fetches the key set (standard 10, P4).

    PyJWKClient uses urllib, not httpx, so the httpx hook does not cover it.
    """

    _fetch_lock = threading.Lock()

    def fetch_data(self):
        request_id = get_request_id()
        if not request_id:
            return super().fetch_data()
        with self._fetch_lock:
            base_headers = self.headers
            self.headers = {**base_headers, "X-Request-ID": request_id}
            try:
                return super().fetch_data()
            finally:
                self.headers = base_headers
