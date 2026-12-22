DOMAIN = "elgordo"
BASE_API_URL = "https://api.elpais.com/ws/LoteriaNavidadPremiados"
BACKUP_API_URL = "https://api-loteria.pabloclementeperez.com/output"
RTVE_URL = "https://www.rtve.es/loterias/loteria-navidad/"
MANUFACTURER = "Loteria de España"
STORAGE_VERSION = 1

TICKET_TYPE_DECIMO = "decimo"
TICKET_TYPE_BILLETE = "billete"
DEFAULT_TICKET_TYPE = TICKET_TYPE_DECIMO

STATUS_NOT_STARTED = "not_started"
STATUS_RUNNING = "running"
STATUS_FINISHED = "finished"
DRAW_STATUSES = [STATUS_NOT_STARTED, STATUS_RUNNING, STATUS_FINISHED]

EVENT_MAIN_PRIZE_DRAWN = f"{DOMAIN}_main_prize_drawn"
EVENT_TICKET_WON = f"{DOMAIN}_ticket_won"

# API summary key -> (prize rank, prize per billete in euros)
MAIN_PRIZES = {
    "numero1": (1, 4_000_000),
    "numero2": (2, 1_250_000),
    "numero3": (3, 500_000),
    "numero4": (4, 200_000),
    "numero5": (4, 200_000),
    **{f"numero{index}": (5, 60_000) for index in range(6, 14)},
}

PEDREA_PRIZE = 1_000
TOTAL_BALLS = 1_807
BALLS_PER_TABLE = 200
TOTAL_TABLES = 9
APPROXIMATION_PRIZES = {1: 20_000, 2: 12_500, 3: 9_600}


def count_drawn_balls(prizes):
    """Count the drawn prize balls in a prize list (prizes per billete).

    The list also holds prizes that follow from a main prize without a ball of
    their own, such as neighbouring numbers. These are subtracted first.
    """
    values = {int(key): int(value) for key, value in prizes.items() if key.isdecimal()}
    main = {}
    for number, value in values.items():
        rank = next((rank for rank, prize in MAIN_PRIZES.values() if value >= prize), 0)
        if rank:
            main[number] = rank

    drawn = len(main)
    for number, value in values.items():
        if number in main:
            continue
        for winner, rank in main.items():
            if rank <= 3 and (number - winner) % 100_000 in (1, 99_999):
                value -= APPROXIMATION_PRIZES[rank]
            if rank <= 4 and number // 100 == winner // 100:
                value -= PEDREA_PRIZE
            if rank <= 3 and number % 100 == winner % 100:
                value -= PEDREA_PRIZE
        drawn += value >= PEDREA_PRIZE
    return drawn


def parse_tickets(value):
    """Parse "12345:Name, 23456" into a mapping of ticket number to owner."""
    tickets = {}
    for item in (value or "").split(","):
        number, _, owner = item.partition(":")
        number, owner = number.strip(), owner.strip()
        if not number:
            continue
        owners = tickets.setdefault(number, [])
        if owner and owner not in owners:
            owners.append(owner)
    return {number: " & ".join(owners) for number, owners in tickets.items()}


def prize_for_ticket_type(prize, ticket_type):
    """Convert an API prize per billete to the configured ticket type."""
    if prize is None:
        return prize
    if ticket_type == TICKET_TYPE_BILLETE:
        return prize
    if ticket_type == TICKET_TYPE_DECIMO:
        if isinstance(prize, int):
            return prize // 10
        return prize / 10
    raise ValueError(f"Unsupported ticket type: {ticket_type}")


def normalize_ticket_number(ticket_number):
    """Return a lottery number as a five-digit string."""
    if ticket_number is None:
        return None
    return str(ticket_number).zfill(5)

INITIAL_FALLBACK_SUMMARY = {
    "data_source": "stored_results",
    "draw_year": 2025,
    "numero1": "79432",
    "numero2": "70048",
    "numero3": "90693",
    "numero4": "78477",
    "numero5": "25508",
    "numero6": "23112",
    "numero7": "60649",
    "numero8": "77715",
    "numero9": "25412",
    "numero10": "61366",
    "numero11": "94273",
    "numero12": "41716",
    "numero13": "18669",
}

INITIAL_FALLBACK_TICKETS = {
    "27133": {"premio": 0},
}
