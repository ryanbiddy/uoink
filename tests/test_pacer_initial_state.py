"""First use is quiet; a real pacing-state read error remains visible."""
import json

import capture_queue as cq


def test_first_use_is_quiet_and_persists_admission(tmp_path, caplog):
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: 1000, jitter=lambda: 0)
    assert pacer.status()["next_allowed_at"] == 0
    assert not pacer.path.exists()
    with pacer.request(wait=False):
        assert json.loads(pacer.path.read_text(encoding="utf-8"))["next"] == 1060
    assert not [r for r in caplog.records if r.name == "capture_queue"]


def test_unreadable_existing_state_still_warns(tmp_path, monkeypatch, caplog):
    pacer = cq.YoutubePacer(tmp_path, clock=lambda: 1000)
    pacer.path.write_text("{}", encoding="utf-8")
    original = type(pacer.path).open

    def denied(path, *args, **kwargs):
        if path == pacer.path:
            raise PermissionError("fixture")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(type(pacer.path), "open", denied)
    assert pacer.status()["next_allowed_at"] == 0
    assert any("Ignoring YouTube pacing state (PermissionError)" in r.getMessage()
               for r in caplog.records)
