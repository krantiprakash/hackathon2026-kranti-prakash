import json
from pathlib import Path
from typing import List, Tuple

try:
    from app.schemas import Ticket
except ModuleNotFoundError:
    from schemas import Ticket


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "dataset"

EMAIL_FILE = DATA_DIR / "email_tickets.json"
QUEUE_FILE = DATA_DIR / "ticket_queue.json"

ALLOWED_SOURCES = {"email", "chat", "api", "web", "ticket_queue"}


def _read_json(path: Path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _pick(raw: dict, *keys, default=None):
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
    return default


def _map_source(raw_source, fallback_source: str) -> str:
    if isinstance(raw_source, str):
        value = raw_source.strip().lower()
        source_aliases = {
            "portal": "web",
            "website": "web",
            "webform": "web",
            "form": "web",
            "support_chat": "chat",
            "mail": "email",
            "ticketqueue": "ticket_queue",
            "queue": "ticket_queue",
        }
        value = source_aliases.get(value, value)
        if value in ALLOWED_SOURCES:
            return value
    return fallback_source


def _normalize_ticket(raw: dict, fallback_source: str) -> Ticket:
    subject = _pick(raw, "subject", "title", default="")
    message = _pick(raw, "message", "description", "body", "text", default="")

    return Ticket(
        ticket_id=_pick(raw, "ticket_id", "id"),
        source=_map_source(_pick(raw, "source"), fallback_source),
        customer_email=_pick(raw, "customer_email", "email"),
        subject=subject,
        message=message,
        order_id=_pick(raw, "order_id"),
        product_id=_pick(raw, "product_id"),
        created_at=_pick(raw, "created_at", "timestamp"),
    )


def _load_file(path: Path, fallback_source: str) -> Tuple[List[Ticket], int]:
    raw_items = _read_json(path)

    if not isinstance(raw_items, list):
        raise ValueError(f"{path.name} must contain a list of ticket objects")

    valid_tickets: List[Ticket] = []
    skipped = 0

    for raw in raw_items:
        try:
            ticket = _normalize_ticket(raw, fallback_source)
            valid_tickets.append(ticket)
        except Exception:
            skipped += 1

    return valid_tickets, skipped


def load_ticket_sources() -> Tuple[List[Ticket], List[Ticket]]:
    email_tickets, _ = _load_file(EMAIL_FILE, "email")
    queue_tickets, _ = _load_file(QUEUE_FILE, "ticket_queue")
    return email_tickets, queue_tickets


def load_all_tickets() -> List[Ticket]:
    email_tickets, queue_tickets = load_ticket_sources()
    return email_tickets + queue_tickets


if __name__ == "__main__":
    try:
        email_tickets, email_skipped = _load_file(EMAIL_FILE, "email")
        queue_tickets, queue_skipped = _load_file(QUEUE_FILE, "ticket_queue")
        all_tickets = email_tickets + queue_tickets

        print("=== LOADER CHECK ===")
        print(f"Loaded {len(email_tickets)} valid tickets from {EMAIL_FILE.name}; skipped {email_skipped}")
        print(f"Loaded {len(queue_tickets)} valid tickets from {QUEUE_FILE.name}; skipped {queue_skipped}")
        print(f"Total tickets loaded: {len(all_tickets)}")

        if all_tickets:
            print("\nSample ticket:")
            print(all_tickets[0].model_dump())

        print("\nLOADER STATUS: OK")

    except Exception as e:
        print("=== LOADER CHECK ===")
        print("LOADER STATUS: FAILED")
        print(f"ERROR: {e}")

# import json
# from pathlib import Path
# from typing import List, Tuple

# try:
#     from app.schemas import Ticket
# except ModuleNotFoundError:
#     from schemas import Ticket


# BASE_DIR = Path(__file__).resolve().parent.parent
# DATA_DIR = BASE_DIR / "dataset"

# ALLOWED_SOURCES = {"email", "chat", "api", "web"}


# def _read_json(path: Path):
#     with open(path, "r", encoding="utf-8") as f:
#         return json.load(f)


# def _pick(raw: dict, *keys, default=None):
#     for key in keys:
#         if key in raw and raw[key] is not None:
#             return raw[key]
#     return default


# def _map_source(raw_source, fallback_source: str) -> str:
#     if isinstance(raw_source, str):
#         raw_source = raw_source.strip().lower()
#         if raw_source in ALLOWED_SOURCES:
#             return raw_source

#         source_aliases = {
#             "portal": "web",
#             "website": "web",
#             "webform": "web",
#             "form": "web",
#             "support_chat": "chat",
#             "mail": "email",
#         }
#         if raw_source in source_aliases:
#             return source_aliases[raw_source]

#     return fallback_source


# def _normalize_ticket(raw: dict, fallback_source: str) -> Ticket:
#     return Ticket(
#         ticket_id=_pick(raw, "ticket_id", "id"),
#         source=_map_source(_pick(raw, "source"), fallback_source),
#         customer_email=_pick(raw, "customer_email", "email"),
#         subject=_pick(raw, "subject", default=""),
#         message=_pick(raw, "message", "description", "body", default=""),
#         order_id=_pick(raw, "order_id"),
#         product_id=_pick(raw, "product_id"),
#         created_at=_pick(raw, "created_at", "timestamp"),
#     )


# def load_ticket_sources() -> Tuple[List[Ticket], List[Ticket]]:
#     tickets_path = DATA_DIR / "tickets.json"
#     raw_tickets = _read_json(tickets_path)

#     if not isinstance(raw_tickets, list):
#         raise ValueError("tickets.json must contain a list of ticket objects")

#     source_email: List[Ticket] = []
#     source_api: List[Ticket] = []

#     for i, raw in enumerate(raw_tickets):
#         raw_source = _pick(raw, "source")

#         if isinstance(raw_source, str) and raw_source.strip().lower() in ALLOWED_SOURCES:
#             normalized = _normalize_ticket(raw, raw_source.strip().lower())
#             if normalized.source in {"email", "chat"}:
#                 source_email.append(normalized)
#             else:
#                 source_api.append(normalized)
#         else:
#             if i % 2 == 0:
#                 source_email.append(_normalize_ticket(raw, "email"))
#             else:
#                 source_api.append(_normalize_ticket(raw, "api"))

#     return source_email, source_api


# def load_all_tickets() -> List[Ticket]:
#     source_email, source_api = load_ticket_sources()
#     return source_email + source_api


# if __name__ == "__main__":
#     try:
#         source_email, source_api = load_ticket_sources()
#         all_tickets = source_email + source_api

#         print("=== LOADER CHECK ===")
#         print(f"Email-side tickets: {len(source_email)}")
#         print(f"API-side tickets: {len(source_api)}")
#         print(f"Total tickets: {len(all_tickets)}")

#         if all_tickets:
#             print("\nSample ticket:")
#             print(all_tickets[0].model_dump())

#         print("\nLOADER STATUS: OK")

#     except Exception as e:
#         print("=== LOADER CHECK ===")
#         print("LOADER STATUS: FAILED")
#         print(f"ERROR: {e}")