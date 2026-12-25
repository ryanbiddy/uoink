# Corpus read contract v1

Uoink exposes a token-gated, read-only contract for the writing product and
other local corpus consumers. The version is present in both the URL and every
JSON envelope:

```json
{
  "ok": true,
  "contract": "uoink.corpus.read",
  "version": 1,
  "operation": "search",
  "data": {}
}
```

## Endpoints

| Method | Path | Result |
|---|---|---|
| GET | `/api/corpus/v1/search` | path-free item references plus paging state |
| GET | `/api/corpus/v1/items/<id>` | one item, Markdown content, attachment descriptors |
| GET | `/api/corpus/v1/facets` | corpus-wide counted facets and capture-date bounds |
| GET | `/api/corpus/v1/taste` | consolidated taste Markdown and explicit anchors |
| POST | `/api/corpus/v1/assemble` | ranked examples, audience questions, self-channel context, and taste anchors |
| GET | `/api/corpus/v1/items/<id>/attachments/<attachment-id>` | one contract-listed image |

All routes require `X-Uoink-Token`. Search accepts `q`, `channel`, `topic`,
`hook_type`, `platform`, `source_type`, `author`, `date_from`, `date_to`,
`limit`, and `offset`. `limit` is 1 through 200; dates are `YYYY-MM-DD`.
Unknown parameters return `invalid_request`.

Search also accepts `match=forgiving|strict` and
`mode=auto|keyword|semantic|hybrid`. An omitted mode uses forgiving keyword
search, so `page.total` counts all matches and offsets can reach every page.
Explicit `auto`, `semantic`, or `hybrid` can use the semantic candidate pool;
its total describes that pool. The default response keeps the exact v1 keys
used by Writer. Without `search_details=true`, search skips passage extraction.

Callers that need citation and mode details must send `search_details=true`.
That opt-in adds `search_mode`, `requested_mode`, and `fallback_reason` to search
data. Query results may also carry `source_id`, `passage_verified`,
`citation_reason`, `passage`, `passage_id`, `span`, and `timestamp_seconds`.
Browse requests without `q` omit citation fields, including with the opt-in.

The opt-in also adds `completeness` and `missing` to every search item,
browse results included. `completeness` is `complete`, `partial`, `empty` or
`unknown`. `missing` lists any of `transcript`, `body`, `thread` and `video`,
with no repeats. The provider sends both or neither, and a `complete` item
lists nothing missing. `unknown` with an empty list means the index can't
judge an older save, or that a video's captions may stop early. MCP and CLI searches report the same pair on every hit
without this parameter.

An item whose saved captions stop well before the video does, or leave a long
hole in it, is `unknown` and also carries `caption_coverage`: `state`
(`cut_short` in the first quarter, `ends_early` later, or `gap`),
`reach_seconds`, `covered_seconds`, `duration_seconds` and a `note`.
[Command line and agents](cli.md) has the exact limits. The key appears only with `search_details=true`.

`search_details=false` or an omitted parameter returns the original v1 shape,
the exact keys Writer validates. The default validator rejects all of these
extra fields. An opted-in consumer must validate with `search_details=True`.

Assembly accepts a JSON object with optional `format`, `topic`, `hook_target`,
`your_channel`, and `n_examples` fields. `n_examples` is an integer from 1
through 100. Unknown fields are rejected, including `workspace_id`: assembly
is a corpus query and cannot create or update workspace state. The result
contains the normalized filters, deterministically ranked item summaries,
audience questions, an optional self-channel snapshot, and optional taste
anchors.

## Boundary rules

- Responses never expose `corpus_path`, `sidecar_path`, the data root, or a
  token path.
- An item reference carries generic creator credit, source taxonomy, capture
  time, facets, and an optional preview descriptor.
- `get` returns Markdown as data. Missing corpus files produce
  `content.available: false`, so one stale path does not hide the item.
- Content reads are capped at 2 MiB and report the original byte count plus a
  `truncated` flag.
- Attachments are generic image descriptors (`kind`, `role`, media type,
  label, size, contract URL). A resolved file must remain inside that item's
  corpus folder.
- Assembly performs local SQLite and corpus-memory reads only. It does not
  persist a workspace, call a model, or make an outbound request.
- Provider output is exact-key validated. Unknown fields fail conformance
  instead of silently becoming public API.

## Errors

Contract handlers return the same envelope metadata with `ok: false`:

```json
{
  "ok": false,
  "contract": "uoink.corpus.read",
  "version": 1,
  "operation": "get",
  "error": {
    "code": "not_found",
    "message": "corpus item not found",
    "retryable": false
  }
}
```

Stable v1 codes are `invalid_request`, `not_found`, `unavailable`, and
`provider_nonconformant`. Authentication fails before contract dispatch and
keeps the helper's existing 403 response.

## Provider conformance

`corpus_contract.py` owns request validation, the provider protocol, envelopes,
and exact response validation. `corpus_provider.py` implements those reads over
Uoink's current SQLite index and corpus files. `corpus_intelligence.py` owns
assembly selection and ranking; the old `/workspace/assemble` route delegates
to that module and adds only its compatibility envelope and optional workspace
persistence.

The checked-in provider fixture is
`tests/fixtures/corpus_contract_v1/provider.json`. It carries its rewrite and
no-write check commands. Regenerate only after reviewing the contract change:

```powershell
python tests/regenerate_corpus_contract_v1_fixture.py
python tests/regenerate_corpus_contract_v1_fixture.py --check
```

The Generate tab is the first consumer. Its source list, counted topic, hook,
and channel facets, selected-source detail, script grounding, audience
questions, and critique brief now come through v1. The hidden Build workspace
surface retains `/workspace/assemble` during the extraction compatibility
window.
