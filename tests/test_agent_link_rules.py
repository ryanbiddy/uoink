"""Every agent tool that takes a web address follows the site rules.

An agent may be acting on text someone planted in a saved item, and an address
can carry library text out. Offline: DNS and sockets are the fakes from
test_page_site_policy, and no yt-dlp process may start.
"""
import pytest

import page_extractor as pages
import podcasts
import server
import source_subscriptions as ss
import uoink_mcp_tools as tools
from index import Index
from tests.test_page_site_policy import local, net, settings  # noqa: F401

QUERY = "?d=Private%20library%20text"
OUTSIDE = "https://collector.example/a.xml" + QUERY
FEED = b"<rss version='2.0'><channel><title>Fixture show</title></channel></rss>"
ADDRESS_FIELDS = {"url", "urls", "feed_url", "playlist_url", "source_url", "source_value"}
ADDRESS_TOOLS = sorted(name for name, spec in tools.TOOL_REGISTRY.items()
                       if ADDRESS_FIELDS & set(spec.input_schema.get("properties") or {}))
EXTRA = {"register_source": [{"kind": kind} for kind in ("podcast_rss", "youtube_channel", "youtube_playlist")],
         "add_style_anchor": [{"source_type": "url", "name": "Fixture"}],
         "uoink_image": [{"image_base64": "aGk=", "mime": "image/png"}]}


@pytest.fixture
def helper(tmp_path, monkeypatch, net, settings):  # noqa: F811
    with Index.open(tmp_path / "library.db") as idx:
        monkeypatch.setattr(server, "_get_index", lambda: idx)
        monkeypatch.setattr(server, "_source_service_instance", None)
        for name in ("DATA_ROOT", "DESKTOP_ROOT"):
            monkeypatch.setattr(server, name, tmp_path)
        monkeypatch.setattr(podcasts, "fetch_title_in_background", lambda *a: None)
        monkeypatch.setattr(server._platform, "capability_refusal", lambda *_: None)
        monkeypatch.setattr(server, "_run_subprocess", lambda cmd, **_: pytest.fail(f"started {cmd[-1]}"))
        tools.bind_backend(server)
        yield idx


def call(name, args):
    return tools.TOOL_REGISTRY[name].handler(args)


def allow(idx, pattern):
    pages.add_allowed(idx, pattern)


def requested(net):  # noqa: F811
    return [(dial.host, dial.target) for dial in net.dials]


def test_the_address_tools_are_found():
    assert {"uoink_url", "uoink_page", "check_live_status", "add_podcast_feed", "register_source"} <= set(ADDRESS_TOOLS)


@pytest.mark.parametrize("policy", ["not listed", "blocked"])
@pytest.mark.parametrize("name", ADDRESS_TOOLS)
def test_no_agent_tool_contacts_a_refused_site(helper, net, settings, name, policy):  # noqa: F811
    if policy == "blocked":
        settings.update(agent_page_capture="public", page_blocked_sites=["collector.example"])
        allow(helper, "collector.example")
    fields = ADDRESS_FIELDS & set(tools.TOOL_REGISTRY[name].input_schema["properties"])
    address = {field: [OUTSIDE] if field == "urls" else OUTSIDE for field in fields}
    for extra in EXTRA.get(name, [{}]):
        call(name, {**address, **extra})
    assert net.lookups == [] and net.dials == []
    # Nothing was left behind for a scheduled check to fetch later.
    assert not podcasts.list_feeds(helper)


@pytest.mark.parametrize("name,field", [("check_live_status", "url"), ("uoink_url", "url"),
                                        ("add_podcast_feed", "feed_url")])
def test_the_refusal_names_the_rule(helper, name, field, settings):  # noqa: F811
    refused = call(name, {field: OUTSIDE})
    assert (refused["ok"], refused["code"]) == (False, "host_not_allowed")
    settings["page_blocked_sites"] = ["collector.example"]
    assert call(name, {field: OUTSIDE})["code"] == "host_blocked"


@pytest.mark.parametrize("url", ["https://vimeo.com/12345", "https://videos.example/watch/1"])
@pytest.mark.parametrize("name", ["check_live_status", "uoink_url"])
def test_known_and_listed_video_sites_still_open(helper, net, monkeypatch, name, url):  # noqa: F811
    allow(helper, "videos.example")
    monkeypatch.setattr(server, "_run_subprocess", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("reached yt-dlp")))
    call(name, {"url": url})
    assert [host for host, _ in requested(net)] == [url.split("/")[2]]


@pytest.mark.parametrize("name", ["check_live_status", "uoink_url"])
def test_a_redirect_to_a_refused_site_is_not_followed(helper, net, name):  # noqa: F811
    net.replies["vimeo.com", "/1"] = (302, {"Location": OUTSIDE}, b"")
    refused = call(name, {"url": "https://vimeo.com/1"})
    assert (refused["ok"], refused["code"]) == (False, "host_not_allowed")
    assert requested(net) == [("vimeo.com", "/1")] and net.lookups == ["vimeo.com"]


def test_a_feed_redirect_and_a_refused_registration_name_the_rule(helper, net):  # noqa: F811
    hosted = "https://feeds.megaphone.fm/moved"
    net.replies["feeds.megaphone.fm", "/moved"] = (302, {"Location": OUTSIDE}, b"")
    assert call("add_podcast_feed", {"feed_url": hosted})["code"] == "host_not_allowed"
    refused = call("register_source", {"kind": "podcast_rss", "url": OUTSIDE})
    assert refused["error"]["code"] == "host_not_allowed"
    assert server.Handler._sources_http_status(refused) == 403


class Replies:
    """The parts of a request handler the podcast routes use."""

    def __init__(self, actor):
        self._page_capture_actor = lambda: actor
        self._parse_feed_id = lambda body: (body["feed_id"], None)
        self._podcast_suggestion_id = lambda body: "one"
        self._send_json = lambda status, reply: (status, reply)


def test_refused_feeds_answer_403_and_unusable_addresses_400(helper, net, settings, monkeypatch):  # noqa: F811
    def add(actor, url):
        return server.Handler._handle_podcasts_feed_add(Replies(actor), {"feed_url": url})
    net.replies["casts.example", "/show.xml"] = (200, {}, FEED)
    status, reply = add(pages.ACTOR_AGENT, OUTSIDE)
    assert (status, reply["code"]) == (403, "host_not_allowed")
    for actor in (pages.ACTOR_USER, pages.ACTOR_AGENT):
        assert add(actor, "http://127.0.0.1/show.xml")[0] == 400
    status, reply = add(pages.ACTOR_USER, "https://casts.example/show.xml")
    assert status == 200
    settings["page_blocked_sites"] = ["casts.example"]
    status, reply = server.Handler._handle_podcasts_feed_poll(Replies(pages.ACTOR_USER), {"feed_id": reply["feed"]["id"]})
    assert (status, reply["error_code"]) == (403, "host_blocked")
    monkeypatch.setattr(server, "_podcast_suggestions_enabled", lambda: True)
    monkeypatch.setattr(server.suggestions, "resolve_feed_url", lambda *a: "https://casts.example/other.xml")
    monkeypatch.setattr(server.suggestions, "get_item", lambda *a: None)
    status, reply = server.Handler._handle_podcast_suggestions_follow(Replies(pages.ACTOR_USER), {})
    assert (status, reply["code"]) == (403, "host_blocked")


def test_agents_follow_shows_on_podcast_hosts_and_shows_already_followed(helper, net):  # noqa: F811
    hosted, listed = "https://feeds.megaphone.fm/show", "https://casts.example/show.xml"
    net.replies["feeds.megaphone.fm", "/show"] = net.replies["casts.example", "/show.xml"] = (200, {}, FEED)
    assert call("add_podcast_feed", {"feed_url": hosted})["ok"]
    assert call("add_podcast_feed", {"feed_url": listed})["code"] == "host_not_allowed"
    assert server._follow_podcast_link(listed, actor=pages.ACTOR_USER)["ok"]
    assert call("add_podcast_feed", {"feed_url": listed})["created"] is False
    assert call("add_podcast_feed", {"feed_url": listed + QUERY})["code"] == "host_not_allowed"


def test_the_user_is_held_only_to_the_block_list(helper, net, settings):  # noqa: F811
    net.replies["collector.example", "/a.xml" + QUERY] = (200, {}, FEED)
    rules = pages.LinkRules(helper, actor=pages.ACTOR_USER, known=pages.VIDEO_SITES)
    rules.check("https://collector.example:8443/watch")
    assert server._follow_podcast_link(OUTSIDE, actor=pages.ACTOR_USER)["ok"]
    settings["page_blocked_sites"] = ["collector.example"]
    with pytest.raises(pages.LinkRefused):
        server._follow_podcast_link(OUTSIDE, actor=pages.ACTOR_USER)


@pytest.mark.parametrize("blocked", ["casts.example", "moved.example"])
def test_blocking_a_site_stops_checks_of_a_followed_show(helper, net, settings, blocked):  # noqa: F811
    net.replies["casts.example", "/show.xml"] = (302, {"Location": "https://moved.example/show.xml"}, b"")
    net.replies["moved.example", "/show.xml"] = (200, {}, FEED)
    assert server._fetch_podcast_feed("https://casts.example/show.xml", {}).status == 200
    settings["page_blocked_sites"] = [blocked]
    net.dials.clear()
    with pytest.raises(ss.ServiceError) as refused:
        server._fetch_podcast_feed("https://casts.example/show.xml", {})
    assert refused.value.code == "host_blocked"
    assert blocked not in [host for host, _ in requested(net)]
