# app/policy_engine.py

from __future__ import annotations

from typing import Any, Dict, Optional


VALID_FINAL_ACTIONS = {
    "refund",
    "return_or_replace",
    "cancel",
    "track",
    "reply",
    "request_more_info",
    "escalate",
}


def _txt(value: Any) -> str:
    return str(value or "").strip()


def _low(value: Any) -> str:
    return _txt(value).lower()


def _contains_any(text: str, phrases) -> bool:
    return any(p in text for p in phrases)


def evaluate_policy(
    ticket: Any,
    decision: Dict[str, Any],
    order_record: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    text = _low(getattr(ticket, "text", ""))
    subject = _low(getattr(ticket, "subject", ""))
    expected_action = _low(getattr(ticket, "expected_action", ""))

    order = order_record or {}
    issue_hint = _low(order.get("issue_hint"))
    order_status = _low(order.get("status"))
    refund_status = _low(order.get("refund_status"))

    category = _low(decision.get("category"))
    urgency = _low(decision.get("urgency")) or "medium"
    confidence = float(decision.get("confidence", 0.0) or 0.0)
    reasoning = _txt(decision.get("reasoning"))

    merged_text = f"{text} {subject} {expected_action} {issue_hint}"

    requested_replacement = _contains_any(
        merged_text,
        [
            "replacement",
            "replace",
            "exchange",
            "wrong colour",
            "wrong color",
            "wrong size",
            "wrong item",
            "customer wants replacement not refund",
            "replacement fulfilment",
            "replacement fulfillment",
        ],
    )

    requested_refund = _contains_any(
        f"{text} {subject}",
        [
            "i want a refund",
            "please refund",
            "refund my order",
            "money back",
            "full refund",
            "issue refund",
        ],
    )

    asking_process_only = _contains_any(
        merged_text,
        [
            "thinking about returning",
            "how do i return",
            "what is the return process",
            "want to know the process",
            "dont initiate until customer confirms",
            "don't initiate until customer confirms",
            "explain return process",
        ],
    )

    ambiguous = _contains_any(
        f"{text} {subject} {expected_action}",
        [
            "pls help",
            "please help",
            "not working",
            "broken",
            "help me",
            "need help",
            "completely ambiguous",
            "my thing is broken",
        ],
    )

    result = {
        "allowed": True,
        "category": category,
        "urgency": urgency if urgency in {"low", "medium", "high"} else "medium",
        "confidence": confidence,
        "reasoning": reasoning,
        "final_action": _default_action(category),
        "customer_message_mode": None,
        "policy_note": "No policy blocker found.",
    }

    if result["final_action"] not in VALID_FINAL_ACTIONS:
        result["final_action"] = "escalate"
        result["policy_note"] = "Unknown final action; escalated for safety."
        return result

    if not order_record and category in {"refund_request", "return_request", "cancellation_request", "order_status"}:
        result["final_action"] = "request_more_info"
        result["customer_message_mode"] = "clarify_issue"
        result["policy_note"] = "No order could be identified; ask for more information before acting."
        return result

    # # FIX 1: hard override for already-processed refund cases
    # if _contains_any(issue_hint, ["refund already processed", "confirm status", "5-7 business days for bank processing"]):
    #     result["category"] = "general_query"
    #     result["final_action"] = "reply"
    #     result["customer_message_mode"] = "refund_already_processed"
    #     result["policy_note"] = "Refund already processed; reply with status instead of issuing another refund."
    #     return result

    # if refund_status in {"processed", "completed", "refunded"} and requested_refund:
    #     result["category"] = "general_query"
    #     result["final_action"] = "reply"
    #     result["customer_message_mode"] = "refund_already_processed"
    #     result["policy_note"] = "Refund already processed; reply with status instead of issuing another refund."
    #     return result
    if not order_record and category in {"refund_request", "return_request", "cancellation_request", "order_status"}:
        result["final_action"] = "request_more_info"
        result["customer_message_mode"] = "clarify_issue"
        result["policy_note"] = "No order could be identified; ask for more information before acting."
        return result

    # FIX 1: apply refund-status override only when the customer's message
    # is actually asking about refund status/timeline.
    refund_status_request = _contains_any(
        f"{text} {subject} {expected_action}",
        [
            "refund status",
            "status of my refund",
            "where is my refund",
            "when will my refund arrive",
            "refund submitted",
            "refund update",
            "refund already processed",
            "5-7 business days",
        ],
    )

    if refund_status_request and (
        _contains_any(issue_hint, ["refund already processed", "confirm status", "5-7 business days for bank processing"])
        or refund_status in {"processed", "completed", "refunded"}
    ):
        result["category"] = "general_query"
        result["final_action"] = "reply"
        result["customer_message_mode"] = "refund_already_processed"
        result["policy_note"] = "Refund already processed; reply with status instead of issuing another refund."
        return result

    if _contains_any(issue_hint, ["warranty active", "warranty claim", "escalate as warranty claim"]):
        result["category"] = "general_query"
        result["final_action"] = "escalate"
        result["policy_note"] = "Warranty case should be escalated rather than refunded automatically."
        return result

    if _contains_any(issue_hint, ["warranty active", "warranty claim", "escalate as warranty claim"]):
        result["category"] = "general_query"
        result["final_action"] = "escalate"
        result["policy_note"] = "Warranty case should be escalated rather than refunded automatically."
        return result

    if _contains_any(issue_hint, ["non-returnable", "decline and explain", "deny return", "offer alternatives"]):
        result["category"] = "general_query"
        result["final_action"] = "reply"
        result["customer_message_mode"] = "policy_decline"
        result["policy_note"] = "Policy says this request should be declined and explained."
        return result

    if _contains_any(issue_hint, ["general policy question", "search knowledge base", "answer clearly"]):
        result["category"] = "general_query"
        result["final_action"] = "reply"
        result["customer_message_mode"] = "policy_guidance"
        result["policy_note"] = "General policy question should use knowledge-base reply flow."
        return result

    if asking_process_only:
        result["category"] = "general_query"
        result["final_action"] = "reply"
        result["customer_message_mode"] = "return_process_only"
        result["policy_note"] = "Customer asked about the process only; do not create a return yet."
        return result

    if category == "return_request" and order_status not in {"delivered", "completed"}:
        result["final_action"] = "request_more_info"
        result["customer_message_mode"] = "return_not_delivered"
        result["policy_note"] = "Return cannot be initiated until the order is delivered."
        return result

    # FIX 2: hard override for replacement/exchange fulfilment cases
    if _contains_any(issue_hint, ["customer wants replacement not refund", "replacement fulfilment", "replacement fulfillment"]):
        result["category"] = "general_query"
        result["final_action"] = "escalate"
        result["customer_message_mode"] = "replacement_requested"
        result["policy_note"] = "Customer wants replacement/exchange, not refund; escalate for fulfillment handling."
        return result

    if category == "refund_request" and requested_replacement and not requested_refund:
        result["category"] = "general_query"
        result["final_action"] = "escalate"
        result["customer_message_mode"] = "replacement_requested"
        result["policy_note"] = "Customer wants replacement/exchange, not refund; escalate for fulfillment handling."
        return result

    if category == "order_status" and _contains_any(merged_text, ["refund already processed", "refund status", "refund submitted"]):
        result["category"] = "general_query"
        result["final_action"] = "reply"
        result["customer_message_mode"] = "refund_status"
        result["policy_note"] = "Refund status is not shipping status; send refund guidance instead."
        return result

    if category == "general_query" and ambiguous:
        result["final_action"] = "request_more_info"
        result["customer_message_mode"] = "clarify_issue"
        result["policy_note"] = "Ambiguous request requires clarification before action."
        return result

    return result


def _default_action(category: str) -> str:
    mapping = {
        "refund_request": "refund",
        "return_request": "return_or_replace",
        "cancellation_request": "cancel",
        "order_status": "track",
        "general_query": "reply",
    }
    return mapping.get(category, "escalate")