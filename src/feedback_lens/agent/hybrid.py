"""Local proposal adapter. No session state is shared between requests."""

import json
from http.client import HTTPConnection, HTTPException
from time import monotonic

from .natural import NaturalPlanner
from .semantic import Planner


class Qwen:
    name = "qwen3-4b-instruct-2507-q4_k_m"

    def _structured_request(self, messages, schema, timeout, *, max_tokens=512):
        body = {
            "model": self.name,
            "temperature": 0,
            "seed": 20261216,
            "max_tokens": max_tokens,
            "messages": messages,
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "feedback_plan", "strict": True, "schema": schema},
            },
        }
        # No redirects, proxy, external URL or model-selected endpoint.
        conn = HTTPConnection("127.0.0.1", 18766, timeout=timeout)
        start = monotonic()
        try:
            conn.request(
                "POST",
                "/v1/chat/completions",
                json.dumps(body, ensure_ascii=False).encode(),
                {"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError("local model unavailable")
            data = json.loads(response.read(262145))
            if monotonic() - start > timeout:
                raise TimeoutError()
            if data.get("model") != self.name or len(data["choices"]) != 1:
                raise ValueError("unexpected model response")
            choice = data["choices"][0]
            return {
                "raw": choice["message"]["content"],
                "finish_reason": choice["finish_reason"],
                "usage": data.get("usage"),
            }
        except (HTTPException, KeyError, IndexError, AttributeError, TypeError) as exc:
            raise ValueError("invalid local response") from exc
        finally:
            conn.close()


class Hybrid(Planner):
    """Compile known operations first. The fallback gets a clean dialogue before any tool call."""

    def __init__(self, client=None):
        super().__init__("D")
        self.name = "hybrid-qwen4b" if client else "hybrid-offline"
        self.fallback = NaturalPlanner(client)
