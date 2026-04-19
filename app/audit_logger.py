# app/audit_logger.py

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from app.config import settings, ensure_directories
except ModuleNotFoundError:
    from config import settings, ensure_directories


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class AuditLogger:
    def __init__(self, file_name: str = "auditlog.json") -> None:
        ensure_directories()
        self.file_path = settings.OUTPUT_DIR / file_name
        self.records: List[Dict[str, Any]] = []
        self._lock = threading.Lock()

    def log_event(
        self,
        ticket_id: str,
        event_type: str,
        details: Dict[str, Any],
    ) -> None:
        event = {
            "timestamp": utc_now_iso(),
            "ticket_id": ticket_id,
            "event_type": event_type,
            "details": details,
        }
        with self._lock:
            self.records.append(event)

    def get_records(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self.records)

    def save(self, file_name: Optional[str] = None) -> Path:
        path = self.file_path if file_name is None else (settings.OUTPUT_DIR / file_name)

        with self._lock:
            payload = list(self.records)

        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)

        return path

    def print_summary(self) -> None:
        with self._lock:
            total = len(self.records)

        print("\n=== AUDIT LOG SUMMARY ===")
        print(f"Total events logged: {total}")
        print(f"Output file: {self.file_path}")


def save_audit_log(records: List[Dict[str, Any]], output_path: str) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with open(path, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2, ensure_ascii=False)

    return path


def write_audit_log(records: List[Dict[str, Any]], output_path: str) -> Path:
    return save_audit_log(records, output_path)


def export_audit_log(records: List[Dict[str, Any]], output_path: str) -> Path:
    return save_audit_log(records, output_path)


def main() -> None:
    logger = AuditLogger()

    logger.log_event(
        ticket_id="T001",
        event_type="ticket_received",
        details={
            "source": "email",
            "subject": "Refund request",
        },
    )

    logger.log_event(
        ticket_id="T001",
        event_type="tool_call",
        details={
            "tool_name": "get_order",
            "input": {"order_id": "ORD123"},
            "output": {"status": "delivered"},
            "success": True,
        },
    )

    logger.log_event(
        ticket_id="T001",
        event_type="decision",
        details={
            "category": "refund_request",
            "chosen_action": "refund",
            "reasoning": "Item delivered recently and refund policy matched.",
        },
    )

    saved_path = logger.save()
    logger.print_summary()

    print("\nSample log saved successfully.")
    print(f"Saved to: {saved_path}")
    print("AUDIT LOGGER STATUS: OK")


if __name__ == "__main__":
    main()