# app/agent.py

from __future__ import annotations

import asyncio
import inspect
import json
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple

from groq import AsyncGroq

try:
    from app.config import settings
    from app import tools
    from app.schemas import AgentDecision, Ticket, TicketResult, ToolCallRecord
    from app.policy_engine import evaluate_policy
except ModuleNotFoundError:
    from config import settings
    import tools
    from schemas import AgentDecision, Ticket, TicketResult, ToolCallRecord
    from policy_engine import evaluate_policy


ORDER_ID_PATTERN = re.compile(r"\bORD-?\d{3,10}\b", re.IGNORECASE)

VALID_CATEGORIES = {
    "refund_request",
    "return_request",
    "cancellation_request",
    "order_status",
    "general_query",
}
VALID_URGENCY: Tuple[str, ...] = ("low", "medium", "high")
VALID_ACTIONS = {
    "reply",
    "refund",
    "cancel",
    "track",
    "return_or_replace",
    "escalate",
    "request_more_info",
}

TOOL_ALIASES: Dict[str, Sequence[str]] = {
    "get_order": ("get_order",),
    "get_customer": ("get_customer",),
    "list_customer_orders": ("list_customer_orders",),
    "get_product": ("get_product",),
    "search_knowledge_base": ("search_knowledge_base",),
    "check_refund_eligibility": ("check_refund_eligibility",),
    "issue_refund": ("issue_refund",),
    "create_refund": ("create_refund",),
    "create_return": ("create_return",),
    "cancel_order": ("cancel_order",),
    "get_tracking": ("get_tracking",),
    "send_reply": ("send_reply",),
    "escalate": ("escalate",),
    "escalate_to_human": ("escalate_to_human", "escalate"),
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ticket_to_dict(ticket: Any) -> Dict[str, Any]:
    if isinstance(ticket, dict):
        return dict(ticket)
    if hasattr(ticket, "model_dump"):
        return ticket.model_dump()
    if hasattr(ticket, "dict"):
        return ticket.dict()
    if hasattr(ticket, "__dict__"):
        return dict(ticket.__dict__)
    return {"value": str(ticket)}


def _safe_dict(value: Any) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    if isinstance(value, dict):
        return json.loads(json.dumps(value, default=str))
    return {"value": str(value)}


def _normalize_order_id(value: Any) -> Optional[str]:
    if not value:
        return None
    text = str(value).strip().upper()
    match = ORDER_ID_PATTERN.search(text)
    if not match:
        return None
    oid = match.group(0).upper()
    if oid.startswith("ORD") and not oid.startswith("ORD-"):
        oid = oid.replace("ORD", "ORD-", 1)
    return oid


def _extract_order_ids(text: str) -> List[str]:
    if not text:
        return []
    found = ORDER_ID_PATTERN.findall(text)
    normalized: List[str] = []
    seen = set()
    for item in found:
        oid = _normalize_order_id(item)
        if oid and oid not in seen:
            seen.add(oid)
            normalized.append(oid)
    return normalized


def _normalize_category(value: Any) -> str:
    raw = str(value or "").strip().lower().replace("-", "_")
    alias_map = {
        "refund": "refund_request",
        "refund_request": "refund_request",
        "return": "return_request",
        "replace": "return_request",
        "replacement": "return_request",
        "exchange": "return_request",
        "damaged_item": "return_request",
        "wrong_item": "return_request",
        "wrong_size": "return_request",
        "return_request": "return_request",
        "cancel": "cancellation_request",
        "cancellation": "cancellation_request",
        "cancellation_request": "cancellation_request",
        "tracking": "order_status",
        "track": "order_status",
        "where_is_my_order": "order_status",
        "order_status": "order_status",
        "general": "general_query",
        "general_query": "general_query",
        "unknown": "general_query",
        "question": "general_query",
    }
    normalized = alias_map.get(raw, raw)
    return normalized if normalized in VALID_CATEGORIES else "general_query"


def _normalize_urgency(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if raw in VALID_URGENCY:
        return raw
    return "medium"


def _choose_action(category: str, resolvable: bool) -> Literal[
    "reply", "refund", "cancel", "track", "return_or_replace", "escalate", "request_more_info"
]:
    if not resolvable:
        return "escalate"
    mapping = {
        "refund_request": "refund",
        "return_request": "return_or_replace",
        "cancellation_request": "cancel",
        "order_status": "track",
        "general_query": "reply",
    }
    action = mapping.get(category, "escalate")
    return action if action in VALID_ACTIONS else "escalate"


class SupportAgent:
    def __init__(self) -> None:
        self.settings = settings
        self.client: Optional[AsyncGroq] = None
        if getattr(self.settings, "ENABLE_LLM_DECISION", False) and getattr(self.settings, "GROQ_API_KEY", ""):
            self.client = AsyncGroq(api_key=self.settings.GROQ_API_KEY)

    async def process_ticket(self, ticket: Any) -> TicketResult:
        raw = _ticket_to_dict(ticket)
        ticket_obj = ticket if isinstance(ticket, Ticket) else Ticket(**raw)
        tool_calls: List[ToolCallRecord] = []

        try:
            decision_payload = await self._decide(ticket_obj)

            category = _normalize_category(decision_payload.get("category"))
            confidence = float(decision_payload.get("confidence", 0.0) or 0.0)
            confidence = max(0.0, min(1.0, confidence))
            urgency = _normalize_urgency(decision_payload.get("urgency"))

            decision_source = str(decision_payload.get("decision_source") or "unknown")
            base_reasoning = str(decision_payload.get("reasoning") or "Ticket classified by agent.")
            reasoning = f"[source={decision_source}] {base_reasoning}"

            extracted_order_id = _normalize_order_id(
                decision_payload.get("extracted_order_id")
                or ticket_obj.order_id
                or (ticket_obj.extracted_order_ids[0] if ticket_obj.extracted_order_ids else None)
            )

            order_record = await self._resolve_order_record(
                ticket=ticket_obj,
                order_id=extracted_order_id,
                tool_calls=tool_calls,
            )
            if isinstance(order_record, list):
                order_record = order_record[0] if order_record and isinstance(order_record[0], dict) else None            

            resolved_order_id = _normalize_order_id(
                (order_record or {}).get("order_id") if isinstance(order_record, dict) else None
            ) or extracted_order_id

            policy = evaluate_policy(
                ticket=ticket_obj,
                decision={
                    "category": category,
                    "urgency": urgency,
                    "confidence": confidence,
                    "reasoning": base_reasoning,
                },
                order_record=order_record,
            )

            category = _normalize_category(policy.get("category") or category)
            urgency = _normalize_urgency(policy.get("urgency") or urgency)

            if policy.get("policy_note"):
                reasoning = f"{reasoning} | Policy: {policy.get('policy_note')}"

            outcome = await self._execute_policy(
                ticket=ticket_obj,
                category=category,
                urgency=urgency,
                confidence=confidence,
                reasoning=reasoning,
                order_record=order_record,
                resolved_order_id=resolved_order_id,
                tool_calls=tool_calls,
                forced_action=policy.get("final_action"),
                customer_message_mode=policy.get("customer_message_mode"),
            )

            decision = AgentDecision(
                category=category,
                urgency=outcome["urgency"],
                resolvable=outcome["status"] == "resolved",
                confidence=confidence,
                reasoning=reasoning,
                chosen_action=outcome["chosen_action"],
                extracted_order_id=resolved_order_id,
            )

            return TicketResult(
                ticket_id=ticket_obj.ticket_id,
                status=outcome["status"],
                decision=decision,
                tool_calls=tool_calls,
                customer_reply=outcome.get("customer_reply"),
                escalation_summary=outcome.get("escalation_summary"),
                refund_amount=outcome.get("refund_amount"),
                final_message=outcome.get("final_message"),
                resolved_order_id=resolved_order_id,
            )

        except Exception as exc:
            decision = AgentDecision(
                category="general_query",
                urgency="high",
                resolvable=False,
                confidence=0.0,
                reasoning=f"Ticket processing failed due to runtime error: {exc}",
                chosen_action="escalate",
                extracted_order_id=_normalize_order_id(ticket_obj.order_id),
            )
            return TicketResult(
                ticket_id=ticket_obj.ticket_id,
                status="failed",
                decision=decision,
                tool_calls=tool_calls,
                escalation_summary=f"Processing failure for {ticket_obj.ticket_id}: {exc}",
                final_message="Ticket processing failed and requires manual review.",
                resolved_order_id=_normalize_order_id(ticket_obj.order_id),
            )

    async def _decide(self, ticket: Ticket) -> Dict[str, Any]:
        if self.client is None:
            return self._fallback_decision(ticket)

        prompt = {
            "ticket_id": ticket.ticket_id,
            "source": ticket.source,
            "customer_email": ticket.customer_email,
            "subject": ticket.subject,
            "body": ticket.body,
            "order_id": ticket.order_id,
            "extracted_order_ids": ticket.extracted_order_ids,
            "tier": ticket.tier,
            "expected_action": ticket.expected_action,
            "created_at": ticket.created_at.isoformat() if ticket.created_at else None,
        }

        system_prompt = """
You are an e-commerce support triage agent.

Classify the ticket into exactly one category:
- refund_request
- return_request
- cancellation_request
- order_status
- general_query

Guidance:
- refund_request: explicit refund ask for eligible delivered defective/wrong/damaged item
- return_request: wrong size, wrong colour, replacement, exchange, broken item return flow
- cancellation_request: customer wants to cancel a new or processing order
- order_status: tracking, ETA, where is my order
- general_query: policy question, ambiguous, unsupported request, refund status question, or process-only question

Also produce:
- urgency: low|medium|high
- extracted_order_id: best single order id in format ORD-####
- confidence: 0 to 1
- reasoning: short explanation

Return strict JSON only:
{
  "category": "refund_request",
  "urgency": "medium",
  "confidence": 0.92,
  "reasoning": "short reason",
  "extracted_order_id": "ORD-1001"
}
""".strip()

        try:
            response = await self.client.chat.completions.create(
                model=self.settings.GROQ_MODEL or "llama-3.1-8b-instant",
                temperature=0.0,
                max_completion_tokens=250,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
                ],
            )
            content = response.choices[0].message.content or ""
            parsed = self._parse_llm_json(content)
            return {
                "category": _normalize_category(parsed.get("category")),
                "urgency": _normalize_urgency(parsed.get("urgency")),
                "confidence": float(parsed.get("confidence", 0.0) or 0.0),
                "reasoning": str(parsed.get("reasoning") or "LLM classification"),
                "extracted_order_id": _normalize_order_id(parsed.get("extracted_order_id")),
                "decision_source": "groq",
            }
        except Exception:
            return self._fallback_decision(ticket)

    def _parse_llm_json(self, content: str) -> Dict[str, Any]:
        text = (content or "").strip()

        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)

        try:
            return json.loads(text)
        except Exception:
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match:
                return json.loads(match.group(0))
            raise ValueError(f"LLM did not return valid JSON: {content}")

    def _fallback_decision(self, ticket: Ticket) -> Dict[str, Any]:
        text = ticket.text.lower()

        cancel_words = ("cancel", "cancellation", "stop my order", "cancel my new order", "i want to cancel")
        tracking_words = ("where is my order", "track", "tracking", "shipment", "shipping", "eta", "delayed")
        refund_words = ("refund", "money back", "full refund", "refund please")
        return_words = (
            "return",
            "replace",
            "replacement",
            "exchange",
            "wrong size",
            "wrong colour",
            "wrong color",
            "wrong item",
            "damaged",
            "broken",
            "defective",
            "stopped working",
        )

        if any(w in text for w in cancel_words):
            category = "cancellation_request"
        elif any(w in text for w in refund_words):
            category = "refund_request"
        elif any(w in text for w in return_words):
            category = "return_request"
        elif any(w in text for w in tracking_words):
            category = "order_status"
        else:
            category = "general_query"

        urgency = "high" if any(w in text for w in ("urgent", "asap", "immediately")) else "medium"

        return {
            "category": category,
            "urgency": urgency,
            "confidence": 0.62,
            "reasoning": "Fallback keyword classifier used because Groq decision was unavailable.",
            "extracted_order_id": _normalize_order_id(ticket.order_id) or (
                ticket.extracted_order_ids if ticket.extracted_order_ids else None
            ),
            "decision_source": "fallback",
        }

    async def _resolve_order_record(
        self,
        ticket: Ticket,
        order_id: Optional[str],
        tool_calls: List[ToolCallRecord],
    ) -> Optional[Dict[str, Any]]:
        if order_id:
            order = await self._call_tool(
                logical_tool="get_order",
                payload={"order_id": order_id},
                tool_calls=tool_calls,
                required=False,
            )
            if isinstance(order, dict):
                return order

        orders_payload = await self._call_tool(
            logical_tool="list_customer_orders",
            payload={"customer_email": ticket.customer_email},
            tool_calls=tool_calls,
            required=False,
        )

        orders = self._normalize_order_list(orders_payload)
        best = self._select_best_order(ticket, orders)
        if isinstance(best, dict):
            return best

        customer_payload = await self._call_tool(
            logical_tool="get_customer",
            payload={"customer_email": ticket.customer_email},
            tool_calls=tool_calls,
            required=False,
        )

        if isinstance(customer_payload, dict):
            customer_orders = self._normalize_order_list(customer_payload)
            best = self._select_best_order(ticket, customer_orders)
            if isinstance(best, dict):
                return best

        return None

    def _normalize_order_list(self, payload: Any) -> List[Dict[str, Any]]:
        if payload is None:
            return []

        if isinstance(payload, list):
            return [x for x in payload if isinstance(x, dict)]

        if isinstance(payload, dict):
            orders = payload.get("orders")
            if isinstance(orders, list):
                return [x for x in orders if isinstance(x, dict)]

            for key in ("items", "results", "data"):
                value = payload.get(key)
                if isinstance(value, list):
                    return [x for x in value if isinstance(x, dict)]

            if "order_id" in payload:
                return [payload]

        return []

    def _select_best_order(self, ticket: Ticket, orders: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not orders:
            return None

        text = ticket.text.lower()
        extracted = {str(x).upper() for x in (ticket.extracted_order_ids or [])}

        def score(order: Dict[str, Any]) -> Tuple[int, int]:
            s = 0
            oid = str(order.get("order_id") or "").upper()
            status = str(order.get("status") or "").lower()

            if ticket.order_id and oid == str(ticket.order_id).upper():
                s += 100
            if oid in extracted:
                s += 100

            if "cancel" in text and status in {"processing", "pending", "confirmed"}:
                s += 40
            if any(k in text for k in ("refund", "return", "broken", "damaged", "wrong", "defect")) and status in {"delivered", "completed"}:
                s += 30
            if any(k in text for k in ("track", "tracking", "where is my order", "eta")) and status in {"shipped", "processing", "delivered"}:
                s += 20

            searchable = " ".join(
                str(order.get(k, "")) for k in ("product_name", "product_title", "item_name", "title", "product_id", "sku")
            ).lower()
            words = [w for w in re.findall(r"[a-z0-9]+", text) if len(w) > 3]
            s += min(sum(1 for w in words if w in searchable), 10)

            delivered_days_ago = order.get("delivered_days_ago")
            if isinstance(delivered_days_ago, int):
                s += max(0, 10 - delivered_days_ago)

            has_created_at = 1 if order.get("created_at") else 0
            return (s, has_created_at)

        ranked = sorted(orders, key=score, reverse=True)
        best = ranked[0] if ranked else None
        return best if isinstance(best, dict) else None

    async def _execute_policy(
        self,
        ticket: Ticket,
        category: str,
        urgency: str,
        confidence: float,
        reasoning: str,
        order_record: Optional[Dict[str, Any]],
        resolved_order_id: Optional[str],
        tool_calls: List[ToolCallRecord],
        forced_action: Optional[str] = None,
        customer_message_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        action = forced_action or _choose_action(category, True)

        if action == "refund":
            return await self._handle_refund(ticket, category, urgency, confidence, reasoning, order_record, resolved_order_id, tool_calls)

        if action == "return_or_replace":
            return await self._handle_return(ticket, category, urgency, confidence, reasoning, order_record, resolved_order_id, tool_calls)

        if action == "cancel":
            return await self._handle_cancellation(ticket, category, urgency, confidence, reasoning, order_record, resolved_order_id, tool_calls)

        if action == "track":
            return await self._handle_order_status(ticket, category, urgency, confidence, reasoning, order_record, resolved_order_id, tool_calls)

        if action == "request_more_info":
            return await self._request_more_info(ticket, urgency, reasoning, resolved_order_id, tool_calls, customer_message_mode)

        if action == "reply":
            return await self._handle_general_query(
                ticket,
                category,
                urgency,
                confidence,
                reasoning,
                order_record,
                resolved_order_id,
                tool_calls,
                customer_message_mode,
            )

        return await self._escalate(
            ticket,
            category,
            urgency,
            confidence,
            reasoning,
            tool_calls,
            "Policy engine required human review for this request.",
            resolved_order_id,
        )

    async def _handle_refund(
        self,
        ticket: Ticket,
        category: str,
        urgency: str,
        confidence: float,
        reasoning: str,
        order_record: Optional[Dict[str, Any]],
        order_id: Optional[str],
        tool_calls: List[ToolCallRecord],
    ) -> Dict[str, Any]:
        if not order_id:
            return await self._escalate(
                ticket,
                category,
                urgency,
                confidence,
                reasoning,
                tool_calls,
                "Refund request could not be automated because no order could be identified.",
                None,
            )

        eligibility = await self._call_tool(
            logical_tool="check_refund_eligibility",
            payload={"order_id": order_id},
            tool_calls=tool_calls,
            required=False,
        )

        if not isinstance(eligibility, dict):
            return await self._escalate(
                ticket,
                category,
                urgency,
                confidence,
                reasoning,
                tool_calls,
                f"Refund eligibility could not be verified for {order_id}.",
                order_id,
            )

        if not eligibility.get("eligible", False):
            return await self._escalate(
                ticket,
                category,
                urgency,
                confidence,
                reasoning,
                tool_calls,
                str(eligibility.get("reason") or f"Refund request for {order_id} is not eligible."),
                order_id,
            )

        refund_amount = float(eligibility.get("refund_amount") or 0.0)
        refund_result = await self._call_tool(
            logical_tool="issue_refund",
            payload={"order_id": order_id, "amount": refund_amount},
            tool_calls=tool_calls,
            required=False,
        )

        if not isinstance(refund_result, dict):
            return await self._escalate(
                ticket,
                category,
                urgency,
                confidence,
                reasoning,
                tool_calls,
                f"Refund processing failed for {order_id}.",
                order_id,
            )

        customer_reply = (
            f"Hi, we’ve processed your refund for order {order_id}. "
            f"The refund amount is {refund_amount:.2f}. You will receive confirmation shortly."
        )

        await self._call_tool(
            logical_tool="send_reply",
            payload={"ticket_id": ticket.ticket_id, "message": customer_reply},
            tool_calls=tool_calls,
            required=False,
        )

        return {
            "status": "resolved",
            "urgency": urgency,
            "chosen_action": "refund",
            "customer_reply": customer_reply,
            "refund_amount": refund_amount,
            "final_message": f"Refund issued successfully for {order_id}.",
        }

    async def _handle_return(
        self,
        ticket: Ticket,
        category: str,
        urgency: str,
        confidence: float,
        reasoning: str,
        order_record: Optional[Dict[str, Any]],
        order_id: Optional[str],
        tool_calls: List[ToolCallRecord],
    ) -> Dict[str, Any]:
        if not order_id:
            return await self._escalate(
                ticket,
                category,
                urgency,
                confidence,
                reasoning,
                tool_calls,
                "Return or replacement request could not be automated because no order could be identified.",
                None,
            )

        return_result = await self._call_tool(
            logical_tool="create_return",
            payload={"order_id": order_id, "reason": ticket.expected_action or ticket.subject},
            tool_calls=tool_calls,
            required=False,
        )

        if not isinstance(return_result, dict):
            return await self._escalate(
                ticket,
                category,
                urgency,
                confidence,
                reasoning,
                tool_calls,
                f"Return or replacement workflow could not be created for {order_id}.",
                order_id,
            )

        customer_reply = (
            f"Hi, we’ve started the return or replacement process for order {order_id}. "
            f"You’ll receive the next steps shortly."
        )

        await self._call_tool(
            logical_tool="send_reply",
            payload={"ticket_id": ticket.ticket_id, "message": customer_reply},
            tool_calls=tool_calls,
            required=False,
        )

        return {
            "status": "resolved",
            "urgency": urgency,
            "chosen_action": "return_or_replace",
            "customer_reply": customer_reply,
            "final_message": f"Return or replacement initiated for {order_id}.",
        }

    async def _handle_cancellation(
        self,
        ticket: Ticket,
        category: str,
        urgency: str,
        confidence: float,
        reasoning: str,
        order_record: Optional[Dict[str, Any]],
        order_id: Optional[str],
        tool_calls: List[ToolCallRecord],
    ) -> Dict[str, Any]:
        if not order_id:
            return await self._escalate(
                ticket,
                category,
                urgency,
                confidence,
                reasoning,
                tool_calls,
                "Cancellation request could not be automated because no matching order was found.",
                None,
            )

        cancel_result = await self._call_tool(
            logical_tool="cancel_order",
            payload={"order_id": order_id, "reason": ticket.expected_action or ticket.subject},
            tool_calls=tool_calls,
            required=False,
        )

        if not isinstance(cancel_result, dict):
            return await self._escalate(
                ticket,
                category,
                urgency,
                confidence,
                reasoning,
                tool_calls,
                f"Cancellation could not be completed for {order_id}.",
                order_id,
            )

        customer_reply = f"Hi, your order {order_id} has been cancelled successfully."

        await self._call_tool(
            logical_tool="send_reply",
            payload={"ticket_id": ticket.ticket_id, "message": customer_reply},
            tool_calls=tool_calls,
            required=False,
        )

        return {
            "status": "resolved",
            "urgency": urgency,
            "chosen_action": "cancel",
            "customer_reply": customer_reply,
            "final_message": f"Cancellation completed for {order_id}.",
        }

    async def _handle_order_status(
        self,
        ticket: Ticket,
        category: str,
        urgency: str,
        confidence: float,
        reasoning: str,
        order_record: Optional[Dict[str, Any]],
        order_id: Optional[str],
        tool_calls: List[ToolCallRecord],
    ) -> Dict[str, Any]:
        if not order_id:
            return await self._escalate(
                ticket,
                category,
                urgency,
                confidence,
                reasoning,
                tool_calls,
                "Order status request could not be fulfilled because no order was identified.",
                None,
            )

        tracking = await self._call_tool(
            logical_tool="get_tracking",
            payload={"order_id": order_id},
            tool_calls=tool_calls,
            required=False,
        )

        if not isinstance(tracking, dict):
            return await self._escalate(
                ticket,
                category,
                urgency,
                confidence,
                reasoning,
                tool_calls,
                f"Tracking details were unavailable for {order_id}.",
                order_id,
            )

        status_text = (
            tracking.get("tracking_status")
            or tracking.get("message")
            or tracking.get("status")
            or "Tracking information is limited."
        )
        eta = tracking.get("estimated_delivery")
        customer_reply = f"Hi, here is the latest update for order {order_id}: {status_text}"
        if eta:
            customer_reply += f" Estimated delivery: {eta}."

        await self._call_tool(
            logical_tool="send_reply",
            payload={"ticket_id": ticket.ticket_id, "message": customer_reply},
            tool_calls=tool_calls,
            required=False,
        )

        return {
            "status": "resolved",
            "urgency": urgency,
            "chosen_action": "track",
            "customer_reply": customer_reply,
            "final_message": f"Tracking information shared for {order_id}.",
        }

    async def _handle_general_query(
        self,
        ticket: Ticket,
        category: str,
        urgency: str,
        confidence: float,
        reasoning: str,
        order_record: Optional[Dict[str, Any]],
        order_id: Optional[str],
        tool_calls: List[ToolCallRecord],
        customer_message_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        if customer_message_mode == "refund_already_processed":
            customer_reply = (
                f"Hi, your refund request for order {order_id or 'the order'} has already been processed. "
                "Please allow 5-7 business days for the refund to appear, depending on your bank."
            )
            await self._call_tool(
                logical_tool="send_reply",
                payload={"ticket_id": ticket.ticket_id, "message": customer_reply},
                tool_calls=tool_calls,
                required=False,
            )
            return {
                "status": "resolved",
                "urgency": urgency,
                "chosen_action": "reply",
                "customer_reply": customer_reply,
                "final_message": "Refund status guidance sent to customer.",
            }

        if customer_message_mode == "refund_status":
            customer_reply = (
                f"Hi, the refund for order {order_id or 'your order'} is being reviewed or processed. "
                "If it has already been approved, it may take 5-7 business days to reflect in your account."
            )
            await self._call_tool(
                logical_tool="send_reply",
                payload={"ticket_id": ticket.ticket_id, "message": customer_reply},
                tool_calls=tool_calls,
                required=False,
            )
            return {
                "status": "resolved",
                "urgency": urgency,
                "chosen_action": "reply",
                "customer_reply": customer_reply,
                "final_message": "Refund timeline guidance sent to customer.",
            }

        if customer_message_mode == "policy_decline":
            customer_reply = (
                "Hi, we reviewed your request and this item is not eligible for return or refund under the current policy. "
                "This may be due to the return window having expired or the item being non-returnable. "
                "If you believe there are exceptional circumstances, our support team can review it further."
            )
            await self._call_tool(
                logical_tool="send_reply",
                payload={"ticket_id": ticket.ticket_id, "message": customer_reply},
                tool_calls=tool_calls,
                required=False,
            )
            return {
                "status": "resolved",
                "urgency": urgency,
                "chosen_action": "reply",
                "customer_reply": customer_reply,
                "final_message": "Policy decline explanation sent to customer.",
            }

        if customer_message_mode == "return_process_only":
            customer_reply = (
                f"Hi, order {order_id or 'your order'} appears to be within the return window. "
                "If you want to proceed, please confirm whether you prefer a return, replacement, or refund, "
                "and we’ll guide you through the next steps."
            )
            await self._call_tool(
                logical_tool="send_reply",
                payload={"ticket_id": ticket.ticket_id, "message": customer_reply},
                tool_calls=tool_calls,
                required=False,
            )
            return {
                "status": "resolved",
                "urgency": urgency,
                "chosen_action": "reply",
                "customer_reply": customer_reply,
                "final_message": "Return-process guidance sent without initiating return.",
            }

        kb = await self._call_tool(
            logical_tool="search_knowledge_base",
            payload={"query": ticket.text},
            tool_calls=tool_calls,
            required=False,
        )

        top = None

        if isinstance(kb, dict):
            if isinstance(kb.get("results"), list) and kb["results"]:
                if isinstance(kb["results"][0], dict):
                    top = kb["results"][0]
            elif "content" in kb or "title" in kb:
                top = kb

        elif isinstance(kb, list) and kb:
            if isinstance(kb[0], dict):
                top = kb[0]

        if isinstance(top, dict):
            content = str(top.get("content") or top.get("answer") or "").strip()
            title = str(top.get("title") or top.get("source") or "").strip()

            if content:
                customer_reply = (
                    f"Hi, here’s the relevant policy guidance from {title}: {content}"
                    if title else f"Hi, here’s the relevant policy guidance: {content}"
                )

                await self._call_tool(
                    logical_tool="send_reply",
                    payload={"ticket_id": ticket.ticket_id, "message": customer_reply},
                    tool_calls=tool_calls,
                    required=False,
                )

                return {
                    "status": "resolved",
                    "urgency": urgency,
                    "chosen_action": "reply",
                    "customer_reply": customer_reply,
                    "final_message": "Policy guidance sent to customer.",
                }

        return await self._escalate(
            ticket,
            category,
            urgency,
            confidence,
            reasoning,
            tool_calls,
            "General support query requires human review.",
            order_id,
        )

    async def _request_more_info(
        self,
        ticket: Ticket,
        urgency: str,
        reasoning: str,
        order_id: Optional[str],
        tool_calls: List[ToolCallRecord],
        customer_message_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        if customer_message_mode == "return_not_delivered":
            customer_reply = (
                "Hi, we can help with that. Returns can only be started after delivery. "
                "Please reply once the order is delivered, or share more details if the issue is different."
            )
        else:
            customer_reply = (
                "Hi, I need a bit more information before I can proceed. "
                "Please share your order ID and a short description of the issue, "
                "and let us know whether you want a refund, replacement, return, or status update."
            )

        await self._call_tool(
            logical_tool="send_reply",
            payload={"ticket_id": ticket.ticket_id, "message": customer_reply},
            tool_calls=tool_calls,
            required=False,
        )

        return {
            "status": "escalated",
            "urgency": urgency,
            "chosen_action": "request_more_info",
            "customer_reply": customer_reply,
            "escalation_summary": f"More information requested before action for ticket {ticket.ticket_id}.",
            "final_message": "Requested more information from customer.",
        }

    async def _escalate(
        self,
        ticket: Ticket,
        category: str,
        urgency: str,
        confidence: float,
        reasoning: str,
        tool_calls: List[ToolCallRecord],
        summary: str,
        order_id: Optional[str],
    ) -> Dict[str, Any]:
        escalate_payload = {
            "ticket_id": ticket.ticket_id,
            "summary": summary,
            "priority": urgency,
            "order_id": order_id,
            "customer_email": ticket.customer_email,
            "intent": category,
            "reasoning": reasoning,
        }

        await self._call_tool(
            logical_tool="escalate_to_human",
            payload=escalate_payload,
            tool_calls=tool_calls,
            required=False,
        )

        return {
            "status": "escalated",
            "urgency": urgency,
            "chosen_action": "escalate",
            "customer_reply": "Hi, we’ve routed your request to a support specialist for manual handling. A human agent will follow up shortly.",
            "escalation_summary": summary,
            "final_message": "Escalated to human support.",
        }

    async def _call_tool(
        self,
        logical_tool: str,
        payload: Dict[str, Any],
        tool_calls: List[ToolCallRecord],
        required: bool = True,
    ) -> Optional[Any]:
        fn, actual_name = self._resolve_tool(logical_tool)
        if fn is None:
            if required:
                raise RuntimeError(f"Tool '{logical_tool}' not found in tools.py")
            return None

        last_error: Optional[Exception] = None
        max_retries = max(1, int(getattr(self.settings, "TOOL_MAX_RETRIES", 1)))

        for attempt in range(1, max_retries + 1):
            started = datetime.now(timezone.utc)
            try:
                if inspect.iscoroutinefunction(fn):
                    result = await asyncio.wait_for(
                        fn(**payload),
                        timeout=getattr(self.settings, "TOOL_TIMEOUT_SECONDS", 8),
                    )
                else:
                    result = await asyncio.wait_for(
                        asyncio.to_thread(fn, **payload),
                        timeout=getattr(self.settings, "TOOL_TIMEOUT_SECONDS", 8),
                    )

                ended = datetime.now(timezone.utc)
                tool_calls.append(
                    ToolCallRecord(
                        step=len(tool_calls) + 1,
                        tool_name=actual_name,
                        tool_input=_safe_dict(payload) or {},
                        tool_output=_safe_dict(result),
                        success=True,
                        error=None,
                        latency_ms=int((ended - started).total_seconds() * 1000),
                        retry_count=attempt - 1,
                    )
                )
                return result

            except Exception as exc:
                ended = datetime.now(timezone.utc)
                tool_calls.append(
                    ToolCallRecord(
                        step=len(tool_calls) + 1,
                        tool_name=actual_name,
                        tool_input=_safe_dict(payload) or {},
                        tool_output=None,
                        success=False,
                        error=str(exc),
                        latency_ms=int((ended - started).total_seconds() * 1000),
                        retry_count=attempt - 1,
                    )
                )
                last_error = exc

        if required and last_error:
            raise last_error
        return None

    def _resolve_tool(self, logical_tool: str) -> Tuple[Optional[Callable[..., Any]], str]:
        aliases = TOOL_ALIASES.get(logical_tool, (logical_tool,))
        for name in aliases:
            candidate = getattr(tools, name, None)
            if callable(candidate):
                return candidate, name
        return None, logical_tool

    async def healthcheck(self) -> Dict[str, Any]:
        return {
            "llm_enabled": bool(getattr(self.settings, "ENABLE_LLM_DECISION", False)),
            "groq_ready": self.client is not None,
            "groq_model": getattr(self.settings, "GROQ_MODEL", None),
            "tool_timeout_seconds": getattr(self.settings, "TOOL_TIMEOUT_SECONDS", None),
            "tool_max_retries": getattr(self.settings, "TOOL_MAX_RETRIES", None),
        }


Agent = SupportAgent