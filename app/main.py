# app/main.py

import argparse
import asyncio
import inspect
import json
from pathlib import Path
from typing import Any, Callable, List, Optional

try:
    from app.schemas import Ticket, TicketResult, RunSummary, AgentDecision
except ImportError:
    from schemas import Ticket, TicketResult, RunSummary, AgentDecision


def _import_agent_processor():
    agent_module = None

    try:
        from app import agent as agent_module
    except ImportError:
        try:
            import agent as agent_module
        except ImportError:
            agent_module = None

    if agent_module is None:
        raise ImportError(
            "Could not import agent module. Expected app/agent.py or agent.py"
        )

    candidate_function_names = ["process_ticket", "handle_ticket", "run_ticket"]
    for name in candidate_function_names:
        fn = getattr(agent_module, name, None)
        if callable(fn):
            return _wrap_processor(fn)

    candidate_class_names = ["SupportAgent", "TicketAgent", "ShopWaveAgent", "Agent"]
    for class_name in candidate_class_names:
        cls = getattr(agent_module, class_name, None)
        if cls is None:
            continue

        instance = cls()

        for method_name in ["process_ticket", "handle_ticket", "run_ticket"]:
            method = getattr(instance, method_name, None)
            if callable(method):
                return _wrap_processor(method)

    raise AttributeError(
        "No supported processor found in agent.py. "
        "Expected one of these functions: process_ticket / handle_ticket / run_ticket "
        "or a class with one of these methods."
    )


def _wrap_processor(fn: Callable):
    if inspect.iscoroutinefunction(fn):
        return fn

    async def async_wrapper(ticket: Ticket):
        return await asyncio.to_thread(fn, ticket)

    return async_wrapper


def _import_audit_writer():
    audit_module = None

    try:
        from app import audit_logger as audit_module
    except ImportError:
        try:
            import audit_logger as audit_module
        except ImportError:
            audit_module = None

    if audit_module is None:
        return None

    candidate_names = ["save_audit_log", "write_audit_log", "export_audit_log"]
    for name in candidate_names:
        fn = getattr(audit_module, name, None)
        if callable(fn):
            return fn

    return None


def project_root() -> Path:
    current = Path(__file__).resolve()
    if current.parent.name == "app":
        return current.parent.parent
    return current.parent


def load_json_file(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_tickets_from_file(path: Path, expected_source: str) -> List[Ticket]:
    if not path.exists():
        print(f"[WARN] File not found: {path}")
        return []

    raw = load_json_file(path)

    if not isinstance(raw, list):
        raise ValueError(f"{path} must contain a JSON list of tickets.")

    tickets: List[Ticket] = []
    skipped = 0

    for item in raw:
        try:
            if "source" not in item or not item.get("source"):
                item["source"] = expected_source

            ticket = Ticket(**item)

            if ticket.source != expected_source:
                print(
                    f"[WARN] Ticket {ticket.ticket_id} has source={ticket.source!r} "
                    f"inside {path.name}; expected {expected_source!r}"
                )

            tickets.append(ticket)

        except Exception as e:
            skipped += 1
            ticket_id = item.get("ticket_id", "UNKNOWN")
            print(f"[WARN] Skipping invalid ticket {ticket_id} from {path.name}: {e}")

    print(f"[INFO] Loaded {len(tickets)} valid tickets from {path.name}; skipped {skipped}")
    return tickets


def load_all_tickets(dataset_dir: Path) -> List[Ticket]:
    email_file = dataset_dir / "email_tickets.json"
    queue_file = dataset_dir / "ticket_queue.json"

    email_tickets = load_tickets_from_file(email_file, "email")
    queue_tickets = load_tickets_from_file(queue_file, "ticket_queue")

    all_tickets = email_tickets + queue_tickets
    all_tickets.sort(key=lambda t: (t.created_at or "", t.ticket_id))

    print(f"[INFO] Total tickets loaded: {len(all_tickets)}")
    return all_tickets


def fallback_failed_result(ticket: Ticket, error_message: str) -> TicketResult:
    decision = AgentDecision(
        category="general_query",
        urgency="high",
        resolvable=False,
        confidence=0.0,
        reasoning=f"Ticket processing failed due to runtime error: {error_message}",
        chosen_action="escalate",
    )

    return TicketResult(
        ticket_id=ticket.ticket_id,
        status="failed",
        decision=decision,
        escalation_summary=f"Processing failure for {ticket.ticket_id}: {error_message}",
        final_message="Ticket processing failed and requires review.",
    )


async def process_ticket_safe(
    ticket: Ticket,
    processor: Callable,
    semaphore: asyncio.Semaphore,
) -> TicketResult:
    async with semaphore:
        print(f"[START] {ticket.ticket_id} | source={ticket.source} | subject={ticket.subject}")

        try:
            result = await processor(ticket)

            if isinstance(result, TicketResult):
                print(f"[DONE] {ticket.ticket_id} | status={result.status}")
                return result

            if isinstance(result, dict):
                parsed = TicketResult(**result)
                print(f"[DONE] {ticket.ticket_id} | status={parsed.status}")
                return parsed

            raise TypeError(
                f"Agent returned unsupported type for {ticket.ticket_id}: {type(result)}"
            )

        except Exception as e:
            print(f"[ERROR] {ticket.ticket_id} | {e}")
            return fallback_failed_result(ticket, str(e))


async def process_all_tickets(
    tickets: List[Ticket],
    concurrency: int,
) -> List[TicketResult]:
    processor = _import_agent_processor()
    semaphore = asyncio.Semaphore(concurrency)

    tasks = [
        process_ticket_safe(ticket=ticket, processor=processor, semaphore=semaphore)
        for ticket in tickets
    ]

    return await asyncio.gather(*tasks)


def build_summary(results: List[TicketResult]) -> RunSummary:
    resolved = sum(1 for r in results if r.status == "resolved")
    escalated = sum(1 for r in results if r.status == "escalated")
    failed = sum(1 for r in results if r.status == "failed")

    return RunSummary(
        total_tickets=len(results),
        processed=len(results),
        resolved=resolved,
        escalated=escalated,
        failed=failed,
    )


def result_to_dict(result: TicketResult) -> dict:
    if hasattr(result, "model_dump"):
        return result.model_dump()
    return dict(result)


def write_audit_log(results: List[TicketResult], output_path: Path) -> None:
    audit_payload = [result_to_dict(r) for r in results]

    external_writer = _import_audit_writer()
    if external_writer is not None:
        try:
            external_writer(audit_payload, str(output_path))
            print(f"[INFO] Audit log written using audit_logger -> {output_path}")
            return
        except TypeError:
            try:
                external_writer(audit_payload)
                with output_path.open("w", encoding="utf-8") as f:
                    json.dump(audit_payload, f, indent=2, ensure_ascii=False)
                print(f"[INFO] Audit log written using audit_logger + local save -> {output_path}")
                return
            except Exception as e:
                print(f"[WARN] audit_logger failed, falling back to local save: {e}")
        except Exception as e:
            print(f"[WARN] audit_logger failed, falling back to local save: {e}")

    with output_path.open("w", encoding="utf-8") as f:
        json.dump(audit_payload, f, indent=2, ensure_ascii=False)

    print(f"[INFO] Audit log written -> {output_path}")


def print_summary(summary: RunSummary) -> None:
    print("\n=== RUN SUMMARY ===")
    print(summary.model_dump_json(indent=2))
    print("===================\n")


async def async_main(dataset_dir: Path, output_path: Path, concurrency: int) -> None:
    tickets = load_all_tickets(dataset_dir)

    if not tickets:
        print("[ERROR] No tickets found. Exiting.")
        return

    results = await process_all_tickets(tickets, concurrency=concurrency)
    summary = build_summary(results)

    write_audit_log(results, output_path)
    print_summary(summary)


def parse_args() -> argparse.Namespace:
    root = project_root()
    default_dataset = root / "dataset"
    default_output = root / "auditlog.json"

    parser = argparse.ArgumentParser(description="ShopWave Support Agent Runner")
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=default_dataset,
        help="Path to dataset folder containing email_tickets.json and ticket_queue.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=default_output,
        help="Path to output audit log file",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=5,
        help="Number of tickets to process concurrently",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    print("\n=== SHOPWAVE AGENT RUNNER ===")
    print(f"Dataset directory : {args.dataset_dir}")
    print(f"Audit log output  : {args.output}")
    print(f"Concurrency       : {args.concurrency}")
    print("=============================\n")

    asyncio.run(
        async_main(
            dataset_dir=args.dataset_dir,
            output_path=args.output,
            concurrency=args.concurrency,
        )
    )


if __name__ == "__main__":
    main()