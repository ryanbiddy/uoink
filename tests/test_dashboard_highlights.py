"""Only the generated contact sheet and its public seek targets reach Reader."""
import json

import pytest

from tests.test_media_detail_boundaries import item


def test_reader_exposes_sheet_timestamps_with_a_fixed_leaf(item):
    path, _, request = item
    path.write_text(json.dumps({
        "detail": "full", "original_language": True, "caption_language": "es",
        "contact_sheet": "highlights.jpg",
        "highlight_frames": [{"seconds": 12.25, "reason": "chapter", "internal": "x"},
                             {"seconds": 35, "reason": "replay"},
                             {"seconds": True, "reason": "opening"}, None,
                             {"seconds": 90, "reason": "untrusted"},
                             {"seconds": -1, "reason": "replay"}],
    }), encoding="utf-8")
    status, data = request()
    assert status == 200
    info = data["details"]
    assert info["detail"] == "full" and info["original_language"] is True and info["caption_language"] == "es"
    assert info["contact_sheet"] == "highlights.jpg"
    assert info["highlight_frames"] == [{"seconds": 12.25, "reason": "chapter"},
                                         {"seconds": 35, "reason": "replay"}]


@pytest.mark.parametrize("name", ["else.jpg", "../highlights.jpg", "https://example.org/highlights.jpg", True])
def test_reader_omits_unrelated_images(item, name):
    path, _, request = item
    path.write_text(json.dumps({"contact_sheet": name, "highlight_frames": [{"reason":"opening","seconds":0}]}))
    status, data = request()
    assert status == 200
    assert "contact_sheet" not in data["details"]
    assert "highlight_frames" not in data["details"]
