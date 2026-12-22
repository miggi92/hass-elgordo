import re

from homeassistant import config_entries
from homeassistant.core import callback
import voluptuous as vol

from .const import (
    DEFAULT_TICKET_TYPE,
    DOMAIN,
    TICKET_TYPE_BILLETE,
    TICKET_TYPE_DECIMO,
    parse_tickets,
)


def validate_tickets(value):
    """Validate and normalize a comma-separated list of ticket numbers."""
    if any(item.strip().startswith(":") for item in value.split(",")):
        raise vol.Invalid("Every name needs a ticket number")
    tickets = parse_tickets(value)
    if not tickets or any(
        not re.fullmatch(r"[0-9]{5}", ticket) for ticket in tickets
    ):
        raise vol.Invalid("Ticket numbers must contain exactly five digits")
    return ",".join(
        f"{ticket}:{owner}" if owner else ticket for ticket, owner in tickets.items()
    )


def ticket_schema(tickets, ticket_type):
    """Build the shared config and options schema."""
    return vol.Schema(
        {
            vol.Required("tickets", default=tickets): str,
            vol.Required("ticket_type", default=ticket_type): vol.In(
                {
                    TICKET_TYPE_DECIMO: "Décimo",
                    TICKET_TYPE_BILLETE: "Billete",
                }
            ),
        }
    )

class ElGordoConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for El Gordo."""
    VERSION = 1

    async def async_step_user(self, user_input=None):
        """Initialer Setup-Dialog."""
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")

        errors = {}
        if user_input is not None:
            try:
                tickets = validate_tickets(user_input["tickets"])
            except vol.Invalid:
                errors["tickets"] = "invalid_tickets"
            else:
                return self.async_create_entry(
                    title="El Gordo", data={**user_input, "tickets": tickets}
                )
        user_input = user_input or {}

        return self.async_show_form(
            step_id="user",
            data_schema=ticket_schema(
                user_input.get("tickets", "27133"),
                user_input.get("ticket_type", DEFAULT_TICKET_TYPE),
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Verknüpft den Options-Dialog für nachträgliche Änderungen."""
        return ElGordoOptionsFlowHandler()

class ElGordoOptionsFlowHandler(config_entries.OptionsFlow):
    """Handler für das Menü unter 'Konfigurieren'."""

    async def async_step_init(self, user_input=None):
        """Dialog zum Ändern der Ticket-Liste."""
        errors = {}
        if user_input is not None:
            try:
                tickets = validate_tickets(user_input["tickets"])
            except vol.Invalid:
                errors["tickets"] = "invalid_tickets"
            else:
                return self.async_create_entry(
                    title="", data={**user_input, "tickets": tickets}
                )

        # Aktuelle Liste aus den Optionen oder den Initial-Daten laden
        current_tickets = self.config_entry.options.get(
            "tickets", self.config_entry.data.get("tickets", "")
        )
        current_ticket_type = self.config_entry.options.get(
            "ticket_type",
            self.config_entry.data.get("ticket_type", DEFAULT_TICKET_TYPE),
        )

        return self.async_show_form(
            step_id="init",
            data_schema=ticket_schema(
                (user_input or {}).get("tickets", current_tickets),
                (user_input or {}).get("ticket_type", current_ticket_type),
            ),
            errors=errors,
        )