from copy import deepcopy
import json
from pathlib import Path

import pytest
from icalendar import Calendar

from milan_calendar.generator import (
    apply_manual_international_tv_options, _broadcast_description_lines, build_ical,
)
from milan_calendar import generator

ROOT = Path(__file__).parents[1]


def configuration():
    return json.loads((ROOT / "data/manual_events.json").read_text())


def fixture():
    return {
        "home_team": "AFC Bournemouth", "away_team": "AC Milan",
        "competition": "UEFA Europa League", "start": "2026-10-22T21:00:00+02:00",
        "title": "AFC Bournemouth - AC Milan", "uid": "unchanged@example",
        "last_modified": "2026-10-20T12:00:00Z", "sequence": 1, "home_away": "Trasferta",
        "broadcast_options": [{"country_code": "IT", "country": "Italia",
            "broadcaster": "Sky Sport e NOW", "access": "paid"}],
        "broadcast_international_tbc": True,
    }


def test_qazsport_user_confirmation_is_limited_to_the_specific_fixture():
    event = fixture()
    before = deepcopy(event)
    result, = apply_manual_international_tv_options([event], configuration())
    option, ictimai = result["foreign_tv_broadcasts"]
    assert option["broadcaster"] == "Qazsport"
    assert option["country_code"] == "KZ"
    assert option["status"] == "CONFIRMED_FREE"
    assert option["confidence"] == 95
    assert option["confidence_scope"] == "television_schedule"
    assert ictimai["status"] == "UNKNOWN"
    assert ictimai["web_stream_free"] == "unknown"
    assert ictimai["watch_url"] == "https://itv.az/live"
    assert option["access"] == "free"
    assert option["match_confirmed"] is True
    assert option["web_match_confirmed"] is True
    assert option["web_stream_free"] is True
    assert option["broadcast_free"] == "unknown"
    assert option["watch_url"] == "https://qazsporttv.kz/ru/live"
    assert option["source_schedule"].endswith("/2026-10-22")
    assert {k: v for k, v in result.items() if k not in {"foreign_tv_broadcasts", "broadcast_notes_compact"}} == before
    assert event == before
    assert apply_manual_international_tv_options([result], configuration()) == [result]


@pytest.mark.parametrize("change", [
    {"start": "2026-10-29T21:00:00+01:00"},
    {"home_team": "Salzburg"},
    {"home_team": "AC Milan", "away_team": "AFC Bournemouth"},
    {"competition": "UEFA Champions League"},
    {"competition": "Serie A"},
    {"competition": "Coppa Italia"},
    {"competition": "Supercoppa Italiana"},
    {"event_kind": "draw"},
])
def test_manual_tv_option_does_not_touch_other_fixtures(change):
    event = {**fixture(), **change}
    assert apply_manual_international_tv_options([event], configuration()) == [event]


def test_manual_tv_option_requires_official_links():
    payload = configuration()
    payload["international_tv_options"][0]["watch_url"] = "https://untrusted.example/live"
    event = fixture()
    result, = apply_manual_international_tv_options([event], payload)
    assert [o["broadcaster"] for o in result["foreign_tv_broadcasts"]] == ["İctimai TV"]


def test_ics_presents_qazsport_separately_and_keeps_italian_priority():
    event = fixture()
    result, = apply_manual_international_tv_options([event], configuration())
    text = "\n".join(_broadcast_description_lines(result))
    assert text.index("Sky Sport e NOW") < text.index("Qazsport")
    assert "Qazsport — Kazakistan — VPN — https://qazsporttv.kz/ru/live" in text
    assert "İctimai TV — Azerbaigian — VPN — https://itv.az/live" in text
    assert text.count("Qazsport") == 1
    assert not any(word in text for word in ["verifica", "confermata", "confidence", "POSSIBLE_FREE", "UNKNOWN", "palinsesto"])
    assert "ALTERNATIVE GRATUITE ALL'ESTERO" not in text
    assert "Streaming web gratuito" not in text
    component, = Calendar.from_ical(build_ical([result])).walk("VEVENT")
    assert "Qazsport" in str(component["description"])
    assert str(component["uid"]) == event["uid"]
    assert component.decoded("dtstart").isoformat() == event["start"]


def test_existing_calendar_only_gets_the_target_annotation():
    events = json.loads((ROOT / "data/events.json").read_text())["events"]
    # Exercise addition even after the checked-in snapshot includes this note.
    for event in events:
        event.pop("foreign_tv_broadcasts", None)
    result = apply_manual_international_tv_options(events, configuration())
    changed = [(old, new) for old, new in zip(events, result) if old != new]
    assert len(changed) == 3
    old, new = next(pair for pair in changed if "Bournemouth" in pair[0]["home_team"])
    assert "Bournemouth" in old["home_team"]
    assert old["start"].startswith("2026-10-22")
    assert {k: v for k, v in new.items() if k not in {"foreign_tv_broadcasts", "broadcast_notes_compact"}} == {k: v for k, v in old.items() if k != "broadcast_notes_compact"}
    olympiacos, refreshed = next(pair for pair in changed if "Olympiacos" in pair[0]["home_team"])
    ant1, = refreshed["foreign_tv_broadcasts"]
    assert ant1["broadcaster"] == "ANT1" and ant1["match_confirmed"] is True
    assert ant1["web_stream_free"] == "unknown"
    assert refreshed["uid"] == olympiacos["uid"] and refreshed["start"] == olympiacos["start"]
    rendered = str(Calendar.from_ical(build_ical([refreshed])).walk("VEVENT")[0]["description"])
    assert "ANT1 — Grecia" in rendered and "TV confermata · Streaming web da verificare" in rendered
    postponed = {**refreshed, "start": "2026-11-26T21:00:00+01:00"}
    assert not apply_manual_international_tv_options([postponed], configuration())[0]["foreign_tv_broadcasts"]
    changed_uids = {old_event["uid"] for old_event, _ in changed}
    unchanged_old = [e for e in events if e["uid"] not in changed_uids]
    unchanged_new = [e for e in result if e["uid"] not in changed_uids]
    assert build_ical(unchanged_old) == build_ical(unchanged_new)


def test_normal_generation_keeps_qazsport_after_fresh_broadcast_resolution(tmp_path, monkeypatch):
    """Run the normal writer twice, offline and exclusively in pytest's temp dir."""
    data = tmp_path / "data"
    data.mkdir()
    payload = configuration()
    payload["events"] = []
    (data / "manual_events.json").write_text(json.dumps(payload))
    event = fixture()

    def fetch(*args, **kwargs):
        return generator.FetchResult(events=[deepcopy(event)], successful_sources=["AC Milan"], errors=[])

    def resolve(session, events, *args):
        fresh = deepcopy(events)
        for item in fresh:
            item.pop("foreign_tv_broadcasts", None)
        return fresh, []

    monkeypatch.setattr(generator, "fetch_remote_events", fetch)
    monkeypatch.setattr(generator, "apply_verified_broadcasts", resolve)
    first = generator.update_calendar(tmp_path)
    second = generator.update_calendar(tmp_path)
    assert first == second
    saved = json.loads((data / "events.json").read_text())["events"][0]
    assert saved["foreign_tv_broadcasts"][0]["status"] == "CONFIRMED_FREE"
    assert saved["foreign_tv_broadcasts"][0]["web_stream_free"] is True
    assert saved["start"] == event["start"]
    assert saved["uid"] == event["uid"]
    assert saved["broadcast_options"] == event["broadcast_options"]
    component, = Calendar.from_ical((tmp_path / "calendar.ics").read_bytes()).walk("VEVENT")
    assert "Qazsport" in str(component["description"])
    assert component.decoded("dtstart").isoformat() == event["start"]


def test_compact_notes_deduplicate_and_hide_unverified_rights_and_paid_streams():
    event = fixture()
    event["broadcast_it"] = "Sky Sport e NOW"
    event["broadcast_source_url"] = "https://www.nowtv.it/sport/calcio/milan"
    event["foreign_possible_broadcasts"] = [{
        "broadcaster": "CBC Sport", "country_code": "AZ", "country": "Azerbaigian",
        "match_confirmed": False, "watch_url": "https://cbcsport.az/live/",
    }]
    result, = apply_manual_international_tv_options([event], configuration())
    result["broadcast_options"].extend([
        {**result["foreign_tv_broadcasts"][0], "access": "free"},
        {"country_code": "MX", "country": "Messico", "broadcaster": "Premium",
         "match_confirmed": True, "access": "paid", "watch_url": "https://premium.example/live"},
        {"country_code": "BR", "country": "Brasile", "broadcaster": "Video",
         "match_confirmed": True, "access": "free", "watch_url": "https://www.youtube.com/watch?v=example"},
    ])
    lines = _broadcast_description_lines(result)
    assert lines[1] == "Sky Sport e NOW — Italia — https://www.nowtv.it/sport/calcio/milan"
    assert "\n".join(lines).count("Qazsport") == 1
    assert not any(name in "\n".join(lines) for name in ["CBC Sport", "Premium", "Video", "Claro"])
    result["time_source"] = "NOW"
    description = str(Calendar.from_ical(build_ical([result])).walk("VEVENT")[0]["description"])
    assert "Fonte orario:" not in description


def test_manual_note_cannot_promote_a_confirmed_free_stream():
    payload = configuration()
    payload["international_tv_options"][0].update(status="CONFIRMED_FREE", web_stream_free=True)
    payload["international_tv_options"][0].pop("availability_evidence")
    result, = apply_manual_international_tv_options([fixture()], payload)
    assert result["foreign_tv_broadcasts"][0]["status"] == "UNKNOWN"
    assert result["foreign_tv_broadcasts"][0]["web_stream_free"] == "unknown"


def test_sunderland_guide_options_remain_unverified_on_web():
    event = {**fixture(), "home_team": "AC Milan", "away_team": "Sunderland FC",
             "start": "2026-12-10T21:00:00+01:00", "broadcast_show_possible": True}
    another = {**event, "start": "2026-12-11T21:00:00+01:00"}
    result, untouched = apply_manual_international_tv_options([event, another], configuration())
    assert untouched == another
    options = result["foreign_tv_broadcasts"]
    assert [(o["broadcaster"], o["country_code"]) for o in options] == [
        ("TDM Desporto (93)", "MO"), ("ZO’R TV", "UZ")]
    assert all(o["status"] == "UNKNOWN" and o["web_stream_free"] == "unknown"
               and o["web_match_confirmed"] is False for o in options)
    component, = Calendar.from_ical(build_ical([result])).walk("VEVENT")
    description = str(component["description"])
    assert description.index("Sky Sport e NOW") < description.index("TDM Desporto (93)")
    assert description.count("Gratuità dello streaming da verificare") == 2
    assert "Nessuna alternativa estera gratuita verificata" in description
    assert "https://www.tdm.com.mo/zh-hant/live" in description
    assert "https://salomtv.uz/" in description
    payload = configuration()
    tdm = next(o for o in payload["international_tv_options"] if o["country_code"] == "MO")
    tdm["watch_url"] = tdm["source_schedule"]
    rejected, = apply_manual_international_tv_options([event], payload)
    assert [o["country_code"] for o in rejected["foreign_tv_broadcasts"]] == ["UZ"]


@pytest.mark.parametrize("field,value", [
    ("fixture_start", "2026-10-29T21:00:00+01:00"),
    ("fixture_home_team", "Salzburg"),
    ("competition", "UEFA Champions League"),
    ("source_type", "official_web"),
    ("web_match_confirmed", False),
    ("web_stream_free", "unknown"),
    ("subscription_required", True),
    ("territories", ["IT"]),
])
def test_unrelated_or_incomplete_user_confirmation_cannot_promote_stream(field, value):
    payload = configuration()
    payload["international_tv_options"][0]["availability_evidence"][0][field] = value
    result, = apply_manual_international_tv_options([fixture()], payload)
    assert result["foreign_tv_broadcasts"][0]["status"] == "UNKNOWN"
    assert result["foreign_tv_broadcasts"][0]["web_stream_free"] == "unknown"


def test_user_confirmation_does_not_change_ics_or_ictimai():
    confirmed = configuration()
    pending = deepcopy(confirmed)
    pending["international_tv_options"][0]["status"] = "POSSIBLE_FREE"
    pending["international_tv_options"][0].pop("availability_evidence")
    before, = apply_manual_international_tv_options([fixture()], pending)
    after, = apply_manual_international_tv_options([fixture()], confirmed)
    assert before["foreign_tv_broadcasts"][1] == after["foreign_tv_broadcasts"][1]
    assert build_ical([before]) == build_ical([after])
    # Even copying the configuration to a future date cannot reuse past proof.
    for option in confirmed["international_tv_options"]:
        option["date"] = "2026-10-29"
    future = {**fixture(), "start": "2026-10-29T21:00:00+01:00"}
    event, = apply_manual_international_tv_options([future], confirmed)
    assert event["foreign_tv_broadcasts"][0]["status"] == "UNKNOWN"
