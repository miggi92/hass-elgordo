from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import CURRENCY_EURO, PERCENTAGE, EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    BALLS_PER_TABLE,
    DEFAULT_TICKET_TYPE,
    DOMAIN,
    DRAW_STATUSES,
    MAIN_PRIZES,
    MANUFACTURER,
    STATUS_FINISHED,
    STATUS_RUNNING,
    TOTAL_BALLS,
    TOTAL_TABLES,
    normalize_ticket_number,
    parse_tickets,
    prize_for_ticket_type,
)


@dataclass(frozen=True, kw_only=True)
class MainPrizeSensorEntityDescription(SensorEntityDescription):
    """Describe an El Gordo main prize sensor."""

    api_key: str


MAIN_PRIZE_SENSORS = (
    MainPrizeSensorEntityDescription(
        key="first_prize",
        translation_key="first_prize",
        api_key="numero1",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="second_prize",
        translation_key="second_prize",
        api_key="numero2",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="third_prize",
        translation_key="third_prize",
        api_key="numero3",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="fourth_prize_1",
        translation_key="fourth_prize_1",
        api_key="numero4",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="fourth_prize_2",
        translation_key="fourth_prize_2",
        api_key="numero5",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="fifth_prize_1",
        translation_key="fifth_prize_1",
        api_key="numero6",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="fifth_prize_2",
        translation_key="fifth_prize_2",
        api_key="numero7",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="fifth_prize_3",
        translation_key="fifth_prize_3",
        api_key="numero8",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="fifth_prize_4",
        translation_key="fifth_prize_4",
        api_key="numero9",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="fifth_prize_5",
        translation_key="fifth_prize_5",
        api_key="numero10",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="fifth_prize_6",
        translation_key="fifth_prize_6",
        api_key="numero11",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="fifth_prize_7",
        translation_key="fifth_prize_7",
        api_key="numero12",
        icon="mdi:trophy-variant",
    ),
    MainPrizeSensorEntityDescription(
        key="fifth_prize_8",
        translation_key="fifth_prize_8",
        api_key="numero13",
        icon="mdi:trophy-variant",
    ),
)


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up sensors based on a config entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id]

    tickets_str = entry.options.get("tickets", entry.data.get("tickets", ""))
    tickets = parse_tickets(tickets_str)
    ticket_type = entry.options.get(
        "ticket_type", entry.data.get("ticket_type", DEFAULT_TICKET_TYPE)
    )

    entities = []
    # Individual Ticket Sensors
    for ticket, owner in tickets.items():
        entities.append(TicketPrizeSensor(coordinator, ticket, ticket_type, owner))

    entities.extend(
        MainPrizeSensor(coordinator, description)
        for description in MAIN_PRIZE_SENSORS
    )

    entities.extend(
        (
            TotalPrizeSensor(coordinator, list(tickets), ticket_type),
            DrawStatusSensor(coordinator),
            DrawnPrizesSensor(coordinator),
            LastDrawnPrizeSensor(coordinator),
            LastUpdateSensor(coordinator),
            DrawProgressSensor(coordinator),
            CurrentTableSensor(coordinator),
            ExpectedEndSensor(coordinator),
        )
    )

    async_add_entities(entities)


class ElGordoBaseSensor(CoordinatorEntity, SensorEntity):
    """Base sensor with shared Device Info."""

    _attr_has_entity_name = True

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.entry.entry_id)},
            "name": "El Gordo Lottery",
            "manufacturer": MANUFACTURER,
            "model": "Spain Christmas Lottery",
        }


class TicketPrizeSensor(ElGordoBaseSensor):
    """Sensor for a specific ticket."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = CURRENCY_EURO
    _attr_suggested_display_precision = 0
    _attr_translation_key = "ticket_prize"

    def __init__(self, coordinator, ticket, ticket_type, owner=""):
        super().__init__(coordinator)
        self.ticket = ticket
        self.ticket_type = ticket_type
        self.owner = owner
        self._attr_translation_placeholders = {
            "ticket": f"{ticket} ({owner})" if owner else ticket
        }
        self._attr_unique_id = f"{DOMAIN}_prize_{ticket}"

    @property
    def native_value(self):
        tickets = (self.coordinator.data or {}).get("tickets", {})
        ticket_data = tickets.get(self.ticket, {})
        return prize_for_ticket_type(ticket_data.get("premio"), self.ticket_type)

    @property
    def extra_state_attributes(self):
        return {
            "ticket_type": self.ticket_type,
            "owner": self.owner or None,
        }

    @property
    def available(self):
        tickets = (self.coordinator.data or {}).get("tickets", {})
        return super().available and self.ticket in tickets

    @property
    def icon(self):
        return (
            "mdi:ticket-confirmation"
            if (self.native_value or 0) > 0
            else "mdi:ticket-outline"
        )


class MainPrizeSensor(ElGordoBaseSensor):
    """Sensor for general winning numbers."""

    entity_description: MainPrizeSensorEntityDescription

    def __init__(self, coordinator, description):
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{DOMAIN}_winning_{description.key}"

    @property
    def native_value(self):
        summary = (self.coordinator.data or {}).get("summary", {})
        return normalize_ticket_number(summary.get(self.entity_description.api_key))

    @property
    def extra_state_attributes(self):
        summary = (self.coordinator.data or {}).get("summary", {})
        if "draw_year" not in summary:
            return None
        return {
            "data_source": summary.get("data_source"),
            "draw_year": summary["draw_year"],
        }


class TotalPrizeSensor(ElGordoBaseSensor):
    """Sensor for the prize of all configured tickets together."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_icon = "mdi:cash-multiple"
    _attr_native_unit_of_measurement = CURRENCY_EURO
    _attr_suggested_display_precision = 0
    _attr_translation_key = "total_prize"
    _attr_unique_id = f"{DOMAIN}_total_prize"

    def __init__(self, coordinator, tickets, ticket_type):
        super().__init__(coordinator)
        self.tickets = tickets
        self.ticket_type = ticket_type

    @property
    def _prizes(self):
        """Return the prizes of all tickets with a known result."""
        results = (self.coordinator.data or {}).get("tickets", {})
        return {
            ticket: prize_for_ticket_type(results[ticket]["premio"], self.ticket_type)
            for ticket in self.tickets
            if ticket in results
        }

    @property
    def available(self):
        # A sum without all tickets would be misleading.
        return (
            super().available
            and bool(self.tickets)
            and len(self._prizes) == len(self.tickets)
        )

    @property
    def native_value(self):
        return sum(self._prizes.values())

    @property
    def extra_state_attributes(self):
        return {
            "ticket_type": self.ticket_type,
            "winning_tickets": [
                ticket for ticket, prize in self._prizes.items() if prize > 0
            ],
        }


class DrawStatusSensor(ElGordoBaseSensor):
    """Sensor for the progress of the draw."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_icon = "mdi:progress-clock"
    _attr_options = DRAW_STATUSES
    _attr_translation_key = "draw_status"
    _attr_unique_id = f"{DOMAIN}_draw_status"

    @property
    def native_value(self):
        return self.coordinator.draw_status


class DrawnPrizesSensor(ElGordoBaseSensor):
    """Sensor for the number of drawn main prizes."""

    _attr_icon = "mdi:counter"
    _attr_translation_key = "drawn_prizes"
    _attr_unique_id = f"{DOMAIN}_drawn_prizes"

    @property
    def _open_ranks(self):
        """Return the rank of every main prize that is not drawn yet."""
        summary = (self.coordinator.data or {}).get("summary", {})
        return [
            rank for key, (rank, _prize) in MAIN_PRIZES.items() if not summary.get(key)
        ]

    @property
    def native_value(self):
        return len(MAIN_PRIZES) - len(self._open_ranks)

    @property
    def extra_state_attributes(self):
        open_ranks = self._open_ranks
        return {
            "total": len(MAIN_PRIZES),
            "open": {
                str(rank): open_ranks.count(rank) for rank in sorted(set(open_ranks))
            },
        }


class LastDrawnPrizeSensor(ElGordoBaseSensor):
    """Sensor for the main prize that was reported last."""

    _attr_icon = "mdi:new-box"
    _attr_translation_key = "last_drawn_prize"
    _attr_unique_id = f"{DOMAIN}_last_drawn_prize"

    @property
    def native_value(self):
        return (self.coordinator.last_drawn_prize or {}).get("number")

    @property
    def extra_state_attributes(self):
        last = self.coordinator.last_drawn_prize or {}
        return {key: last.get(key) for key in ("rank", "prize", "reported_at")}


class LastUpdateSensor(ElGordoBaseSensor):
    """Diagnostic sensor for the last successful update."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "last_update"
    _attr_unique_id = f"{DOMAIN}_last_update"

    @property
    def available(self):
        # Keep showing the last success while updates fail.
        return self.native_value is not None

    @property
    def native_value(self):
        return self.coordinator.last_update_success_time


class DrawProgressSensor(ElGordoBaseSensor):
    """Sensor for the share of prize balls that are drawn."""

    _attr_icon = "mdi:progress-check"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 0
    _attr_translation_key = "draw_progress"
    _attr_unique_id = f"{DOMAIN}_draw_progress"

    @property
    def native_value(self):
        drawn = self.coordinator.drawn_balls
        if drawn is None:
            return None
        # The list may lack a few balls: the final one of 2025 held 1,804 of 1,807.
        if self.coordinator.draw_status == STATUS_FINISHED:
            return 100.0
        return round(drawn / TOTAL_BALLS * 100, 1)

    @property
    def extra_state_attributes(self):
        return {"drawn_balls": self.coordinator.drawn_balls, "total": TOTAL_BALLS}


class CurrentTableSensor(ElGordoBaseSensor):
    """Sensor for the table (tabla) that is being filled, derived from the balls."""

    _attr_icon = "mdi:table"
    _attr_translation_key = "current_table"
    _attr_unique_id = f"{DOMAIN}_current_table"

    @property
    def native_value(self):
        drawn = self.coordinator.drawn_balls
        if drawn is None or self.coordinator.draw_status != STATUS_RUNNING:
            return None
        return min(drawn // BALLS_PER_TABLE + 1, TOTAL_TABLES)


class ExpectedEndSensor(ElGordoBaseSensor):
    """Sensor for the estimated end of the running draw."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:clock-end"
    _attr_translation_key = "expected_end"
    _attr_unique_id = f"{DOMAIN}_expected_end"

    @property
    def native_value(self):
        return self.coordinator.expected_end
