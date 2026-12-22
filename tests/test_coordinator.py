import asyncio
from types import SimpleNamespace

import pytest

from custom_components.elgordo.const import (
    INITIAL_FALLBACK_SUMMARY,
    TICKET_TYPE_BILLETE,
    TICKET_TYPE_DECIMO,
    count_drawn_balls,
    normalize_ticket_number,
    prize_for_ticket_type,
)
from custom_components.elgordo.coordinator import ElGordoCoordinator, SUMMARY_KEYS


class FakeHass:
    async def async_add_executor_job(self, target, _url):
        return "" if target.__name__ == "_fetch_text" else {"error": 1}


def test_verified_ticket_is_available_during_2025_fallback():
    coordinator = ElGordoCoordinator.__new__(ElGordoCoordinator)
    coordinator.entry = SimpleNamespace(
        options={}, data={"tickets": "27133,12345"}
    )
    coordinator.hass = FakeHass()
    coordinator._fallback_summary = INITIAL_FALLBACK_SUMMARY.copy()

    result = asyncio.run(coordinator._async_update_data())

    assert result["tickets"] == {"27133": {"premio": 0}}


def test_summary_requires_all_thirteen_drawn_prize_numbers():
    complete_summary = {
        key: str(index) for index, key in enumerate(SUMMARY_KEYS, start=1)
    }

    assert ElGordoCoordinator._has_current_summary(complete_summary)
    assert not ElGordoCoordinator._has_current_summary(
        {key: complete_summary[key] for key in SUMMARY_KEYS[:-1]}
    )


def test_fallback_contains_all_2025_fifth_prizes():
    assert [INITIAL_FALLBACK_SUMMARY[key] for key in SUMMARY_KEYS[5:]] == [
        "23112",
        "60649",
        "77715",
        "25412",
        "61366",
        "94273",
        "41716",
        "18669",
    ]


def test_prize_is_converted_from_billete_to_configured_ticket_type():
    assert prize_for_ticket_type(4_000_000, TICKET_TYPE_BILLETE) == 4_000_000
    assert prize_for_ticket_type(4_000_000, TICKET_TYPE_DECIMO) == 400_000
    assert prize_for_ticket_type(1_000, TICKET_TYPE_DECIMO) == 100

    with pytest.raises(ValueError, match="Unsupported ticket type"):
        prize_for_ticket_type(1_000, "unknown")


def test_ticket_number_is_normalized_to_five_digits():
    assert normalize_ticket_number(5490) == "05490"
    assert normalize_ticket_number("05490") == "05490"
    assert normalize_ticket_number(None) is None


def test_only_drawn_balls_are_counted():
    prizes = {"status": "1", "year": "2026"}

    def add(number, prize):
        key = str(number % 100_000)
        prizes[key] = str(int(prizes.get(key, 0)) + prize)

    main = {0: 1, 41078: 2, 90693: 3, 83256: 4, 46081: 5}
    amounts = {1: 4_000_000, 2: 1_250_000, 3: 500_000, 4: 200_000, 5: 60_000}
    for winner, rank in main.items():
        for number in range(100_000):
            if number in main:
                continue
            if rank <= 4 and number // 100 == winner // 100:
                add(number, 1_000)
            if rank <= 3 and number % 100 == winner % 100:
                add(number, 1_000)
            if rank == 1 and number % 10 == winner % 10:
                add(number, 200)
        add(winner, amounts[rank])
        if rank <= 3:
            for number in (winner - 1, winner + 1):
                add(number, {1: 20_000, 2: 12_500, 3: 9_600}[rank])
    assert count_drawn_balls(prizes) == 5

    # One plain number, one with a shared ending and one next to a main prize.
    for number in (12345, 11178, 41079):
        add(number, 1_000)
    assert count_drawn_balls(prizes) == 8
