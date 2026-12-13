"""Remote ground truth: citation keys sent to a remote lookup, answers read as a store.

It sends `canonical_key` strings only and runs every comparison locally.

🔑 HOW EQUIVALENCE IS KEPT. The remote answers are put behind the same methods the
local store offers (`resolve`, `claimants`, `neighbourhood_count`, `year_evidence`,
...), and the shipped `CourtListenerSource._resolve_local` runs on them unchanged,
in authoritative mode. So the name comparison, the caption switch, the page
candidates and every miss sentence are the shipped code's, not a copy. The only
fields this module sets itself are the three the local path computes FROM TEXT:
`decided_year` (the server computes it the same way), `decided_line` (set where
`decided_year` is, from the same facts), and the printed caption,
which arrives as its two sides and is rebuilt into a head the check cuts back to
the same two sides.

🛑 NO OPINION BODY EXISTS ON THIS SIDE. `full_text` and `sub_opinions` are always empty on a
returned Resolution, so a quotation or holding check has nothing to read.
Quotation integrity is marked NOT CHECKED (`beacon.lookup_client`); it is not left
to run on an empty body.

🔑 Each key is checked against the server's own grammar (`lookup_keys`) BEFORE it is
sent. A key outside it reads unreachable on its own and never enters a batch, so
one bad key cannot blank the good ones.

⚠️ Fail closed: a refused request, a transport error, a missing snapshot id or a
key the server did not answer all read "ground truth unreachable", which the
existence check reports UNREACHED, never as a citation that was not found.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

import httpx

from beacon.groundtruth.courtlistener import (
    CourtListenerSource,
    GroundTruthSource,
    Resolution,
    SOURCE_NAME as CL_SOURCE_NAME,
)
from beacon.groundtruth.local_store import LocalHit, canonical_key, nm_candidate_keys
from beacon.groundtruth.lookup_keys import key_problem

SOURCE_NAME = "remote lookup"

#: Sends a list of keys, returns the service's response dict.
Transport = Callable[[list[str]], Awaitable[dict[str, Any]]]

#: Stands in for "the store holds text for this cluster" while the shipped name
#: confirmation runs, so a mismatch states that text was withheld, as it does
#: locally. It is removed before any Resolution leaves this module.
_HAS_TEXT = "\x00remote: text exists, not sent\x00"


class RemoteUnanswered(ValueError):
    """No usable answer for a key. A ValueError, so the shipped resolve reads it
    as 'ground truth unreachable' and fails closed."""


def _hit(d: dict[str, Any]) -> LocalHit:
    return LocalHit(
        cluster_id=d["cluster_id"],
        case_name=d.get("case_name"),
        year=d.get("year"),
        precedential=d.get("precedential"),
        citation_count=d.get("citation_count"),
        has_text=bool(d.get("has_text")),
        caption_text_chars=d.get("caption_text_chars"),
    )


class _AnswerStore:
    """The local-store methods `_resolve_local` calls, answered from responses."""

    def __init__(self) -> None:
        self.answers: dict[str, dict[str, Any]] = {}
        self.failures: dict[str, str] = {}
        self._clusters: dict[int, dict[str, Any]] = {}

    def put(self, key: str, answer: dict[str, Any]) -> None:
        self.answers[key] = answer
        for cid, facts in (answer.get("clusters") or {}).items():
            self._clusters[int(cid)] = facts

    def _answer(self, citation: str) -> dict[str, Any]:
        key = canonical_key(citation)
        if key in self.failures:
            raise RemoteUnanswered(f"remote lookup unreachable: {self.failures[key]}")
        answer = self.answers.get(key)
        if answer is None:
            raise RemoteUnanswered("remote lookup unreachable: no answer for this key")
        if answer.get("status") not in ("resolved", "not_found"):
            raise RemoteUnanswered(
                f"remote lookup unreachable: the service answered {answer.get('status')!r}"
            )
        return answer

    def _facts(self, cluster_id: int) -> dict[str, Any]:
        facts = self._clusters.get(cluster_id)
        if facts is None:
            raise RemoteUnanswered("remote lookup unreachable: no facts for this decision")
        return facts

    # --- the store surface ---------------------------------------------------

    def resolve(self, citation: str) -> LocalHit | None:
        a = self._answer(citation)
        return _hit(a["hit"]) if a["status"] == "resolved" else None

    def claimants(self, citation: str) -> list[LocalHit]:
        a = self._answer(citation)
        return [_hit(c) for c in a.get("claimants") or []]

    def neighbourhood_count(self, citation: str) -> int | None:
        return self._answer(citation).get("neighbourhood_count")

    def year_evidence(self, cluster_id: int) -> int | None:
        return self._facts(cluster_id).get("year_evidence")

    def opinion_text(self, cluster_id: int) -> str | None:
        return _HAS_TEXT if self._facts(cluster_id).get("has_text") else None

    def opinion_texts(self, cluster_id: int) -> list[tuple[str, str | None]]:
        return []

    def sibling_clusters(self, cluster_id: int) -> list[tuple[int, str]]:
        return [(int(c), n) for c, n in self._facts(cluster_id).get("sibling_clusters") or []]

    def opinion_type(self, cluster_id: int) -> str | None:
        return self._facts(cluster_id).get("opinion_type")

    def printed_caption_heads(self, cluster_id: int, k: int = 0) -> list[str]:
        """A short head rebuilt from each pair of caption sides the server sent.

        The existence check cuts sides from a head with `_printed_sides`, so each
        pair is put back into the smallest head that cuts to the SAME pair, and a
        head that does not is dropped: then R-PC cannot fire on it and the name
        flag stands. Only the sides are sent, 199 characters each.
        """
        from beacon.checks.citation_existence import _printed_sides

        heads = []
        for pair in self._facts(cluster_id).get("caption_sides") or []:
            if not pair:
                continue
            head = f"{pair[0]}Plaintiff,\n\nv.{pair[1]}Defendant."
            if _printed_sides(head) == (pair[0], pair[1]):
                heads.append(head)
        return heads


def _refuse_network(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("remote lookup source never calls CourtListener")


class _Resolver(CourtListenerSource):
    """The shipped local path, on the answer store, with no route to the API."""

    def _resolve_local(self, citation, *, need_text, asserted_name=None):
        resolution = super()._resolve_local(
            citation, need_text=need_text, asserted_name=asserted_name
        )
        if resolution is not None and resolution.found and resolution.cluster_id is not None:
            facts = self._local_store._facts(resolution.cluster_id)
            if need_text:
                resolution.decided_year = facts.get("decided_year")
                resolution.decided_line = facts.get("decided_line")
        return resolution


class RemoteLookupSource(GroundTruthSource):
    """Ground truth answered by a remote lookup service. Search is not offered."""

    #: The CORPUS, as the local path names it in every finding ("... in
    #: courtlistener"): the remote store is a CourtListener snapshot. HOW it was
    #: reached is stated by `corpus_version()["source"]`, "remote lookup".
    name = CL_SOURCE_NAME

    def __init__(self, transport: Transport, *, service: str = "veriph.ai lookup service") -> None:
        self._transport = transport
        self._service = service
        self._store = _AnswerStore()
        self._resolver = _Resolver(
            local_store=self._store,  # type: ignore[arg-type]
            local_authoritative=True,
            client=httpx.AsyncClient(transport=httpx.MockTransport(_refuse_network)),
        )
        self._snapshot: dict[str, Any] = {}
        #: Every key list sent, in order, for the capture check.
        self.sent: list[list[str]] = []

    async def aclose(self) -> None:
        await self._resolver.aclose()
        client = self._resolver._client
        if client is not None:
            await client.aclose()

    async def _fetch(self, keys: list[str]) -> None:
        self.sent.append(list(keys))
        try:
            response = await self._transport(list(keys))
        except Exception as exc:  # transport failure: unreachable, never "not found"
            for k in keys:
                self._store.failures[k] = f"{type(exc).__name__}"
            return
        if not isinstance(response, dict) or "refused" in response:
            reason = response.get("refused") if isinstance(response, dict) else "malformed response"
            for k in keys:
                self._store.failures[k] = f"the service refused the request: {reason}"
            return
        if not response.get("snapshot_id") or response.get("snapshot_stale", True):
            for k in keys:
                self._store.failures[k] = "the service named no current snapshot"
            return
        answers = response.get("answers")
        if not isinstance(answers, list) or len(answers) != len(keys):
            for k in keys:
                self._store.failures[k] = "the service's answers do not match the keys sent"
            return
        self._snapshot = {
            "snapshot_id": response["snapshot_id"],
            "snapshot_stale": response["snapshot_stale"],
        }
        for k, a in zip(keys, answers):
            self._store.put(k, a)

    def _wanted(self, key: str) -> bool:
        """True when `key` should be fetched; a key outside the grammar is failed here."""
        if key in self._store.answers or key in self._store.failures:
            return False
        problem = key_problem(key)
        if problem is not None:
            self._store.failures[key] = f"the key is outside the lookup grammar ({problem}); it was not sent"
            return False
        return True

    async def prefetch(self, citations: list[str]) -> None:
        """Resolve many keys in one request. Optional; `resolve` fetches singly."""
        keys: list[str] = []
        for c in citations:
            early, base = self._resolver._precheck(c)
            if early is None and base:
                # Every key the citation may mean: two for an unpadded NM cite.
                for k in nm_candidate_keys(canonical_key(base)):
                    if k not in keys and self._wanted(k):
                        keys.append(k)
        if keys:
            await self._fetch(keys)

    async def resolve(
        self,
        citation: str,
        *,
        need_text: bool = False,
        asserted_name: str | None = None,
    ) -> Resolution:
        early, base = self._resolver._precheck(citation)
        if early is None and base:
            wanted = [k for k in nm_candidate_keys(canonical_key(base)) if self._wanted(k)]
            if wanted:
                await self._fetch(wanted)
        resolution = await self._resolver.resolve(
            citation, need_text=need_text, asserted_name=asserted_name
        )
        # 🛑 Nothing that stands in for text leaves this module.
        if resolution.full_text == _HAS_TEXT:
            resolution.full_text = None
        resolution.sub_opinions = []
        return resolution

    def printed_caption_heads(self, cluster_id: int | None) -> list[str]:
        if cluster_id is None:
            return []
        return self._store.printed_caption_heads(cluster_id)

    def corpus_version(self) -> dict[str, object]:
        """Names the remote snapshot under its own key, never `snapshot_id`.

        🔑 The record sentence for a remote lookup lands after launch. Until it
        does, `SnapshotId.from_corpus_version` must refuse, so no record can be
        written that omits it (exit 8, or 1 for a BLOCKED run). Keeping
        the id out of `snapshot_id` is what makes it refuse.
        """
        return {
            "source": SOURCE_NAME,
            "snapshot": "remote",
            "service": self._service,
            "remote_snapshot_id": self._snapshot.get("snapshot_id"),
            "remote_snapshot_stale": self._snapshot.get("snapshot_stale", True),
            "reproducible": False,
            "note": (
                "Citations were looked up in a remote store the reader cannot inspect. "
                "A record for this run is not written in this release."
            ),
        }


__all__ = ["RemoteLookupSource", "RemoteUnanswered", "SOURCE_NAME", "Transport"]
