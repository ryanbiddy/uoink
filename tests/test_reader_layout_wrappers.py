"""Layout class names must not hide the main landmark's article."""
import pytest

import article_extractor


BODY = (
    "The harbor team measured the water every morning, recorded the changing tide, "
    "and compared each reading with the previous week. The measurements showed "
    "that the new marker remained accurate even after several days of strong wind. "
    "Visitors can use the marked path to reach the observation platform, where "
    "the complete table explains how the readings were collected."
)


@pytest.mark.parametrize("wrapper", ["flex-wrap-footer", "layout__2-sidebars-inline reference-layout"])
def test_layout_wrapper_keeps_main_and_removes_surrounding_chrome(wrapper):
    html = f'''<html><head><title>Harbor measurements</title></head><body>
      <div class="{wrapper}">
        <nav><p>Navigation should never be saved.</p></nav>
        <main id="content"><h1>Harbor measurements</h1><p>{BODY}</p></main>
        <aside><p>Sidebar advertisements should never be saved.</p></aside>
        <footer><p>Footer subscription links should never be saved.</p></footer>
      </div></body></html>'''
    result = article_extractor.extract(html, "https://example.test/harbor")
    assert result["ok"], result
    assert BODY in result["markdown"]
    assert "should never be saved" not in result["markdown"]


def test_main_role_inside_layout_wrapper_is_content():
    html = f'''<html><head><title>Harbor measurements</title></head><body>
      <div class="footer-layout"><section role="main"><p>{BODY}</p></section></div>
      </body></html>'''
    result = article_extractor.extract(html, "https://example.test/harbor")
    assert result["ok"] and BODY in result["markdown"]


@pytest.mark.parametrize("container", [
    '<footer>{}</footer>',
    '<aside>{}</aside>',
    '<div role="navigation">{}</div>',
    '<div hidden>{}</div>',
    '<div aria-hidden="true">{}</div>',
    '<div style="display:none">{}</div>',
    '<div class="footer"><div hidden>{}</div></div>',
])
def test_main_landmark_does_not_override_hidden_or_semantic_chrome(container):
    main = f'<main><p>{BODY}</p></main>'
    html = '<html><head><title>Harbor measurements</title></head><body>' + container.format(main) + '</body></html>'
    result = article_extractor.extract(html, "https://example.test/harbor")
    assert result["ok"] is False
    assert BODY not in result["markdown"]
