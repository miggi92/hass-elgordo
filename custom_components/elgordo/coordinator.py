import asyncio
from datetime import datetime, timedelta
import json
import logging
import re
from zoneinfo import ZoneInfo

import requests

from homeassistant.core import CoreState
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import (
    TimestampDataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .const import (
    BACKUP_API_URL,
    BASE_API_URL,
    DEFAULT_TICKET_TYPE,
    DOMAIN,
    EVENT_MAIN_PRIZE_DRAWN,
    EVENT_TICKET_WON,
    INITIAL_FALLBACK_SUMMARY,
    INITIAL_FALLBACK_TICKETS,
    MAIN_PRIZES,
    RTVE_URL,
    STATUS_FINISHED,
    STATUS_NOT_STARTED,
    STATUS_RUNNING,
    STORAGE_VERSION,
    TOTAL_BALLS,
    count_drawn_balls,
    normalize_ticket_number,
    parse_tickets,
    prize_for_ticket_type,
)

_LOGGER = logging.getLogger(__name__)

SUMMARY_KEYS = tuple(f"numero{index}" for index in range(1, 14))
DRAW_TIME_ZONE = ZoneInfo("Europe/Madrid")
# Results hardly change after the draw, so one poll per day is enough.
DEFAULT_INTERVAL = timedelta(days=1)
# A failed poll must not leave the sensors without data for a whole day.
RETRY_INTERVAL = timedelta(hours=1)
# The day of the draw outside the hours of the draw.
DRAW_DAY_INTERVAL = timedelta(minutes=30)
DRAW_INTERVAL = timedelta(minutes=2)
# RTVE caches its page for 15 seconds, the backup API for up to 10 minutes.
LIVE_INTERVAL = timedelta(seconds=30)
# The first ball usually drops about 20 minutes after the official start.
FIRST_BALL = (9, 20)
# Too few balls do not allow a useful estimate of the end.
MIN_BALLS_FOR_ESTIMATE = 100
# Tried in order until one serves the current draw.
SOURCE_RTVE = "rtve"
SOURCE_PRIMARY = "live_api"
SOURCE_BACKUP = "backup_api"
SUMMARY_SOURCES = (
    (SOURCE_RTVE, RTVE_URL),
    (SOURCE_PRIMARY, f"{BASE_API_URL}?n=resumen"),
    (SOURCE_BACKUP, f"{BACKUP_API_URL}/LoteriaNavidadResumen.json"),
)


def latest_draw_year(now):
    """Return the year of the latest draw that has started (22 December, 09:00)."""
    started = (now.month, now.day, now.hour) >= (12, 22, 9)
    return now.year if started else now.year - 1


def polling_interval(now):
    """Poll quickly around the draw and once a day for the rest of the year."""
    draw_day = (now.month, now.day) == (12, 22)
    if draw_day and 8 <= now.hour < 16:
        return DRAW_INTERVAL
    interval = DRAW_DAY_INTERVAL if draw_day else DEFAULT_INTERVAL
    # The last slow poll must not delay the first one of the draw.
    start = now.replace(month=12, day=22, hour=8, minute=0, second=0, microsecond=0)
    if now < start:
        interval = max(min(interval, start - now), timedelta(minutes=1))
    return interval


class ElGordoCoordinator(TimestampDataUpdateCoordinator):
    """Class to manage fetching El Gordo data."""

    def __init__(self, hass, entry):
        """Initialize."""
        self.entry = entry
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._announced_store = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.announced"
        )
        self._announced = {}
        self._tickets_fetched = None
        self._list_status = None
        self._progress = None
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

    def _retry_soon(self):
        """Shorten the wait for the next poll after a failed request."""
        self.update_interval = min(self.update_interval, RETRY_INTERVAL)

    def _fetch_text(self, url):
        """Fetch the text of a page."""
        response = requests.get(url, timeout=15)
        response.raise_for_status()
        return response.text

    def _fetch_data(self, url):
        """Fetch data and strip any JavaScript-style prefixes to get pure JSON."""
        text = self._fetch_text(url)

        start_index = text.find("{")
        if start_index == -1:
            raise ValueError("API response does not contain JSON")

        return json.loads(text[start_index:])

    @staticmethod
    def _parse_rtve(html, draw_year):
        """Read the main prizes from the results box of the RTVE page."""
        box = re.search(rf'<ol id="viewLoteria{draw_year}">(.*?)</ol>', html, re.DOTALL)
        if not box:
            raise ValueError("no results box for the current draw")
        summary = {"year": draw_year}
        # The box has one item per rank, with an empty <span> per undrawn prize.
        for rank in range(1, 6):
            item = re.search(
                rf'<li class="p{rank}">(.*?)(?=<li class="p\d">|$)', box[1], re.DOTALL
            )
            values = re.findall(r"<span>(.*?)</span>", item[1], re.DOTALL) if item else []
            keys = [key for key, prize in MAIN_PRIZES.items() if prize[0] == rank]
            if len(values) != len(keys):
                raise ValueError("unexpected layout of the results box")
            summary.update(zip(keys, (value.strip() for value in values)))
        return summary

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

    def _is_previous_draw(self, summary, numbers, draw_year):
        """Return whether an API still serves the results of an older draw."""
        if "year" in summary:
            return str(summary["year"]) != str(draw_year)
        timestamp = summary.get("timestamp")
        if isinstance(timestamp, (int, float)) and timestamp > 0:
            draw_day = datetime(draw_year, 12, 22, tzinfo=DRAW_TIME_ZONE)
            if timestamp < draw_day.timestamp():
                return True
        return self._fallback_summary.get("draw_year", 0) < draw_year and (
            numbers == self._parse_summary(self._fallback_summary)
        )

    async def _async_fetch_summary(self, source, url, draw_year):
        """Return the summary of the current draw, or None if there is none yet."""
        if source == SOURCE_RTVE:
            html = await self.hass.async_add_executor_job(self._fetch_text, url)
            summary = self._parse_rtve(html, draw_year)
        else:
            summary = await self.hass.async_add_executor_job(self._fetch_data, url)
        numbers = self._parse_summary(summary)
        # Status 1 means the draw is running, even without a main prize so far.
        started = any(numbers.values()) or (
            "year" in summary and summary.get("status") == 1
        )
        if not started or self._is_previous_draw(summary, numbers, draw_year):
            return None
        return {
            **summary,
            **numbers,
            "data_source": source,
            "draw_year": draw_year,
        }

    async def _async_fetch_backup_tickets(self, tickets, summary):
        """Look up all tickets in the complete prize list of the backup API."""
        now = dt_util.now(DRAW_TIME_ZONE)
        previous = (self._current_data(summary["draw_year"]) or {}).get("tickets", {})
        # A few seconds of tolerance keep the list on every regular draw poll.
        if (
            self._tickets_fetched
            and now - self._tickets_fetched < DRAW_INTERVAL - timedelta(seconds=10)
            and all(ticket in previous for ticket in tickets)
        ):
            return dict(previous)
        self._tickets_fetched = now
        try:
            prizes = await self.hass.async_add_executor_job(
                self._fetch_data, f"{BACKUP_API_URL}/LoteriaNavidad.json"
            )
            # Summary and list are cached separately, so the list may still belong
            # to an older draw. Without a year, it must contain the main prizes.
            if "year" in prizes:
                matches = str(prizes["year"]) == str(summary["draw_year"])
            else:
                drawn = [
                    (summary[key], prize)
                    for key, (_rank, prize) in MAIN_PRIZES.items()
                    if summary[key]
                ]
                matches = bool(drawn) and all(
                    int(prizes.get(str(int(number)), 0)) >= prize
                    for number, prize in drawn
                )
            if not matches:
                raise ValueError("prize list does not match the current draw")
            results = {
                ticket: {"premio": int(prizes.get(str(int(ticket)), 0))}
                for ticket in tickets
            }
            self._list_status = (summary["draw_year"], prizes.get("status"))
            self._update_progress(prizes, summary["draw_year"], now)
            return results
        except (requests.RequestException, TypeError, ValueError) as err:
            _LOGGER.warning("Could not update the ticket results: %s", err)
            self._retry_soon()
            return dict(previous)

    def _current_data(self, draw_year):
        """Return the last coordinator data if it belongs to the given draw."""
        data = getattr(self, "data", None) or {}
        if data.get("summary", {}).get("draw_year") == draw_year:
            return data
        return None

    def _update_progress(self, prizes, draw_year, now):
        """Remember how many balls are drawn and when that number changed."""
        drawn = count_drawn_balls(prizes)
        if not self._progress or self._progress[:2] != (draw_year, drawn):
            self._progress = (draw_year, drawn, now)

    @property
    def drawn_balls(self):
        """Return the number of drawn prize balls, or None if it is unknown."""
        draw_year = (self.data or {}).get("summary", {}).get("draw_year")
        if not self._progress or self._progress[0] != draw_year:
            return None
        return self._progress[1]

    @property
    def expected_end(self):
        """Estimate the end of a running draw from its average pace."""
        drawn = self.drawn_balls
        if self.draw_status != STATUS_RUNNING or (drawn or 0) < MIN_BALLS_FOR_ESTIMATE:
            return None
        counted_at = self._progress[2]
        hour, minute = FIRST_BALL
        start = counted_at.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if counted_at <= start:
            return None
        end = start + (counted_at - start) * (TOTAL_BALLS / drawn)
        # Full five minutes, because the estimate is not more precise than that.
        return end.replace(minute=end.minute // 5 * 5, second=0, microsecond=0)

    @property
    def draw_status(self):
        """Return whether the draw has not started, is running or is finished."""
        now = dt_util.now(DRAW_TIME_ZONE)
        summary = (self.data or {}).get("summary", {})
        draw_year = summary.get("draw_year")
        if draw_year is None:
            return None
        if draw_year != now.year and now.month == 12:
            return STATUS_NOT_STARTED
        if draw_year != now.year or (now.month, now.day) != (12, 22):
            return STATUS_FINISHED
        # Small prizes are still drawn after the last main prize, so only the
        # backup API can tell that the draw is over (status 2 to 4).
        statuses = [summary.get("status")]
        if self._list_status and self._list_status[0] == draw_year:
            statuses.append(self._list_status[1])
        if (self.drawn_balls or 0) >= TOTAL_BALLS or any(
            str(status) in ("2", "3", "4") for status in statuses
        ):
            return STATUS_FINISHED
        return STATUS_RUNNING

    @property
    def last_drawn_prize(self):
        """Return the main prize that was reported last in the current draw."""
        draw_year = (self.data or {}).get("summary", {}).get("draw_year")
        if self._announced.get("draw_year") != draw_year:
            return None
        return self._announced.get("last")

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
            self._retry_soon()
            previous = self._current_data(draw_year) or {}
            return previous.get("tickets", {}).get(ticket)

    async def _async_update_data(self):
        now = dt_util.now(DRAW_TIME_ZONE)
        self.update_interval = polling_interval(now)
        draw_year = latest_draw_year(now)
        tickets = parse_tickets(
            self.entry.options.get("tickets", self.entry.data.get("tickets", ""))
        )

        try:
            async with asyncio.timeout(90):
                errors = []
                current_summary = None
                # RTVE is a news page, so it is only read on the day of the draw.
                draw_day = (now.year, now.month, now.day) == (draw_year, 12, 22)
                sources = [
                    item
                    for item in SUMMARY_SOURCES
                    if draw_day or item[0] != SOURCE_RTVE
                ]
                for source, url in sources:
                    try:
                        current_summary = await self._async_fetch_summary(
                            source, url, draw_year
                        )
                    except (requests.RequestException, ValueError) as err:
                        _LOGGER.debug("Source %s failed: %s", source, err)
                        errors.append(err)
                    if current_summary:
                        break

                if not current_summary:
                    if len(errors) == len(sources):
                        raise errors[0]
                    if errors:
                        self._retry_soon()
                    # Never fall back to an older draw once this one is known.
                    return self._current_data(draw_year) or self._fallback_results(
                        tickets
                    )

                # A slower source must not hide prizes that are already known.
                previous = (self._current_data(draw_year) or {}).get("summary", {})
                if sum(bool(previous.get(key)) for key in SUMMARY_KEYS) > sum(
                    bool(current_summary[key]) for key in SUMMARY_KEYS
                ):
                    current_summary = previous

                # Poll RTVE faster until all main prizes are known.
                if (
                    current_summary["data_source"] == SOURCE_RTVE
                    and self.update_interval == DRAW_INTERVAL
                    and not self._has_current_summary(current_summary)
                ):
                    self.update_interval = LIVE_INTERVAL

                if self._has_current_summary(current_summary):
                    self._fallback_summary = {
                        **current_summary,
                        "data_source": "stored_results",
                    }
                    await self._store.async_save(self._fallback_summary)

                if current_summary["data_source"] != SOURCE_PRIMARY:
                    ticket_results = await self._async_fetch_backup_tickets(
                        tickets, current_summary
                    )
                else:
                    fetched = await asyncio.gather(
                        *(
                            self._async_fetch_ticket(ticket, draw_year)
                            for ticket in tickets
                        )
                    )
                    ticket_results = {
                        ticket: data
                        for ticket, data in zip(tickets, fetched)
                        if data is not None
                    }
        except Exception as err:
            self._retry_soon()
            raise UpdateFailed(f"Error communicating with API: {err}") from err

        results = {"summary": current_summary, "tickets": ticket_results}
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

        # Sources may order prizes of the same rank differently, so remember the
        # number and its rank. Version 0.0.16 stored API key -> number instead.
        announced = self._announced["numbers"]
        for key, (rank, prize) in MAIN_PRIZES.items():
            number = results["summary"][key]
            if (
                number is None
                or announced.get(number) == rank
                or number in announced.values()
            ):
                continue
            announced[number] = rank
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

        if events:
            # The highest prize represents several prizes found by one poll.
            drawn = events[0][1]
            self._announced["last"] = {
                "number": drawn["number"],
                "rank": drawn["rank"],
                "prize": drawn["prize"],
                "reported_at": now.isoformat(),
            }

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
