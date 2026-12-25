# X capture evidence

New X post and extension Article captures save `metadata.x_capture` in their JSON sidecar and index metadata. Read it through `get_evidence_card`, `get_library_item`, or `uoink call get_evidence_card video_id=<id>`. CLI JSON retains the structured evidence; CLI `--text` shows capture limits. Existing captures are not rewritten.

Each entry in `x_capture.posts` includes:

| Field | Meaning |
|---|---|
| `text_completeness` | `complete`, `truncated`, or `unknown`, for this post's text only |
| `text_completeness_reason` | The response signal used to choose that state |
| `capture_provider` | Provider of the retained text: `syndication`, `X embed`, `FxTwitter`, `X page`, or `extension DOM` |
| `providers`, `provider_status` | Sources that supplied evidence and any failed supplement |
| `quote` | Quoted ID, author, URL, text, completeness, entities, metrics, and media; `null` when unavailable |
| `expanded_links`, `entities`, `raw_text` | Supplied URL expansions, mentions, hashtags, other entities, and FxTwitter facets |
| `media` | Photo URL and nullable alt text; video and GIF URLs, variants, and poster; supplied dimensions and format fields |
| `media_extra`, `attachments` | Other supplied media objects, polls, link cards, Articles, and community notes |
| `missing_parent` | Parent ID and the reason the walk stopped, or `null` |
| `engagement` | Likes, reposts, quotes, replies, views, and bookmarks. `null` means unavailable; the larger supplied count wins when providers disagree |
| `url_warnings` | Present when unsafe or malformed URL fields were omitted, or DOM images exceeded the capture limit |

The markdown includes quote text, links, media descriptors, and missing-data disclosures. Links expand from response entities or facets. A post read from X's embed has none, so its `t.co` links are looked up there, one hop each and never opened. Its `media` entries carry a type and no URL. The post route has no photo download step; `images` contains descriptors for sidecar persistence. This change adds no automatic media downloads.

For each shortened link, the longest supplied HTTP or HTTPS expansion wins. Media facets also contribute links. URL destinations are checked before saving and before Markdown rendering; other schemes, credentials, whitespace and controls are rejected. Rejected destinations leave a warning while the remaining text and media details are kept. Library reads check nested X evidence URLs too.

Longer `raw_text.text` can supply the post body. Polls, cards, Articles and community notes count as captured content even without a body, photo or quote, and their supplied text appears in Markdown. These ancestors do not stop the upward walk.

The walker visits the shared post and earlier posts by that author, with the existing 25-ancestor cap. With the FxTwitter switch on (3.20), one FxTwitter thread lookup for the shared post adds the author's own later posts (up to 100, each replying to the one before), fills earlier posts X did not serve within the time budget, and the save's scope says so (`later_posts_checked`). It never captures other people's replies or a full conversation. Embedded parents receive the same FxTwitter supplement as separately fetched ancestors. Missing parents, unknown authors, other-author boundaries, cycles, and the cap all leave a marker. A failed supplement retains the evidence already received.

Longer text wins when sources disagree. An equal FxTwitter text can confirm completeness. A shorter response can add entities and media without replacing the retained text. A syndication `note_tweet` marker or trailing ellipsis marks truncation; the reason field identifies the signal. Syndication text without a conclusive signal stays `unknown`. Extension Article DOM text also stays `unknown`, since the parser cannot prove that collapsed or unloaded content was captured. A complete text field does not certify that all quotes, media, or metrics were supplied.

Full evidence cards include `x_capture`. When a card's byte budget requires shortening, the card retains capture disclosures and marks `x_capture` in `truncation.fields`, with `details_omitted: true` and a pointer to the saved sidecar. Source revisions include the supplied capture evidence. The `corpus.read/1` fixed-key objects and source identity remain unchanged; no new key is added to that v1 contract.

The response mapping is original Python based on the published MIT-licensed [FxEmbed v2 schema](https://github.com/FxEmbed/FxEmbed/blob/d0c0f6923752bba00c19a81686e0efab867bb47a/packages/atmosphere/src/types/api-schemas.ts) and [react-tweet response types](https://github.com/vercel/react-tweet/blob/cb5070e392fe707f43cdcfcddbd9e3972142eb43/packages/react-tweet/src/api/types/tweet.ts). No project code or new dependency was imported. `tests/fixtures/x_capture_evidence.json` contains synthetic saved responses derived from those schemas and the existing long-post fixture. Tests never request live provider responses.
