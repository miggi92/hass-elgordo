import asyncio
from datetime import timedelta
import json
import logging
from zoneinfo import ZoneInfo

import requests

from homeassistant.core import CoreState
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    BASE_API_URL,
    DEFAULT_TICKET_TYPE,
    DOMAIN,
    EVENT_MAIN_PRIZE_DRAWN,
    EVENT_TICKET_WON,
    INITIAL_FALLBACK_SUMMARY,
    INITIAL_FALLBACK_TICKETS,
    MAIN_PRIZES,
    STORAGE_VERSION,
    normalize_ticket_number,
    parse_tickets,
    prize_for_ticket_type,
)

_LOGGER = logging.getLogger(__name__)

SUMMARY_KEYS = tuple(f"numero{index}" for index in range(1, 14))
DRAW_TIME_ZONE = ZoneInfo("Europe/Madrid")
DEFAULT_INTERVAL = timedelta(minutes=30)
DRAW_INTERVAL = timedelta(minutes=2)


def latest_draw_year(now):
    """Return the year of the latest draw that has started (22 December, 09:00)."""
    started = (now.month, now.day, now.hour) >= (12, 22, 9)
    return now.year if started else now.year - 1


def polling_interval(now):
    """Poll quickly around the draw and slowly for the rest of the year."""
    if (now.month, now.day) == (12, 22) and 8 <= now.hour < 16:
        return DRAW_INTERVAL
    return DEFAULT_INTERVAL


class ElGordoCoordinator(DataUpdateCoordinator):
    """Class to manage fetching El Gordo data."""

    def __init__(self, hass, entry):
        """Initialize."""
        self.entry = entry
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._announced_store = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.announced"
        )
        self._announced = {}
        self._fallback_summary = INITIAL_FALLBACK_SUMMARY.copy()
        super().__init__(
            hass,
            _LOGGER,
            name="El Gordo",
            update_interval=polling_interval(dt_util.now(DRAW_TIME_ZONE)),
        )

    async def async_load_stored_summary(self):
        """Load the most recent complete draw summary from storage."""
        self._announced = await self._announced_store.async_load() or {}
        stored_summary = await self._store.async_load()
        if self._has_current_summary(stored_summary) and isinstance(
            stored_summary.get("draw_year"), int
        ):
            self._fallback_summary = {
                **stored_summary,
                "data_source": "stored_results",
            }

    def _fetch_data(self, url):
        """Fetch data and strip any JavaScript-style prefixes to get pure JSON."""
        response = requests.get(url, timeout=15)
        response.raise_for_status()
        text = response.text

        start_index = text.find("{")
        if start_index == -1:
            raise ValueError("API response does not contain JSON")

        return json.loads(text[start_index:])

    @staticmethod
    def _has_current_summary(summary):
        """Return whether the API response contains a complete draw summary."""
        return isinstance(summary, dict) and all(
            summary.get(key) for key in SUMMARY_KEYS
        )

    @staticmethod
    def _parse_summary(summary):
        """Return the drawn main prize numbers, with None for undrawn ones."""
        numbers = dict.fromkeys(SUMMARY_KEYS)
        if not isinstance(summary, dict):
            return numbers
        for key in SUMMARY_KEYS:
            value = summary.get(key)
            # Integer 0 and negative numbers are placeholders for undrawn prizes.
            if isinstance(value, bool) or value in (None, "", 0):
                continue
            text = str(value).strip()
            if text.isdecimal() and len(text) <= 5:
                numbers[key] = normalize_ticket_number(text)
        return numbers

    def _is_previous_draw(self, numbers, draw_year):
        """Return whether the API still serves the stored results of an older draw."""
        return self._fallback_summary.get("draw_year", 0) < draw_year and (
            numbers == self._parse_summary(self._fallback_summary)
        )

    async def _async_fetch_ticket(self, ticket, draw_year):
        """Fetch one ticket; keep its last known result if the request fails."""
        try:
            data = await self.hass.async_add_executor_job(
                self._fetch_data, f"{BASE_API_URL}?n={ticket}"
            )
            if (
                not isinstance(data, dict)
                or data.get("error")
                or isinstance(data.get("premio"), bool)
                or not isinstance(data.get("premio"), (int, float))
            ):
                raise ValueError("no prize data in API response")
            return data
        except (requests.RequestException, ValueError) as err:
            _LOGGER.warning(
                "Could not update a ticket result: %s", type(err).__name__
            )
            previous = getattr(self, "data", None) or {}
            if previous.get("summary", {}).get("draw_year") == draw_year:
                return previous.get("tickets", {}).get(ticket)
            return None

    async def _async_update_data(self):
        now = dt_util.now(DRAW_TIME_ZONE)
        self.update_interval = polling_interval(now)
        draw_year = latest_draw_year(now)
        tickets = parse_tickets(
            self.entry.options.get("tickets", self.entry.data.get("tickets", ""))
        )

        try:
            async with asyncio.timeout(60):
                summary = await self.hass.async_add_executor_job(
                    self._fetch_data, f"{BASE_API_URL}?n=resumen"
                )
                numbers = self._parse_summary(summary)
                if not any(numbers.values()) or self._is_previous_draw(
                    numbers, draw_year
                ):
                    return self._fallback_results(tickets)

                current_summary = {
                    **summary,
                    **numbers,
                    "data_source": "live_api",
                    "draw_year": draw_year,
                }
                if self._has_current_summary(current_summary):
                    self._fallback_summary = {
                        **current_summary,
                        "data_source": "stored_results",
                    }
                    await self._store.async_save(self._fallback_summary)

                ticket_results = await asyncio.gather(
                    *(self._async_fetch_ticket(ticket, draw_year) for ticket in tickets)
                )
        except Exception as err:
            raise UpdateFailed(f"Error communicating with API: {err}") from err

        results = {
            "summary": current_summary,
            "tickets": {
                ticket: data
                for ticket, data in zip(tickets, ticket_results)
                if data is not None
            },
        }
        await self._async_fire_events(results, tickets, now)
        return results

    def _fallback_results(self, tickets):
        """Return the stored draw while the API has no current results."""
        results = {"summary": self._fallback_summary.copy(), "tickets": {}}
        if self._fallback_summary.get("draw_year") == 2025:
            results["tickets"] = {
                ticket: INITIAL_FALLBACK_TICKETS[ticket].copy()
                for ticket in tickets
                if ticket in INITIAL_FALLBACK_TICKETS
            }
        return results

    async def _async_fire_events(self, results, tickets, now):
        """Fire one event per new main prize and per new or increased win."""
        draw_year = results["summary"]["draw_year"]
        # Automations are not listening yet during startup; the next poll catches up.
        # Old draws are never announced.
        if self.hass.state is not CoreState.running or now.year != draw_year:
            return

        if self._announced.get("draw_year") != draw_year:
            self._announced = {"draw_year": draw_year, "numbers": {}, "tickets": {}}
        ticket_type = self.entry.options.get(
            "ticket_type", self.entry.data.get("ticket_type", DEFAULT_TICKET_TYPE)
        )
        events = []

        for key, (rank, prize) in MAIN_PRIZES.items():
            number = results["summary"][key]
            if number is None or self._announced["numbers"].get(key) == number:
                continue
            self._announced["numbers"][key] = number
            events.append(
                (
                    EVENT_MAIN_PRIZE_DRAWN,
                    {
                        "rank": rank,
                        "number": number,
                        "prize": prize_for_ticket_type(prize, ticket_type),
                        "ticket_type": ticket_type,
                        "owner": tickets.get(number) or None,
                        "own_ticket": number in tickets,
                        "draw_year": draw_year,
                    },
                )
            )

        for ticket, data in results["tickets"].items():
            prize = data["premio"]
            if prize <= self._announced["tickets"].get(ticket, 0):
                continue
            self._announced["tickets"][ticket] = prize
            events.append(
                (
                    EVENT_TICKET_WON,
                    {
                        "ticket": ticket,
                        "owner": tickets[ticket] or None,
                        "prize": prize_for_ticket_type(prize, ticket_type),
                        "ticket_type": ticket_type,
                        "draw_year": draw_year,
                    },
                )
            )

        if events:
            await self._announced_store.async_save(self._announced)
            for event_type, event_data in events:
                self.hass.bus.async_fire(event_type, event_data)
