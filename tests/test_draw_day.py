"""Draw-day behavior against a real Home Assistant instance and a mocked API."""

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import CoreState
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

from custom_components.elgordo.const import (
    DOMAIN,
    EVENT_MAIN_PRIZE_DRAWN,
    EVENT_TICKET_WON,
    INITIAL_FALLBACK_SUMMARY,
)
from custom_components.elgordo.coordinator import (
    DEFAULT_INTERVAL,
    DRAW_DAY_INTERVAL,
    DRAW_INTERVAL,
    DRAW_TIME_ZONE,
    LIVE_INTERVAL,
    RETRY_INTERVAL,
    ElGordoCoordinator,
    SUMMARY_KEYS,
    polling_interval,
)

DRAW_TIME = datetime(2026, 12, 22, 11, 0, tzinfo=DRAW_TIME_ZONE)


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    return


@pytest.fixture
def api():
    """Serve mutable API responses at a mutable time."""
    state = {"now": DRAW_TIME, "resumen": dict.fromkeys(SUMMARY_KEYS, -1)}

    def fetch(_self, url):
        if "?n=" in url:
            response = state.get(url.split("?n=")[1], {"premio": 0, "error": 0})
        else:
            response = state.get(url.rsplit("/", 1)[1], {"error": 1})
        if isinstance(response, Exception):
            raise response
        return response

    def fetch_text(_self, _url):
        return state.get("rtve", "")

    with (
        patch.object(ElGordoCoordinator, "_fetch_text", fetch_text),
        patch.object(ElGordoCoordinator, "_fetch_data", fetch),
        patch(
            "custom_components.elgordo.coordinator.dt_util.now",
            lambda tz=None: state["now"].astimezone(tz or dt_util.UTC),
        ),
    ):
        yield state


async def setup(hass, tickets="12345:Mama,54321"):
    entry = MockConfigEntry(domain=DOMAIN, data={"tickets": tickets})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def refresh(hass, entry):
    await hass.data[DOMAIN][entry.entry_id].async_refresh()
    await hass.async_block_till_done()


async def test_partial_draw_announces_each_result_once(hass, api):
    main = async_capture_events(hass, EVENT_MAIN_PRIZE_DRAWN)
    won = async_capture_events(hass, EVENT_TICKET_WON)
    entry = await setup(hass)
    assert not main and not won

    api["resumen"]["numero3"] = 5490
    api["12345"] = {"premio": 1000, "error": 0}
    await refresh(hass, entry)
    await refresh(hass, entry)
    assert [(e.data["rank"], e.data["number"], e.data["prize"]) for e in main] == [
        (3, "05490", 50_000)
    ]
    assert [(e.data["owner"], e.data["prize"]) for e in won] == [("Mama", 100)]

    # A reload must not repeat announcements, and entities show partial results.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(main) == len(won) == 1
    states = {state.name: state.state for state in hass.states.async_all("sensor")}
    assert states["El Gordo Lottery Third prize"] == "05490"
    assert states["El Gordo Lottery First prize (El Gordo)"] == "unknown"
    assert states["El Gordo Lottery Ticket prize 12345 (Mama)"] == "100"

    api["12345"] = {"premio": 1200, "error": 0}
    await refresh(hass, entry)
    assert [e.data["prize"] for e in won] == [100, 120]


async def test_failing_ticket_keeps_last_result_and_does_not_block_others(hass, api):
    api["resumen"]["numero1"] = 11111
    api["12345"] = {"premio": 1000}
    entry = await setup(hass)
    won = async_capture_events(hass, EVENT_TICKET_WON)
    api["12345"] = ValueError("broken")
    api["54321"] = {"premio": 200}
    await refresh(hass, entry)
    assert [e.data["ticket"] for e in won] == ["54321"]
    assert hass.data[DOMAIN][entry.entry_id].data["tickets"]["12345"]["premio"] == 1000


async def test_previous_draw_is_not_announced(hass, api):
    main = async_capture_events(hass, EVENT_MAIN_PRIZE_DRAWN)
    api["resumen"] = {key: int(INITIAL_FALLBACK_SUMMARY[key]) for key in SUMMARY_KEYS}
    entry = await setup(hass)
    summary = hass.data[DOMAIN][entry.entry_id].data["summary"]
    assert (summary["data_source"], summary["draw_year"]) == ("stored_results", 2025)
    assert not main


async def test_events_wait_until_home_assistant_is_running(hass, api):
    main = async_capture_events(hass, EVENT_MAIN_PRIZE_DRAWN)
    api["resumen"]["numero1"] = 11111
    hass.set_state(CoreState.starting)
    entry = await setup(hass)
    assert not main
    hass.set_state(CoreState.running)
    await refresh(hass, entry)
    assert len(main) == 1


async def test_polling_interval_and_draw_year_follow_the_calendar(hass, api):
    entry = await setup(hass)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.update_interval == DRAW_INTERVAL
    api["now"] = datetime(2027, 1, 5, 12, 0, tzinfo=DRAW_TIME_ZONE)
    api["resumen"] = {key: 20000 + i for i, key in enumerate(SUMMARY_KEYS)}
    main = async_capture_events(hass, EVENT_MAIN_PRIZE_DRAWN)
    await refresh(hass, entry)
    assert coordinator.update_interval == DEFAULT_INTERVAL
    assert coordinator.data["summary"]["draw_year"] == 2026
    assert not main


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        ((2026, 12, 22, 7, 0), DRAW_DAY_INTERVAL),
        ((2026, 12, 22, 7, 45), timedelta(minutes=15)),
        ((2026, 12, 22, 8, 0), DRAW_INTERVAL),
        ((2026, 12, 22, 16, 0), DRAW_DAY_INTERVAL),
        ((2026, 12, 23, 0, 0), DEFAULT_INTERVAL),
        ((2027, 7, 1, 12, 0), DEFAULT_INTERVAL),
        # The last daily poll before the draw ends exactly at its start.
        ((2027, 12, 21, 20, 0), timedelta(hours=12)),
    ],
)
def test_slow_polling_never_delays_the_draw(now, expected):
    assert polling_interval(datetime(*now, tzinfo=DRAW_TIME_ZONE)) == expected


async def test_failed_daily_poll_is_retried_within_an_hour(hass, api):
    api["now"] = datetime(2027, 1, 5, 12, 0, tzinfo=DRAW_TIME_ZONE)
    api["resumen"] = {key: 20000 + i for i, key in enumerate(SUMMARY_KEYS)}
    entry = await setup(hass)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.update_interval == DEFAULT_INTERVAL

    # One ticket fails.
    api["12345"] = ValueError("broken")
    await refresh(hass, entry)
    assert coordinator.update_interval == RETRY_INTERVAL

    # All sources fail.
    good = api["resumen"]
    api["resumen"] = api["LoteriaNavidadResumen.json"] = ValueError("broken")
    await refresh(hass, entry)
    assert not coordinator.last_update_success
    assert coordinator.update_interval == RETRY_INTERVAL

    api["resumen"], api["12345"] = good, {"premio": 0}
    await refresh(hass, entry)
    assert coordinator.last_update_success
    assert coordinator.update_interval == DEFAULT_INTERVAL


async def test_unload(hass, api):
    entry = await setup(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.entry_id not in hass.data[DOMAIN]


async def test_config_flow_over_http(hass, api, hass_client):
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "config", {})
    client = await hass_client()
    url = "/api/config/config_entries/flow"
    response = await client.post(url, json={"handler": DOMAIN})
    assert response.status == 200, await response.text()
    flow_id = (await response.json())["flow_id"]
    values = {"tickets": "123", "ticket_type": "decimo"}
    bad = await client.post(f"{url}/{flow_id}", json=values)
    assert (await bad.json())["errors"] == {"tickets": "invalid_tickets"}
    values["tickets"] = "12345:Mama, 12345:Papa, 00001"
    good = await client.post(f"{url}/{flow_id}", json=values)
    assert (await good.json())["type"] == "create_entry"
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.data["tickets"] == "12345:Mama & Papa,00001"

    url = "/api/config/config_entries/options/flow"
    response = await client.post(url, json={"handler": entry.entry_id})
    assert response.status == 200, await response.text()
    flow_id = (await response.json())["flow_id"]
    values["tickets"] = "54321:Oma"
    await client.post(f"{url}/{flow_id}", json=values)
    await hass.async_block_till_done()
    assert entry.options["tickets"] == "54321:Oma"


BACKUP_SUMMARY = "LoteriaNavidadResumen.json"
BACKUP_LIST = "LoteriaNavidad.json"


@pytest.mark.parametrize("primary", [{"error": 1}, ValueError("down")])
async def test_backup_api_is_used_when_the_primary_has_no_results(hass, api, primary):
    api["resumen"] = primary
    api[BACKUP_SUMMARY] = {
        **dict.fromkeys(SUMMARY_KEYS, -1),
        "numero3": 5490,
        "timestamp": int(DRAW_TIME.timestamp()),
    }
    api[BACKUP_LIST] = {"status": "1", "5490": "500000", "7": "1000"}
    won = async_capture_events(hass, EVENT_TICKET_WON)
    entry = await setup(hass, "00007:Oma,54321")
    data = hass.data[DOMAIN][entry.entry_id].data
    assert data["summary"]["data_source"] == "backup_api"
    assert data["tickets"] == {"00007": {"premio": 1000}, "54321": {"premio": 0}}
    assert [(e.data["owner"], e.data["prize"]) for e in won] == [("Oma", 100)]

    # Current results stay when no source answers with this draw anymore.
    api["resumen"] = api[BACKUP_SUMMARY] = {"error": 1}
    await refresh(hass, entry)
    assert hass.data[DOMAIN][entry.entry_id].data == data


async def test_backup_list_of_an_older_draw_never_reports_wins(hass, api):
    api["resumen"] = {"error": 1}
    api[BACKUP_SUMMARY] = {**dict.fromkeys(SUMMARY_KEYS, -1), "numero1": 11111}
    api[BACKUP_LIST] = {"status": "4", "79432": "4000000", "12345": "1000"}
    won = async_capture_events(hass, EVENT_TICKET_WON)
    entry = await setup(hass)
    data = hass.data[DOMAIN][entry.entry_id].data
    assert data["summary"]["numero1"] == "11111"
    assert not data["tickets"] and not won


async def test_backup_summary_with_old_timestamp_is_ignored(hass, api):
    api["resumen"] = {"error": 1}
    api[BACKUP_SUMMARY] = {
        **{key: 20000 + i for i, key in enumerate(SUMMARY_KEYS)},
        "timestamp": 1766414850,
    }
    main = async_capture_events(hass, EVENT_MAIN_PRIZE_DRAWN)
    entry = await setup(hass)
    summary = hass.data[DOMAIN][entry.entry_id].data["summary"]
    assert summary["draw_year"] == 2025 and not main


async def test_update_fails_when_all_sources_fail(hass, api):
    entry = await setup(hass)
    api["resumen"] = api[BACKUP_SUMMARY] = ValueError("down")
    await refresh(hass, entry)
    assert not hass.data[DOMAIN][entry.entry_id].last_update_success


async def test_small_wins_are_reported_before_the_first_main_prize(hass, api):
    running = {"status": 1, "year": 2026}
    api["resumen"] = {"error": 1}
    api[BACKUP_SUMMARY] = {**dict.fromkeys(SUMMARY_KEYS, -1), **running}
    api[BACKUP_LIST] = {"status": "1", "year": "2026", "12345": "1000"}
    won = async_capture_events(hass, EVENT_TICKET_WON)
    entry = await setup(hass)
    data = hass.data[DOMAIN][entry.entry_id].data
    assert data["summary"]["draw_year"] == 2026
    assert data["tickets"]["54321"] == {"premio": 0}
    assert [e.data["owner"] for e in won] == ["Mama"]


async def test_backup_list_with_another_year_is_ignored(hass, api):
    api["resumen"] = {"error": 1}
    api[BACKUP_SUMMARY] = {
        **dict.fromkeys(SUMMARY_KEYS, -1),
        "status": 1,
        "year": 2026,
    }
    api[BACKUP_LIST] = {"status": "4", "year": "2025", "12345": "1000"}
    won = async_capture_events(hass, EVENT_TICKET_WON)
    entry = await setup(hass)
    assert not hass.data[DOMAIN][entry.entry_id].data["tickets"] and not won


def rtve_page(year=2026, **drawn):
    """Return the results box as published by RTVE, with undrawn prizes empty."""

    def span(number):
        link = f'<a href="https://www.rtve.es/n/1" title="">\n<span>{number}</span></a>'
        return link if number else "<span></span>"

    items = ""
    for rank, count in ((1, 1), (2, 1), (3, 1), (4, 2), (5, 8)):
        numbers = [*drawn.get(f"p{rank}", []), *[""] * count][:count]
        spans = "".join(f"\n<li>{span(number)}</li>" for number in numbers)
        spans = span(numbers[0]) if count == 1 else f"<ul>{spans}</ul>"
        items += f'<li class="p{rank}">\n<strong>PREMIO</strong>\n{spans}\n</li>\n'
    return f'<h2><span>2026</span></h2><ol id="viewLoteria{year}">\n{items}</ol>'


async def test_rtve_reports_main_prizes_before_the_backup_api(hass, api):
    running = {"status": 1, "year": 2026}
    api["resumen"] = {"error": 1}
    api["rtve"] = rtve_page(p5=["46081"])
    api[BACKUP_SUMMARY] = {**dict.fromkeys(SUMMARY_KEYS, -1), **running}
    api[BACKUP_LIST] = {"year": "2026", "12345": "1000"}
    main = async_capture_events(hass, EVENT_MAIN_PRIZE_DRAWN)
    won = async_capture_events(hass, EVENT_TICKET_WON)
    entry = await setup(hass)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.data["summary"]["data_source"] == "rtve"
    assert [(e.data["rank"], e.data["number"]) for e in main] == [(5, "46081")]
    assert [e.data["prize"] for e in won] == [100]

    api["rtve"] = rtve_page(p1=["05490"], p4=["12345"], p5=["46081", "00007"])
    await refresh(hass, entry)
    assert [(e.data["rank"], e.data["number"], e.data["own_ticket"]) for e in main[1:]] == [
        (1, "05490", False),
        (4, "12345", True),
        (5, "00007", False),
    ]

    # If RTVE fails, a slower backup neither hides nor repeats known prizes.
    api["rtve"] = "<html>new layout</html>"
    api[BACKUP_SUMMARY]["numero6"] = 7
    await refresh(hass, entry)
    assert coordinator.data["summary"]["numero1"] == "05490"

    # The complete backup result may list the fifth prizes in another order.
    fifth = [7, 46081, 1, 2, 3, 4, 5, 6]
    api[BACKUP_SUMMARY].update(
        {"numero1": 5490, "numero2": 8, "numero3": 9, "numero4": 10, "numero5": 12345}
        | {f"numero{index}": number for index, number in enumerate(fifth, 6)}
    )
    await refresh(hass, entry)
    assert coordinator.data["summary"]["data_source"] == "backup_api"
    numbers = [e.data["number"] for e in main]
    assert len(numbers) == len(set(numbers)) == 13


async def test_prizes_announced_by_version_0_0_16_are_not_repeated(
    hass, api, hass_storage
):
    entry = MockConfigEntry(domain=DOMAIN, data={"tickets": "12345"})
    key = f"{DOMAIN}.{entry.entry_id}.announced"
    announced = {"draw_year": 2026, "numbers": {"numero6": "46081"}, "tickets": {}}
    hass_storage[key] = {"version": 1, "key": key, "data": announced}
    api["rtve"] = rtve_page(p5=["46081", "11111"])
    main = async_capture_events(hass, EVENT_MAIN_PRIZE_DRAWN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert [e.data["number"] for e in main] == ["11111"]


@pytest.mark.parametrize(
    "page",
    [
        "",
        rtve_page(2025, p1=["79432"]),
        rtve_page(p1=["79432"]).replace("<li><span></span></li>", "", 1),
    ],
)
async def test_unusable_rtve_page_falls_back(hass, api, page):
    api["rtve"] = page
    api["resumen"]["numero1"] = 11111
    entry = await setup(hass)
    summary = hass.data[DOMAIN][entry.entry_id].data["summary"]
    assert (summary["data_source"], summary["numero1"]) == ("live_api", "11111")


async def test_rtve_is_only_read_on_draw_day(hass, api):
    api["now"] = datetime(2026, 12, 23, 9, 0, tzinfo=DRAW_TIME_ZONE)
    api["rtve"] = rtve_page(p1=["22222"])
    api["resumen"]["numero1"] = 11111
    entry = await setup(hass)
    assert hass.data[DOMAIN][entry.entry_id].data["summary"]["numero1"] == "11111"


async def test_running_draw_is_polled_faster_without_reloading_the_list(hass, api):
    api["resumen"] = {"error": 1}
    api["rtve"] = rtve_page(p5=["46081"])
    api[BACKUP_LIST] = {"year": "2026"}
    entry = await setup(hass)
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.update_interval == LIVE_INTERVAL
    won = async_capture_events(hass, EVENT_TICKET_WON)

    # Main prizes update at once, the ticket list only after two minutes.
    api[BACKUP_LIST] = {"year": "2026", "12345": "1000"}
    api["rtve"] = rtve_page(p5=["46081", "80438"])
    api["now"] += timedelta(seconds=30)
    await refresh(hass, entry)
    assert coordinator.data["summary"]["numero7"] == "80438"
    assert not won
    api["now"] += timedelta(seconds=90)
    await refresh(hass, entry)
    assert len(won) == 1

    api["rtve"] = ""
    api["resumen"] = {"numero1": 11111, "numero2": 22222, "numero3": 33333}
    await refresh(hass, entry)
    assert coordinator.update_interval == DRAW_INTERVAL
    api["rtve"] = rtve_page(
        p1=["1"],
        p2=["2"],
        p3=["3"],
        p4=["4", "5"],
        p5=[str(number) for number in range(6, 14)],
    )
    await refresh(hass, entry)
    assert coordinator.update_interval == DRAW_INTERVAL


def sensor(hass, key):
    from homeassistant.helpers import entity_registry as er

    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{DOMAIN}_{key}"
    )
    return hass.states.get(entity_id)


async def test_overview_sensors_follow_the_draw(hass, api):
    api["now"] = DRAW_TIME.replace(hour=8)
    api["resumen"] = {"error": 1}
    api[BACKUP_LIST] = {"year": "2026", "status": "1", "12345": "1000", "54321": "200"}
    entry = await setup(hass)
    assert sensor(hass, "draw_status").state == "not_started"
    assert sensor(hass, "last_drawn_prize").state == "unknown"
    assert sensor(hass, "total_prize").state == "unavailable"

    api["now"] = DRAW_TIME
    api["rtve"] = rtve_page(p5=["46081"])
    await refresh(hass, entry)
    api["rtve"] = rtve_page(p4=["22222"], p5=["46081"])
    api["now"] += timedelta(seconds=30)
    await refresh(hass, entry)
    assert sensor(hass, "draw_status").state == "running"
    total = sensor(hass, "total_prize")
    assert (total.state, total.attributes["winning_tickets"]) == (
        "120",
        ["12345", "54321"],
    )
    drawn = sensor(hass, "drawn_prizes")
    assert drawn.state == "2"
    assert drawn.attributes["open"] == {"1": 1, "2": 1, "3": 1, "4": 1, "5": 7}
    last = sensor(hass, "last_drawn_prize")
    assert last.state == "22222"
    assert (last.attributes["rank"], last.attributes["prize"]) == (4, 20_000)
    assert sensor(hass, "last_update").state not in ("unknown", "unavailable")

    # The last prize survives a restart, and the backup list ends the draw.
    api[BACKUP_LIST]["status"] = "2"
    api["now"] += timedelta(minutes=2)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert sensor(hass, "last_drawn_prize").state == "22222"
    assert sensor(hass, "draw_status").state == "finished"


async def test_draw_is_finished_on_the_next_day(hass, api):
    api["resumen"]["numero1"] = 11111
    entry = await setup(hass)
    assert sensor(hass, "draw_status").state == "running"
    api["now"] += timedelta(days=1)
    await refresh(hass, entry)
    assert sensor(hass, "draw_status").state == "finished"


async def test_progress_table_and_expected_end(hass, api):
    api["resumen"] = {"error": 1}
    api["rtve"] = rtve_page(p5=["46081"])
    api[BACKUP_LIST] = {"year": "2026", "status": "1", "46081": "60000"}
    entry = await setup(hass, "99999")
    assert sensor(hass, "draw_progress").attributes["drawn_balls"] == 1
    assert sensor(hass, "current_table").state == "1"
    assert sensor(hass, "expected_end").state == "unknown"

    # 602 balls in 100 minutes: all 1,807 take about 300 minutes from 09:20.
    api[BACKUP_LIST] |= {str(number): "1000" for number in range(601)}
    await refresh(hass, entry)
    api["now"] += timedelta(minutes=2)
    await refresh(hass, entry)
    assert sensor(hass, "draw_progress").state == "33.3"
    assert sensor(hass, "current_table").state == "4"
    end = datetime.fromisoformat(sensor(hass, "expected_end").state)
    assert end.astimezone(DRAW_TIME_ZONE).strftime("%H:%M") == "14:25"

    # The end counts even if the list lacks a few balls.
    api[BACKUP_LIST] |= {str(number): "1000" for number in range(1803)}
    api[BACKUP_LIST]["status"] = "2"
    api["now"] += timedelta(minutes=2)
    await refresh(hass, entry)
    assert sensor(hass, "draw_progress").state == "100.0"
    assert sensor(hass, "draw_status").state == "finished"
    assert sensor(hass, "current_table").state == "unknown"
    assert sensor(hass, "expected_end").state == "unknown"
