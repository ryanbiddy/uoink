---
name: uoink-cited-recap
description: Make a spoken, timestamp-cited recap of the latest saved podcast in a Uoink library using the OpenRouter cookbook.
---

# Recap the latest saved podcast

1. Call `list_recent_uoinks(limit=100)`. Inspect the newest slug first with `get_evidence_card(slug=...)`. Choose the first card with `platform: podcast` or `source_type: episode`. Keep its title, `video_id` and `yoinked_at`. If none appears, page through `uoink cues --limit 200 --offset N` using `data.page.next_offset` and compare podcast items by `captured_at`. Feed publication order can differ from save order.
2. Read `uoink cues ITEM_ID --limit 5000`. Follow `data.page.next_offset` with `--offset`. Check that this item has timed cues and a source URL. If the transcript is empty, report that for this episode.
3. From the checkout, run `python cookbook/openrouter/02_cited_recap.py --item ITEM_ID`. It sends the episode cues to the writer, checks the returned times and sends the surviving lines to speech. Use the terminal's `OPENROUTER_API_KEY`. Keep the value out of output.
4. Read `out/02/recap.md` beside the recipe and compare each claim with the cue at its cited start. A matching clock alone verifies only the time. Flag any unsupported wording and identify the affected line before presenting the audio as checked.
5. Return the episode title and links to `recap.md`, `script.txt` and `recap.mp3`. Report the chat and speech costs printed for this run. Give a total only if both are known. Mention any lines dropped by the verifier.
