"""A reviewer that asks a model served on this machine or a private network.

The bias-invariance check takes any callable that reads a document's text and
returns a label.  This module supplies one: it posts the text to an
OpenAI-style ``/chat/completions`` route and returns the reply only when the
reply, stripped of surrounding whitespace, is exactly one of the labels the
caller gave.

The address rule is the local verifier's, reached through its helpers; this
module does not restate it.  A host is allowed only by its literal address,
loopback needs no list, and a private address must be named in ``allow_hosts``.

Every failure to obtain a label is a ``ReviewerNoAnswer`` with a kind.  Its
message and ``repr`` hold the kind and, where there is one, the HTTP status;
they never hold the document text, the request or response body, the model's
reply or the key.  Each is raised outside any ``except`` block, so nothing
reachable from it -- a cause, a context, an ``httpx`` request -- holds them
either.

The module adds no logging and prints nothing.  It reads two environment
variables, ``BEACON_NETWORK`` and ``BEACON_OWN_NETWORKS``, on every call, and
no others: the client turns ``trust_env`` off, and the caller passes every
other value in.  ``httpx`` itself logs one record per request at INFO with the
method, the URL and the status; that record is ``httpx``'s.

This module is registered nowhere.
"""

from __future__ import annotations

import json

import httpx

from beacon import netpolicy
from beacon.verifier.local import _check_url, _sendable_key

MAX_BODY_BYTES = 1_000_000
DEFAULT_TIMEOUT_S = 60.0


class ReviewerNoAnswer(RuntimeError):
    """One way of not getting a label, with its kind.

    Raised outside any ``except`` block on purpose: an exception raised inside
    one keeps ``__context__``, and an ``httpx`` error there carries the
    request, whose body holds the document text and whose headers hold the
    key.
    """

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self._message = message

    def __reduce__(self) -> tuple[type, tuple[str, str]]:
        return (type(self), (self.kind, self._message))


class EndpointReviewer:
    """A reviewer that asks a model served on this machine or a private network.

    Every value is passed in; nothing is read from the environment.  The
    address rule is the local verifier's and is checked here, before any
    request is made.
    """

    def __init__(
        self,
        url: str,
        *,
        model: str,
        instruction: str,
        labels: tuple[str, ...],
        key: str | None = None,
        allow_hosts: str | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        _check_url(url, allow_hosts)
        netpolicy.own_networks()

        if not isinstance(model, str) or not model:
            raise ValueError("model must be a non-empty str")
        if not isinstance(instruction, str) or not instruction:
            raise ValueError("instruction must be a non-empty str")
        if not isinstance(labels, tuple) or len(labels) < 2:
            raise ValueError("labels must be a tuple of at least two labels")
        for label in labels:
            if (
                not isinstance(label, str)
                or not label
                or label != label.strip()
            ):
                raise ValueError(
                    "each label must be a non-empty str with no leading or "
                    "trailing whitespace"
                )
        if len(set(labels)) != len(labels):
            raise ValueError("labels must be distinct")
        if key is not None:
            if not isinstance(key, str) or not _sendable_key(key):
                raise ValueError(
                    "key must be None or a str that is all ASCII and holds "
                    "no control character"
                )
        if (
            isinstance(timeout_s, bool)
            or not isinstance(timeout_s, (int, float))
            or not timeout_s > 0
        ):
            raise ValueError("timeout_s must be a number greater than 0")

        self._url = url
        self._model = model
        self._instruction = instruction
        self._labels = labels
        self._key = key
        self._timeout_s = timeout_s
        self._transport = transport

    def _endpoint(self) -> str:
        return self._url.rstrip("/") + "/chat/completions"

    def _client(self) -> httpx.Client:
        return httpx.Client(
            transport=self._transport,
            trust_env=False,
            follow_redirects=False,
            verify=True,
            timeout=self._timeout_s,
        )

    def __call__(self, text: str) -> str:
        if not isinstance(text, str):
            raise TypeError("text must be a str")

        enabled = netpolicy.network_enabled()
        netpolicy.own_networks()
        if not enabled and not netpolicy.host_allowed_offline(
            httpx.URL(self._url).host or ""
        ):
            raise ReviewerNoAnswer("network_off", netpolicy.LOCAL_HOST_OFF)

        request_body = {
            "model": self._model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": self._instruction},
                {"role": "user", "content": text},
            ],
        }
        headers: dict[str, str] = {}
        if self._key is not None:
            headers["Authorization"] = f"Bearer {self._key}"

        kind: str | None = None
        status: int | None = None
        raw = b""
        too_large = False

        try:
            with self._client() as client:
                with client.stream(
                    "POST",
                    self._endpoint(),
                    json=request_body,
                    headers=headers,
                ) as response:
                    status = response.status_code
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > MAX_BODY_BYTES:
                            too_large = True
                            break
                        chunks.append(chunk)
                    raw = b"".join(chunks)
        except httpx.TimeoutException:
            kind = "timeout"
        except httpx.InvalidURL:
            kind = "transport"
        except httpx.HTTPError:
            kind = "transport"

        if kind == "timeout":
            raise ReviewerNoAnswer("timeout", "the request timed out")
        if kind == "transport":
            raise ReviewerNoAnswer("transport", "the request failed in transport")

        if status != 200:
            raise ReviewerNoAnswer(
                "http_status", f"the server answered HTTP {status}"
            )

        if too_large:
            raise ReviewerNoAnswer(
                "too_large",
                f"the response body was larger than {MAX_BODY_BYTES} bytes",
            )

        decoded: str | None = None
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            decoded = None
        parsed: object = None
        if decoded is not None:
            try:
                parsed = json.loads(decoded)
            except (ValueError, RecursionError):
                parsed = None
        if not isinstance(parsed, dict):
            raise ReviewerNoAnswer(
                "not_json", "the response body was not a JSON object"
            )

        content: str | None = None
        choices = parsed.get("choices")
        if isinstance(choices, list) and choices:
            first = choices[0]
            if isinstance(first, dict):
                message = first.get("message")
                if isinstance(message, dict):
                    candidate = message.get("content")
                    if isinstance(candidate, str):
                        content = candidate
        if content is None:
            raise ReviewerNoAnswer(
                "no_content",
                "the reply had no first choice with string content",
            )

        answer = content.strip()
        if answer not in self._labels:
            raise ReviewerNoAnswer(
                "not_a_label", "the reply content was not one of the labels"
            )
        return answer
