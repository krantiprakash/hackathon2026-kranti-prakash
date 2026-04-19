# app/schemas.py
# Helps with modularity, state handling, validation, and explainability

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


TicketSource = Literal["email", "ticket_queue"]
UrgencyLevel = Literal["low", "medium", "high"]
TicketCategory = Literal[
    "refund_request",
    "return_request",
    "cancellation_request",
    "order_status",
    "general_query",
]
ChosenAction = Literal[
    "reply",
    "refund",
    "cancel",
    "track",
    "return_or_replace",
    "escalate",
    "request_more_info",
]
TicketStatus = Literal["resolved", "escalated", "failed"]

ORDER_ID_PATTERN = re.compile(r"\bORD-\d{3,10}\b", re.IGNORECASE)


class Ticket(BaseModel):
    model_config = ConfigDict(extra="allow")

    ticket_id: str
    source: TicketSource
    customer_email: str
    subject: str
    body: str
    order_id: Optional[str] = None
    product_id: Optional[str] = None
    created_at: Optional[datetime] = None
    tier: Optional[int] = Field(default=None, ge=1, le=3)
    expected_action: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def normalize_input(cls, values: Any) -> Any:
        if not isinstance(values, dict):
            return values

        if "body" not in values and "message" in values:
            values["body"] = values.pop("message")

        subject = str(values.get("subject") or "").strip()
        body = str(values.get("body") or "").strip()

        if not values.get("order_id"):
            combined = f"{subject}\n{body}"
            match = ORDER_ID_PATTERN.search(combined)
            if match:
                values["order_id"] = match.group(0).upper()

        return values

    @property
    def text(self) -> str:
        return f"{self.subject}\n{self.body}".strip()

    @property
    def extracted_order_ids(self) -> List[str]:
        found = ORDER_ID_PATTERN.findall(self.text or "")
        seen = set()
        result: List[str] = []
        for item in found:
            oid = item.upper()
            if oid not in seen:
                seen.add(oid)
                result.append(oid)
        return result


class ToolCallRecord(BaseModel):
    step: int
    tool_name: str
    tool_input: Dict[str, Any]
    tool_output: Optional[Dict[str, Any]] = None
    success: bool
    error: Optional[str] = None
    latency_ms: Optional[int] = None
    retry_count: int = 0


class AgentDecision(BaseModel):
    category: TicketCategory
    urgency: UrgencyLevel
    resolvable: bool
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str
    chosen_action: ChosenAction
    extracted_order_id: Optional[str] = None


class TicketResult(BaseModel):
    ticket_id: str
    status: TicketStatus
    decision: AgentDecision
    tool_calls: List[ToolCallRecord] = Field(default_factory=list)
    customer_reply: Optional[str] = None
    escalation_summary: Optional[str] = None
    refund_amount: Optional[float] = None
    final_message: Optional[str] = None
    resolved_order_id: Optional[str] = None
    completed_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class RunSummary(BaseModel):
    total_tickets: int
    processed: int
    resolved: int
    escalated: int
    failed: int


def main() -> None:
    sample_ticket = Ticket(
        ticket_id="TKT-001",
        source="email",
        customer_email="alice.turner@email.com",
        subject="Refund request for headphones",
        body="Hi, I bought a pair of headphones last month but they stopped working after a week. Order number is ORD-1001. I'd like a full refund please.",
        created_at="2024-03-15T09:12:00Z",
        tier=1,
        expected_action="check eligibility, verify defect within warranty, issue refund",
    )

    sample_ticket_old_style = Ticket(
        ticket_id="TKT-002",
        source="ticket_queue",
        customer_email="john.smith@email.com",
        subject="Where is my order?",
        message="Tracking has not updated in 5 days. The order reference is ORD-1002.",
        created_at="2024-03-15T11:00:00Z",
        tier=1,
        expected_action="track order and send update",
    )

    sample_decision = AgentDecision(
        category="refund_request",
        urgency="medium",
        resolvable=True,
        confidence=0.91,
        reasoning="Customer reported a defective delivered item and the order reference was extracted from the body.",
        chosen_action="refund",
        extracted_order_id="ORD-1001",
    )

    sample_tool_call_1 = ToolCallRecord(
        step=1,
        tool_name="get_order",
        tool_input={"order_id": "ORD-1001"},
        tool_output={"status": "delivered", "price": 499.0},
        success=True,
        latency_ms=142,
    )

    sample_tool_call_2 = ToolCallRecord(
        step=2,
        tool_name="check_refund_eligibility",
        tool_input={"order_id": "ORD-1001"},
        tool_output={"eligible": True, "reason": "defective item within refund window", "refund_amount": 499.0},
        success=True,
        latency_ms=198,
    )

    sample_tool_call_3 = ToolCallRecord(
        step=3,
        tool_name="issue_refund",
        tool_input={"order_id": "ORD-1001", "amount": 499.0},
        tool_output={"refund_id": "RF-1001", "status": "processed"},
        success=True,
        latency_ms=221,
    )

    sample_result = TicketResult(
        ticket_id="TKT-001",
        status="resolved",
        decision=sample_decision,
        tool_calls=[sample_tool_call_1, sample_tool_call_2, sample_tool_call_3],
        customer_reply="Your refund has been approved and processed.",
        refund_amount=499.0,
        final_message="Resolved successfully with refund.",
        resolved_order_id="ORD-1001",
    )

    sample_summary = RunSummary(
        total_tickets=20,
        processed=20,
        resolved=14,
        escalated=4,
        failed=2,
    )

    print("\n=== SCHEMA CHECK ===")
    print("\n[1] Ticket using current dataset field 'body':")
    print(sample_ticket.model_dump_json(indent=2))

    print("\n[2] Ticket using old field 'message' (auto-mapped to 'body'):")
    print(sample_ticket_old_style.model_dump_json(indent=2))

    print("\n[3] Ticket combined text property:")
    print(sample_ticket.text)

    print("\n[4] Extracted order IDs:")
    print(sample_ticket.extracted_order_ids)
    print(sample_ticket_old_style.extracted_order_ids)

    print("\n[5] AgentDecision:")
    print(sample_decision.model_dump_json(indent=2))

    print("\n[6] ToolCallRecord list:")
    print(sample_tool_call_1.model_dump_json(indent=2))
    print(sample_tool_call_2.model_dump_json(indent=2))
    print(sample_tool_call_3.model_dump_json(indent=2))

    print("\n[7] TicketResult:")
    print(sample_result.model_dump_json(indent=2))

    print("\n[8] RunSummary:")
    print(sample_summary.model_dump_json(indent=2))

    print("\nSCHEMA STATUS: OK")


if __name__ == "__main__":
    main()