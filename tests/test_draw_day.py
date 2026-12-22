"""Draw-day behavior against a real Home Assistant instance and a mocked API."""

from datetime import datetime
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
    DRAW_INTERVAL,
    DRAW_TIME_ZONE,
    ElGordoCoordinator,
    SUMMARY_KEYS,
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

    with (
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
