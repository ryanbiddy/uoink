# Prompt for a podcast recap

Connect the Uoink MCP server through stdio with the command `uoink mcp`. For a JSON configuration, add this entry.

```json
{"mcpServers":{"uoink":{"command":"uoink","args":["mcp"]}}}
```

Paste the following request into an agent with shell access to the cookbook.

```text
Make a spoken recap of my last saved podcast. Use list_recent_uoinks(limit=100) in save order and get_evidence_card(slug=...) to find the newest item with platform podcast or source_type episode. If those results contain no podcast, page through uoink cues --limit 200 with --offset and choose the podcast with the latest captured_at.

Keep the title and video_id. Read uoink cues ITEM_ID --limit 5000, following data.page.next_offset. If the episode has no timed transcript or source URL, tell me which is missing.

Run python cookbook/openrouter/02_cited_recap.py --item ITEM_ID from the checkout. Use the OpenRouter key already in the environment. Check recap.md against the original cues. Confirm the time and wording of each claim you cite. Flag any line you cannot support, including any dropped by the recipe. Report the episode, the Markdown, script and MP3 files, and the chat and speech costs for this run. Label missing costs as unknown.
```
