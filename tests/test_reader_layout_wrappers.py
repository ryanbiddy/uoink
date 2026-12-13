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


@pytest.mark.parametrize("outer,inner", [
    ("toc-main-content", "toc-main-content-2-column-section"),
    ("toc_article_body", "toc_article_body_full"),
])
def test_article_column_beside_a_table_of_contents(outer, inner):
    # A real layout under <main> names both columns after its contents panel.
    # The wrong choice can look successful when a linked event teaser survives.
    html = f"""<html><title>Harbor measurements</title><main><article>
      <div class="entry-content">
        <div class="{outer}">
          <div class="toc"><p>Jump to section. {BODY}</p></div>
          <div class="toc-items"><p>Navigation only. {BODY}</p></div>
          <div class="{inner}">
            <h2>Measurements</h2><p>{BODY}</p><p>Last observation. {BODY}</p>
            <div class="toc-main-content promo"><p>Paid promotion. {BODY}</p></div>
            <nav><p>Do not keep this panel. {BODY}</p></nav>
          </div>
        </div>
      </div>
      <div><a href="/event"><p>Sign up for our summer event.</p></a></div>
    </article></main></html>"""
    result = article_extractor.extract(html, "https://example.test/tides")
    assert result["ok"], result
    text = result["markdown"]
    assert "Measurements" in text and "Last observation" in text
    assert text.count(BODY) == 2
    assert all(n not in text for n in ("Jump to section", "Navigation only", "Paid promotion",
                                       "Do not keep", "summer event"))


@pytest.mark.parametrize("hint", ["toc", "mw-toc", "toc-list", "toc main-content", "toc-main-content sidebar", "toc-main-content toc"])
def test_toc_layout_exception_keeps_actual_navigation_excluded(hint):
    html = f"""<main><article><p>{BODY}</p>
      <div class="{hint}"><p>Table of contents. {BODY}</p></div>
      <div class="toc-main-content" hidden><p>Hidden column. {BODY}</p></div>
    </article></main>"""
    result = article_extractor.extract(html, "https://example.test/tides")
    assert result["ok"]
    assert result["markdown"].count(BODY) == 1
    assert "Table of contents" not in result["markdown"]
    assert "Hidden column" not in result["markdown"]


def test_inline_media_keeps_the_caption_but_drops_the_player_prompt():
    html = f"""<main><p>{BODY}</p><figure><video>
      <p class="vjs-no-js">Please enable JavaScript to see this player.</p>
      </video><figcaption>The shoreline at low tide.</figcaption></figure>
      <p>Final reading. {BODY}</p></main>"""
    result = article_extractor.extract(html, "https://example.test/tides")
    assert result["ok"]
    assert "The shoreline at low tide" in result["markdown"]
    assert "Final reading" in result["markdown"]
    assert "enable JavaScript" not in result["markdown"]
