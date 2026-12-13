"""Metadata stays separate from scrape waits and respects research cancellation."""
import pytest

import capture_queue
import research
import server
import uoink_cli as cli
import youtube_metadata
from test_youtube_metadata import google, video, VIDEO


@pytest.mark.parametrize('reason,delay', [('rate_limited', 300), ('bot_check', 1800), ('rate_limited', .85)])
def test_api_video_runs_but_channel_listing_respects_real_pacer(google, tmp_path, monkeypatch, reason, delay):
    replies, calls = google
    replies.extend([(200, {'items': [video()]}), (200, {'items': []})])
    pacer = capture_queue.YoutubePacer(tmp_path, clock=lambda: 1000.)
    with pacer.state(write=True) as state:
        state.update(until=1000. + delay, reason=reason)
    monkeypatch.setattr(server, '_get_youtube_pacer', lambda: pacer)
    monkeypatch.setattr(cli, '_helper_youtube_pause', lambda _: None)
    monkeypatch.setattr(cli, '_youtube_lookup', lambda *a: pytest.fail('scrape started during cooldown'))
    result = cli.check_links(['https://www.youtube.com/@fixture', 'https://youtu.be/' + VIDEO],
                             max_lookups=1, load_backend=lambda: server)
    listing, item = result['results']
    assert listing['code'] == reason
    assert listing['retry_after_seconds'] == (1 if delay < 1 else delay)
    assert item['alive'] and item['metadata_source'] == 'youtube_data_api'
    assert result['summary']['youtube_lookups'] == 1 and len(calls) == 2


def test_research_cancelled_by_final_search_does_not_start_enrichment(tmp_path):
    cancelled = False
    def search(query, limit):
        nonlocal cancelled
        cancelled = True
        return {'entries': [{'id': VIDEO, 'title': 'Tides'}]}
    run = research.create_run(tmp_path, {'question': 'Tides', 'source_kinds': ['youtube']})
    result = research.collect(run, ['tides'], fetchers={'youtube': search,
        'youtube_metadata_client': lambda: pytest.fail('metadata began after cancellation')},
        consented_kinds=['youtube'], cancelled=lambda: cancelled)
    assert len(result['candidates']) == 1


def test_api_cancellation_stops_before_channels_and_later_video_batches(google):
    replies, calls = google
    ids = [f'vid{i:08}' for i in range(51)]
    replies.append((200, {'items': [video(i) for i in ids[:50]]}))
    api = youtube_metadata.configured_client()
    result = api.lookup(ids, cancelled=lambda: bool(calls))
    assert len(calls) == 1 and api.video_lookups == 50
    assert len(result) == 50 and result[ids[0]]['alive']
    assert result[ids[0]]['subscribers'] is None
