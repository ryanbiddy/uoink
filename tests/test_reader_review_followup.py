"""A layout ancestor does not make a sibling promotion into article prose."""
import pytest
import article_extractor
from test_reader_layout_wrappers import BODY


@pytest.mark.parametrize("kind", ["promo", "banner"])
def test_layout_wrapper_drops_long_promotion_next_to_main(kind):
    promotion = "Subscribe for weekly offers and unrelated promotions. " * 8
    html = (f'<html><head><title>Harbor</title></head><body><div class="flex-wrap-footer">'
            f'<p class="{kind}">{promotion}</p><main id="content"><p>{BODY}</p></main>'
            '</div></body></html>')
    result = article_extractor.extract(html, "https://example.test/harbor")
    assert result["ok"] and BODY in result["markdown"]
    assert "unrelated promotions" not in result["markdown"]
