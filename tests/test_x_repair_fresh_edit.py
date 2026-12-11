"""A pending repair cannot undo a newer complete edit while repairing a quote."""
import copy
import json
from pathlib import Path

import pytest

from uoink_core import x_evidence
import x_text_repair


def post(identity, text):
    return x_evidence.shape({"id_str": identity, "text": text,
                             "user": {"screen_name": "harbor", "name": "Harbor"},
                             "entities": {"urls": []}})


def save(tmp_path, saved):
    sidecar, corpus = tmp_path / "item.json", tmp_path / "item.md"
    meta = {"x_capture": {"posts": [saved]}}
    sidecar.write_text(json.dumps({"metadata": meta}), encoding="utf-8")
    text = saved["text"] + "\n\nText: complete. Provider: X.\n"
    if saved.get("quote"):
        text += "\n" + saved["quote"]["text"] + "\n"
    corpus.write_text(text, encoding="utf-8")
    return {"video_id": "x_thread_123", "corpus_path": str(corpus), "sidecar_path": str(sidecar),
            "metadata_json": json.dumps(meta)}


@pytest.mark.parametrize("target", ["main", "quote"])
def test_repair_journal_preserves_new_short_complete_edit(tmp_path, target):
    old = post("123", "Ok, the old announcement that was replaced.")
    fresh = post("123", "Ok")
    if target == "quote":
        old_quote, fresh_quote = old, fresh
        old = post("456", "The main post has its own complete text.")
        old["quote"] = old_quote
        fresh = copy.deepcopy(old)
        fresh["quote"] = fresh_quote
    row = save(tmp_path, fresh)
    before = {name: Path(row[name]).read_bytes() for name in ("corpus_path", "sidecar_path")}
    record = {"text": old["text"], "evidence": old, "quote_complete": True}
    with pytest.raises(x_text_repair.RewriteSkipped) as error:
        x_text_repair.rewrite_thread(row, {fresh["id"]: record})
    assert error.value.outcome == "already_full"
    assert before == {name: Path(row[name]).read_bytes() for name in before}


def test_repair_of_quote_does_not_restore_stale_main_body(tmp_path):
    fresh = post("123", "Ok")
    fresh["quote"] = post("456", "The quoted plan starts with new signs")
    fresh["quote"]["text_completeness"] = "truncated"
    old = copy.deepcopy(fresh)
    old["text"] = "Ok, the old announcement that was replaced."
    old["quote"]["text"] += ". More routes follow."
    old["quote"]["text_completeness"] = "complete"
    row = save(tmp_path, fresh)
    result = x_text_repair.rewrite_thread(row, {"123": {"text": old["text"], "evidence": old, "quote_complete": True}})
    assert result["outcome"] == "fixed"
    saved = json.loads(Path(row["sidecar_path"]).read_text())["metadata"]["x_capture"]["posts"][0]
    assert saved["text"] == "Ok"
    assert saved["quote"]["text"] == old["quote"]["text"]
    corpus = Path(row["corpus_path"]).read_text(encoding="utf-8")
    assert "old announcement" not in corpus and "More routes follow." in corpus


def test_explicitly_truncated_short_text_can_still_be_repaired(tmp_path):
    fresh = post("123", "Ok")
    fresh["text_completeness"] = "truncated"
    complete = post("123", "Ok, the complete text of this post.")
    row = save(tmp_path, fresh)
    result = x_text_repair.rewrite_thread(row, {"123": {"text": complete["text"], "evidence": complete}})
    assert result["outcome"] == "fixed"
    assert complete["text"] in Path(row["corpus_path"]).read_text(encoding="utf-8")
