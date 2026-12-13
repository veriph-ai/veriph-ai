"""Ground truth for user-declared sources — URLs, files, and wiki notes.

The legal corpus is immutable, canonical, and has a citation system. Ordinary
sources have none of that: a URL resolves today and 404s tomorrow, says one thing
this morning and another this afternoon, and has no identifier beyond itself.
That difference is the whole design problem here, and it has one answer:
**snapshot and hash at citation time.**

Once a source is content-addressed, three things follow. Verification compares
against the bytes that were actually cited rather than whatever the page says
now. Drift — "the page you cited has changed" — becomes detectable, which is a
failure mode with no analogue in case law, since opinions do not change. And the
audit trail records a digest rather than the content, which is the same
no-shadow-store discipline the rest of Beacon follows.

Note what this source deliberately does *not* do: discover sources. The author
declares them. That sidesteps the hardest part of the general problem — deciding
what a bare URL in prose refers to — and it matches how citation actually works:
a works-cited page is a declaration.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx

from beacon import legacy_names, netpolicy
from beacon.private_files import make_dirs, open_private
from beacon.groundtruth.courtlistener import (
    GroundTruthSource,
    GroundTruthUnavailable,
    Resolution,
)
from beacon.schema import Authority, SourceKind, supports_attribution
from beacon.textutil import to_plain_text

SOURCE_NAME = "document-corpus"

_WIKILINK_RE = re.compile(r"^\[\[([^\]]+)\]\]$")
#: Manifest entries carry a trailing gloss: "https://… (Zorvel on Brieflark)".
_TRAILING_GLOSS_RE = re.compile(r"\s+(?P<gloss>\(.*\))\s*$")

_SOURCE_KINDS_BY_VALUE = {kind.value: kind for kind in SourceKind}


def _source_kind_from_gloss(gloss: str | None) -> SourceKind | None:
    """Read the declared source kind out of a trailing parenthetical gloss.

    The gloss holds `;`-separated items; one of them may be `kind: <value>`.
    The key is case-insensitive and spaces around it and the value are
    ignored; the value must be exactly one of the `SourceKind` values. Anything
    else — no gloss, no kind item, an unrecognized value — yields `None`: an
    undeclared kind must be distinguishable from a misread one, and neither
    may invent a default.

    MORE THAN ONE `kind:` item yields `None` too, even when the values agree.
    A gloss that declares two kinds is ambiguous about which one governs, and
    taking the first one silently read "article" when an `undiarized_asr` item
    followed it — failing OPEN on exactly the source that cannot carry an
    attribution. An item is a `kind:` item when its key, stripped and
    casefolded, is `kind`; its value plays no part in counting it. An item that
    is just `kind`, with no colon, therefore counts as a `kind:` item too, so
    `(kind: article; kind)` yields `None`.
    """
    if not gloss:
        return None
    inner = gloss.strip()
    if inner.startswith("(") and inner.endswith(")"):
        inner = inner[1:-1]
    values: list[str] = []
    for item in inner.split(";"):
        key, _, value = item.partition(":")
        if key.strip().casefold() == "kind":
            values.append(value)
    if len(values) != 1:
        return None
    return _SOURCE_KINDS_BY_VALUE.get(values[0].strip())


def _speaker_from_gloss(gloss: str | None) -> str | None:
    """Read the declared speaker out of a trailing parenthetical gloss.

    The grammar is `_source_kind_from_gloss`'s: `;`-separated items, and an
    item is a `speaker:` item when its key, stripped and casefolded, is
    `speaker`. The value is stripped and its inner whitespace collapsed to one
    space. It fails closed as kind does: no item, an empty value, or more than
    one `speaker:` item (even with equal values) yields `None`.
    """
    if not gloss:
        return None
    inner = gloss.strip()
    if inner.startswith("(") and inner.endswith(")"):
        inner = inner[1:-1]
    values: list[str] = []
    for item in inner.split(";"):
        key, _, value = item.partition(":")
        if key.strip().casefold() == "speaker":
            values.append(value)
    if len(values) != 1:
        return None
    speaker = " ".join(values[0].split())
    return speaker or None


@dataclass(slots=True)
class SourceRef:
    """A declared source, as written by the author."""

    raw: str
    kind: str  # "url" | "file" | "wikilink" | "prose"
    target: str
    source_kind: SourceKind | None = None
    speaker: str | None = None
    """Whose own words a `primary_text` source holds, from its gloss.

    For a `primary_text` source, add `speaker: <name>` to its gloss to say whose own words it holds. Without it, Beacon does not search that source for reported speech.

    It is read on any kind and used only by `primary_text`; on any other kind
    the reported-speech check ignores it and says so in a coverage note.
    """

    @property
    def is_retrievable(self) -> bool:
        return self.kind in {"url", "file", "wikilink"}

    @property
    def supports_attribution(self) -> bool:
        """Whether this source can carry an attribution at all."""
        return supports_attribution(self.source_kind)


@dataclass(slots=True)
class Snapshot:
    """Content-addressed capture of a source at a moment in time."""

    ref: str
    digest: str
    captured_at: str
    char_count: int
    title: str | None = None

    @property
    def short_digest(self) -> str:
        return self.digest.removeprefix("sha256:")[:12]


def parse_source_ref(raw: str) -> SourceRef:
    """Classify a declared source.

    Real manifests are messy — a URL with a parenthetical gloss, a repo-relative
    path, an Obsidian wikilink, or a bare prose description of something that was
    consulted but is not retrievable ("WebSearch syntheses on …"). Prose entries
    are recognised and reported as unverifiable rather than being forced into a
    fetch that would fail confusingly.
    """
    text = raw.strip()
    # Strip the gloss first. Manifest entries routinely append one —
    # "[[note]] (CiteLaw, researched 2026-05-23)" — and testing for a wikilink
    # before removing it silently demotes the entry to unverifiable prose.
    gloss = None
    if gloss_match := _TRAILING_GLOSS_RE.search(text):
        gloss = gloss_match.group("gloss")
    source_kind = _source_kind_from_gloss(gloss)
    speaker = _speaker_from_gloss(gloss)
    stripped = _TRAILING_GLOSS_RE.sub("", text).strip()

    if match := _WIKILINK_RE.match(stripped):
        return SourceRef(
            raw=raw, kind="wikilink", target=match.group(1).strip(),
            source_kind=source_kind, speaker=speaker,
        )

    if stripped.startswith(("http://", "https://")):
        return SourceRef(raw=raw, kind="url", target=stripped, source_kind=source_kind, speaker=speaker)
    # A path-looking token with a file extension, e.g. raw/ediscovery/note.md, or with
    # Windows separators, raw\ediscovery\note.md
    if re.match(r"^[\w./\\~-]+\.\w{1,5}$", stripped) and ("/" in stripped or "\\" in stripped):
        return SourceRef(raw=raw, kind="file", target=stripped, source_kind=source_kind, speaker=speaker)
    # An absolute or relative path: POSIX (/, ./, ~/) and Windows (a drive letter, a colon
    # and a slash or backslash; .\; and a UNC path \\server\share\).
    if stripped.startswith(("/", "./", "~/", ".\\")) or _WINDOWS_PATH_RE.match(stripped):
        return SourceRef(raw=raw, kind="file", target=stripped, source_kind=source_kind, speaker=speaker)
    return SourceRef(raw=raw, kind="prose", target=stripped, source_kind=source_kind, speaker=speaker)


#: A Windows drive path (a letter, a colon, then \ or /) or a UNC path (\\server\share\),
#: read as a file entry.
_WINDOWS_PATH_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\[^\\/]+\\[^\\/]+\\)")


class DocumentCorpusSource(GroundTruthSource):
    """Resolves declared sources and snapshots them.

    `search_roots` are directories searched for file and wikilink targets — a
    knowledge base, a repo, a notes vault. `snapshot_dir` holds the captures;
    like the opinion cache it stores retrieved public content, never the author's
    draft.
    """

    name = SOURCE_NAME

    def __init__(
        self,
        *,
        search_roots: list[str | Path] | None = None,
        snapshot_dir: str | os.PathLike[str] | None = None,
        client: httpx.AsyncClient | None = None,
        allow_network: bool = True,
        timeout: float = 20.0,
    ) -> None:
        self._roots = [Path(r).expanduser() for r in (search_roots or [])]
        self._snapshots = Path(
            snapshot_dir
            or os.environ.get("BEACON_SNAPSHOT_DIR", str(legacy_names.snapshot_dir()))
        ).expanduser()
        self._client = client
        self._owns_client = client is None
        self._allow_network = allow_network
        self._timeout = timeout
        self._index: dict[str, Path] | None = None

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> DocumentCorpusSource:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    def _get_client(self) -> httpx.AsyncClient:
        # Checked on every request, before a client is built or a byte is sent.
        if not netpolicy.network_enabled():
            raise GroundTruthUnavailable(netpolicy.DOCUMENT_NETWORK_OFF)
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                follow_redirects=True,
                headers={"User-Agent": netpolicy.user_agent()},
            )
        return self._client

    # --- snapshot storage ---

    def _snapshot_path(self, ref: SourceRef) -> Path:
        key = hashlib.sha256(ref.target.encode("utf-8")).hexdigest()[:24]
        return self._snapshots / f"{key}.json"

    def load_snapshot(self, ref: SourceRef) -> tuple[Snapshot, str] | None:
        path = self._snapshot_path(ref)
        if not path.exists():
            return None
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        meta = record.get("snapshot") or {}
        return (
            Snapshot(
                ref=meta.get("ref", ref.target),
                digest=meta.get("digest", ""),
                captured_at=meta.get("captured_at", ""),
                char_count=meta.get("char_count", 0),
                title=meta.get("title"),
            ),
            record.get("text", ""),
        )

    def save_snapshot(self, ref: SourceRef, text: str, title: str | None) -> Snapshot:
        snapshot = Snapshot(
            ref=ref.target,
            digest="sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest(),
            captured_at=datetime.now(UTC).isoformat(),
            char_count=len(text),
            title=title,
        )
        path = self._snapshot_path(ref)
        try:
            make_dirs(path.parent)
            body = (
                json.dumps(
                    {
                        "snapshot": {
                            "ref": snapshot.ref,
                            "digest": snapshot.digest,
                            "captured_at": snapshot.captured_at,
                            "char_count": snapshot.char_count,
                            "title": snapshot.title,
                        },
                        "text": text,
                    }
                )
            )
            with open_private(path, "w", encoding="utf-8") as fh:
                fh.write(body)
        except OSError:
            pass  # an unwritable cache must not fail a verification
        return snapshot

    # --- retrieval ---

    def _stem_index(self) -> dict[str, Path]:
        """Map note stem -> path, built once per root.

        Wikilinks resolve by stem, which naively means globbing the tree on every
        lookup. Over a network-mounted vault that is slow enough to look like a
        hang — a manifest with a handful of wikilinks walked the whole share
        repeatedly. The index is built once and reused.
        """
        if self._index is not None:
            return self._index
        index: dict[str, Path] = {}
        for root in self._roots:
            if not root.exists():
                continue
            for path in root.rglob("*.md"):
                index.setdefault(path.stem, path)
        self._index = index
        return index

    def _resolve_local(self, ref: SourceRef) -> Path | None:
        target = Path(ref.target).expanduser()
        if ref.kind == "file":
            if target.is_absolute() and target.exists():
                return target
            for root in self._roots:
                candidate = root / ref.target
                if candidate.exists():
                    return candidate
            return None

        # wikilink — "[[note|alias]]" and "[[note#section]]" both key on the stem
        stem = ref.target.split("|")[0].split("#")[0].strip()
        for root in self._roots:
            direct = root / f"{stem}.md"
            if direct.exists():
                return direct
        return self._stem_index().get(stem)

    async def _fetch_url(self, ref: SourceRef) -> tuple[str, str | None]:
        if not self._allow_network:
            raise GroundTruthUnavailable(
                f"network retrieval disabled; {ref.target} has no local snapshot"
            )
        try:
            response = await self._get_client().get(ref.target)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise GroundTruthUnavailable(
                f"could not retrieve {ref.target}: {type(exc).__name__}: {exc}"
            ) from exc
        body = response.text
        title = None
        if match := re.search(r"<title[^>]*>(.*?)</title>", body, re.S | re.I):
            title = to_plain_text(match.group(1))[:200] or None
        return to_plain_text(body), title

    async def resolve(self, citation: str, *, need_text: bool = False) -> Resolution:
        """Resolve a declared source, preferring an existing snapshot.

        Snapshots are preferred deliberately: verification should compare against
        what was cited, not against what the page happens to say at verification
        time. Use `refresh` to look for drift.
        """
        ref = parse_source_ref(citation)

        if not ref.is_retrievable:
            return Resolution(
                found=False,
                not_applicable=True,
                unavailable_reason=(
                    f"{ref.raw!r} is a descriptive source entry, not a retrievable "
                    "reference. It cannot be verified automatically; a reader must "
                    "take it on the author's word."
                ),
            )

        if cached := self.load_snapshot(ref):
            snapshot, text = cached
            return Resolution(
                found=True,
                authority=self._authority(ref, snapshot),
                full_text=text if need_text else None,
            )

        local = self._resolve_local(ref)
        if local is not None:
            try:
                raw = local.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                return Resolution(
                    found=False,
                    unavailable_reason=f"could not read {local}: {exc}",
                )
            text = to_plain_text(raw)
            snapshot = self.save_snapshot(ref, text, title=local.name)
            return Resolution(
                found=True,
                authority=self._authority(ref, snapshot),
                full_text=text if need_text else None,
            )

        if ref.kind == "url":
            try:
                text, title = await self._fetch_url(ref)
            except GroundTruthUnavailable as exc:
                return Resolution(found=False, unavailable_reason=str(exc))
            snapshot = self.save_snapshot(ref, text, title)
            return Resolution(
                found=True,
                authority=self._authority(ref, snapshot),
                full_text=text if need_text else None,
            )

        return Resolution(
            found=False,
            unavailable_reason=(
                f"{ref.target!r} was not found in any configured source root "
                f"({len(self._roots)} searched)."
            ),
        )

    async def check_drift(self, citation: str) -> tuple[bool, str]:
        """Compare the live source against its snapshot.

        Returns (drifted, explanation). A source with no snapshot has nothing to
        compare against and is reported as such rather than as unchanged.
        """
        ref = parse_source_ref(citation)
        cached = self.load_snapshot(ref)
        if cached is None:
            return False, "no snapshot on record; nothing to compare against"
        snapshot, _ = cached

        if ref.kind == "url":
            try:
                text, _ = await self._fetch_url(ref)
            except GroundTruthUnavailable as exc:
                return False, f"could not re-retrieve to compare: {exc}"
        else:
            local = self._resolve_local(ref)
            if local is None:
                return True, (
                    f"the source is no longer present at {ref.target!r}; it was "
                    f"captured on {snapshot.captured_at}"
                )
            text = to_plain_text(local.read_text(encoding="utf-8", errors="replace"))

        current = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
        if current == snapshot.digest:
            return False, f"unchanged since {snapshot.captured_at} ({snapshot.short_digest})"
        return True, (
            f"the source has changed since it was cited on {snapshot.captured_at}: "
            f"snapshot {snapshot.short_digest} is now "
            f"{current.removeprefix('sha256:')[:12]} "
            f"({snapshot.char_count:,} chars then, {len(text):,} now). Claims "
            "verified against the snapshot may no longer reflect the live source."
        )

    def _authority(self, ref: SourceRef, snapshot: Snapshot) -> Authority:
        return Authority(
            citation=ref.target,
            case_name=snapshot.title,
            source_uri=ref.target if ref.kind == "url" else None,
            retrieved_from=SOURCE_NAME,
        )


def parse_manifest(markdown: str) -> list[SourceRef]:
    """Extract a declared source list from YAML frontmatter.

    Reads the `sources:` block of a knowledge-base note. Entries are returned in
    document order, classified but not yet retrieved.
    """
    if not markdown.startswith("---"):
        return []
    end = markdown.find("\n---", 3)
    if end == -1:
        return []
    front = markdown[3:end]

    refs: list[SourceRef] = []
    in_sources = False
    for line in front.splitlines():
        if re.match(r"^sources:\s*$", line):
            in_sources = True
            continue
        if in_sources:
            if re.match(r"^\S", line):  # next top-level key
                break
            if match := re.match(r"^\s*-\s*(.+?)\s*$", line):
                value = match.group(1).strip().strip('"').strip("'")
                if value:
                    refs.append(parse_source_ref(value))
    return refs
