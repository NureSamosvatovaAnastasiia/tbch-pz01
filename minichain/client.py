import json
import urllib.error
import urllib.request
from typing import Optional


class RemoteError(Exception):

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


def request_json(url: str, method: str = "GET", payload=None, headers: Optional[dict] = None,
                 timeout: float = 5.0):
    data = None
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
            msg = body.get("error", body)
        except Exception:
            msg = e.reason
        raise RemoteError(str(msg), e.code) from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RemoteError(f"cannot reach {url}: {e}") from None
