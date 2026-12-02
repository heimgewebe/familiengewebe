"""Loopback-only proof of the narrow NABU-facing contract."""
import json
import uuid
import urllib.request

class FamilyClient:
    def __init__(self, token, port=8765):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Invalid port")
        self.base = f"http://127.0.0.1:{port}"
        self.token = token

    def _request(self, path, data=None):
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(self.base + path, data=body, headers={
            "Authorization": "Bearer " + self.token, "Content-Type": "application/json"
        })
        # No proxy or redirects; this demonstration must not forward credentials.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(request, timeout=5) as response:
            return json.load(response)

    def list_items(self):
        return self._request("/api/items")["items"]

    def add_item(self, kind, title, date=None):
        return self._request("/api/items", {"kind": kind, "title": title, "date": date})

    def complete_item(self, item_id, done=True):
        if type(done) is not bool:
            raise ValueError("done must be boolean")
        item_id = str(uuid.UUID(item_id))
        return self._request("/api/items/" + item_id + "/completion", {"done": done})
