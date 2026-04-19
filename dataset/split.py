import json
from pathlib import Path

def split_tickets(ticket_json_path: str):
    input_path = Path(ticket_json_path)

    with open(input_path, "r", encoding="utf-8") as f:
        tickets = json.load(f)

    email_tickets = []
    queue_tickets = []
    unknown_tickets = []

    for ticket in tickets:
        source = ticket.get("source", "").strip().lower()

        if source == "email":
            email_tickets.append(ticket)
        elif source == "ticket_queue":
            queue_tickets.append(ticket)
        else:
            unknown_tickets.append(ticket)

    dataset_dir = input_path.parent

    email_path = dataset_dir / "email_tickets.json"
    queue_path = dataset_dir / "ticket_queue.json"
    unknown_path = dataset_dir / "unknown_source_tickets.json"

    with open(email_path, "w", encoding="utf-8") as f:
        json.dump(email_tickets, f, indent=2, ensure_ascii=False)

    with open(queue_path, "w", encoding="utf-8") as f:
        json.dump(queue_tickets, f, indent=2, ensure_ascii=False)

    if unknown_tickets:
        with open(unknown_path, "w", encoding="utf-8") as f:
            json.dump(unknown_tickets, f, indent=2, ensure_ascii=False)

    print(f"Total tickets: {len(tickets)}")
    print(f"Email tickets: {len(email_tickets)} -> {email_path}")
    print(f"Ticket queue tickets: {len(queue_tickets)} -> {queue_path}")
    if unknown_tickets:
        print(f"Unknown source tickets: {len(unknown_tickets)} -> {unknown_path}")

# Example usage:
split_tickets(r"C:\Users\RadheRadhe\Desktop\Self project\Hackathon\dataset\tickets.json") 