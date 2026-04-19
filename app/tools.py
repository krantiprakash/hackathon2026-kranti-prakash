# app/tools.py

from __future__ import annotations

import copy
import json
import random
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from app.config import settings
except ModuleNotFoundError:
    from config import settings


class ToolFailure(Exception):
    pass


class GuardrailViolation(Exception):
    pass


ORDER_ID_PATTERN = re.compile(r"\bORD-?\d{3,10}\b", re.IGNORECASE)

STATE_LOCK = threading.RLock()
STATE_INITIALIZED = False

ORDERS: Dict[str, Dict[str, Any]] = {}
CUSTOMERS: Dict[str, Dict[str, Any]] = {}
PRODUCTS: Dict[str, Dict[str, Any]] = {}

REFUND_CHECKED_ORDERS: set[str] = set()
REPLIES: List[Dict[str, Any]] = []
ESCALATIONS: List[Dict[str, Any]] = []
RETURNS: List[Dict[str, Any]] = []
REFUNDS: List[Dict[str, Any]] = []

KNOWLEDGE_BASE: List[Dict[str, Any]] = [
    {
        "id": "KB1",
        "title": "Refund policy",
        "content": "Refunds are allowed within 7 days of delivery for damaged, defective, or wrong items.",
    },
    {
        "id": "KB2",
        "title": "Shipping delay policy",
        "content": "Customers may be informed of the latest ETA when an order is still in shipped or processing state.",
    },
    {
        "id": "KB3",
        "title": "Warranty support",
        "content": "Electronics carry a standard 1 year warranty unless stated otherwise.",
    },
    {
        "id": "KB4",
        "title": "Cancellation policy",
        "content": "Orders in processing can be cancelled automatically; shipped and delivered orders usually require escalation.",
    },
    {
        "id": "KB5",
        "title": "Delivered but not received",
        "content": "If a package is marked delivered but the customer reports non-receipt, escalate for human investigation.",
    },
    {
        "id": "KB6",
        "title": "Return and replacement policy",
        "content": "Wrong size, wrong colour, broken, and defective items may be routed to return or replacement handling.",
    },
]

PRODUCT_HINTS: List[Dict[str, Any]] = [
    {"keywords": ["headphone", "earbud", "earbuds"], "name": "Headphones", "category": "electronics", "warranty_days": 365, "price": 499.0},
    {"keywords": ["watch", "smart watch", "smartwatch"], "name": "Smart Watch", "category": "electronics", "warranty_days": 365, "price": 899.0},
    {"keywords": ["coffee maker"], "name": "Coffee Maker", "category": "home_appliance", "warranty_days": 365, "price": 799.0},
    {"keywords": ["lamp"], "name": "Desk Lamp", "category": "home_decor", "warranty_days": 90, "price": 249.0},
    {"keywords": ["laptop stand"], "name": "Laptop Stand", "category": "accessories", "warranty_days": 90, "price": 349.0},
    {"keywords": ["speaker", "bluetooth speaker"], "name": "Bluetooth Speaker", "category": "electronics", "warranty_days": 365, "price": 649.0},
    {"keywords": ["shoe", "shoes", "running shoes"], "name": "Running Shoes", "category": "fashion", "warranty_days": 30, "price": 1599.0},
    {"keywords": ["fan", "table fan"], "name": "Table Fan", "category": "home_appliance", "warranty_days": 180, "price": 849.0},
    {"keywords": ["mouse", "wireless mouse"], "name": "Wireless Mouse", "category": "electronics", "warranty_days": 365, "price": 429.0},
    {"keywords": ["wallet"], "name": "Leather Wallet", "category": "accessories", "warranty_days": 90, "price": 1099.0},
    {"keywords": ["mug"], "name": "Ceramic Mug", "category": "kitchen", "warranty_days": 30, "price": 379.0},
    {"keywords": ["bottle", "water bottle"], "name": "Water Bottle", "category": "lifestyle", "warranty_days": 30, "price": 699.0},
    {"keywords": ["backpack"], "name": "Backpack", "category": "accessories", "warranty_days": 90, "price": 349.0},
    {"keywords": ["air fryer"], "name": "Air Fryer", "category": "home_appliance", "warranty_days": 365, "price": 1399.0},
    {"keywords": ["mixer", "grinder", "mixer grinder"], "name": "Mixer Grinder", "category": "home_appliance", "warranty_days": 365, "price": 999.0},
    {"keywords": ["clock", "wall clock"], "name": "Wall Clock", "category": "home_decor", "warranty_days": 90, "price": 549.0},
]

DEFAULT_PRODUCT = {
    "name": "General Product",
    "category": "general_merchandise",
    "warranty_days": 30,
    "price": 299.0,
}


def _sleep() -> None:
    time.sleep(getattr(settings, "MOCK_TOOL_DELAY_SEC", 0.1))


def maybe_fail(tool_name: str) -> None:
    if not getattr(settings, "ENABLE_MOCK_FAILURES", False):
        return

    roll = random.random()

    if roll < 0.04:
        raise ToolFailure(f"{tool_name} timeout simulated")

    if roll < 0.08:
        raise ToolFailure(f"{tool_name} malformed response simulated")


def _copy(data: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(data)


def _normalize_email(email: Optional[str]) -> Optional[str]:
    if not email:
        return None
    return str(email).strip().lower()


def _normalize_order_id(order_id: Optional[str]) -> Optional[str]:
    if not order_id:
        return None
    text = str(order_id).strip().upper()
    match = ORDER_ID_PATTERN.search(text)
    if not match:
        return None
    cleaned = match.group(0).upper().replace("ORD", "ORD").replace("--", "-")
    if cleaned.startswith("ORD") and not cleaned.startswith("ORD-"):
        cleaned = cleaned.replace("ORD", "ORD-", 1)
    return cleaned


def _extract_order_id(text: str) -> Optional[str]:
    if not text:
        return None
    match = ORDER_ID_PATTERN.search(text)
    if not match:
        return None
    return _normalize_order_id(match.group(0))


def _safe_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip()
    try:
        if text.endswith("Z"):
            text = text.replace("Z", "+00:00")
        return datetime.fromisoformat(text)
    except Exception:
        return None


def _format_eta(created_at: Optional[datetime], days_ahead: int) -> Optional[str]:
    if not created_at:
        return None
    eta = created_at + timedelta(days=days_ahead)
    return eta.date().isoformat()


def _slugify(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9]+", "_", value.strip().upper())
    value = re.sub(r"_+", "_", value).strip("_")
    return value or "GENERIC"


def _make_product_id(name: str) -> str:
    return f"PROD-{_slugify(name)}"


def _name_from_email(email: str) -> str:
    local = email.split("@")[0]
    parts = re.split(r"[._\-+]+", local)
    return " ".join(part.capitalize() for part in parts if part) or "Customer"


def _tier_from_ticket(raw_tier: Any) -> str:
    try:
        tier_num = int(raw_tier)
    except Exception:
        return "standard"
    if tier_num >= 3:
        return "vip"
    if tier_num == 2:
        return "priority"
    return "standard"


def _infer_product(text: str) -> Dict[str, Any]:
    haystack = (text or "").lower()
    for item in PRODUCT_HINTS:
        if any(keyword in haystack for keyword in item["keywords"]):
            product = {
                "product_id": _make_product_id(item["name"]),
                "name": item["name"],
                "category": item["category"],
                "warranty_days": item["warranty_days"],
                "price": item["price"],
            }
            return product

    return {
        "product_id": _make_product_id(DEFAULT_PRODUCT["name"]),
        "name": DEFAULT_PRODUCT["name"],
        "category": DEFAULT_PRODUCT["category"],
        "warranty_days": DEFAULT_PRODUCT["warranty_days"],
        "price": DEFAULT_PRODUCT["price"],
    }


def _infer_status(subject: str, body: str, expected_action: Optional[str]) -> str:
    text = f"{subject}\n{body}\n{expected_action or ''}".lower()

    if any(word in text for word in ["cancel", "cancellation", "new order"]):
        return "processing"

    if any(word in text for word in ["where is my order", "tracking", "shipment", "shipped", "eta"]):
        return "shipped"

    if any(word in text for word in ["delivered", "received", "broken", "damaged", "defective", "wrong", "refund", "return", "stopped working"]):
        return "delivered"

    return "processing"


def _infer_delivered_days_ago(subject: str, body: str) -> Optional[int]:
    text = f"{subject}\n{body}".lower()

    if any(phrase in text for phrase in ["today", "just delivered"]):
        return 0
    if "yesterday" in text:
        return 1
    if any(phrase in text for phrase in ["after a week", "one week", "7 days"]):
        return 7
    if "last month" in text:
        return 30
    if any(phrase in text for phrase in ["last week", "few days", "3 days", "two days", "2 days"]):
        return 3
    if any(word in text for word in ["broken", "damaged", "wrong", "refund", "return", "stopped working", "delivered"]):
        return 3
    return None


def _candidate_dataset_dirs() -> List[Path]:
    candidates: List[Path] = []

    for value in [
        getattr(settings, "DATA_DIR", None),
        getattr(settings, "BASE_DIR", None) / "dataset" if getattr(settings, "BASE_DIR", None) else None,
        getattr(settings, "BASE_DIR", None) / "data" if getattr(settings, "BASE_DIR", None) else None,
        Path.cwd() / "dataset",
        Path.cwd() / "data",
    ]:
        if value is None:
            continue
        path = Path(value)
        if path not in candidates:
            candidates.append(path)

    return candidates


def _ticket_files() -> List[Path]:
    filenames = ["email_tickets.json", "ticket_queue.json"]
    files: List[Path] = []

    for directory in _candidate_dataset_dirs():
        for filename in filenames:
            path = directory / filename
            if path.exists() and path.is_file():
                files.append(path)

    unique: List[Path] = []
    seen = set()
    for path in files:
        resolved = str(path.resolve())
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return unique


def _read_ticket_rows() -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for path in _ticket_files():
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)

        if isinstance(data, list):
            rows.extend([item for item in data if isinstance(item, dict)])
        elif isinstance(data, dict):
            if isinstance(data.get("tickets"), list):
                rows.extend([item for item in data["tickets"] if isinstance(item, dict)])
    return rows


def _bootstrap_state() -> None:
    global STATE_INITIALIZED

    with STATE_LOCK:
        if STATE_INITIALIZED:
            return

        ORDERS.clear()
        CUSTOMERS.clear()
        PRODUCTS.clear()
        REFUND_CHECKED_ORDERS.clear()
        REPLIES.clear()
        ESCALATIONS.clear()
        RETURNS.clear()
        REFUNDS.clear()

        rows = _read_ticket_rows()

        for row in rows:
            subject = str(row.get("subject") or "").strip()
            body = str(row.get("body") or row.get("message") or "").strip()
            text = f"{subject}\n{body}"

            customer_email = _normalize_email(row.get("customer_email") or row.get("email"))
            if not customer_email:
                continue

            product = _infer_product(text)
            PRODUCTS[product["product_id"]] = _copy(product)

            customer = CUSTOMERS.setdefault(
                customer_email,
                {
                    "email": customer_email,
                    "name": _name_from_email(customer_email),
                    "tier": _tier_from_ticket(row.get("tier")),
                    "support_tier": row.get("tier"),
                    "total_orders": 0,
                    "order_ids": [],
                },
            )

            order_id = _normalize_order_id(row.get("order_id")) or _extract_order_id(
                f"{subject}\n{body}\n{row.get('expected_action') or ''}"
            )

            if not order_id:
                continue

            created_at = _safe_dt(row.get("created_at"))
            status = _infer_status(subject, body, row.get("expected_action"))
            delivered_days_ago = _infer_delivered_days_ago(subject, body) if status == "delivered" else None
            estimated_delivery = _format_eta(created_at, 3 if status == "shipped" else 2) if status in {"processing", "shipped"} else None

            base_order = {
                "order_id": order_id,
                "customer_email": customer_email,
                "product_id": product["product_id"],
                "product_name": product["name"],
                "status": status,
                "price": float(product["price"]),
                "delivered_days_ago": delivered_days_ago,
                "tracking_id": f"TRK-{order_id.split('-')[-1]}",
                "estimated_delivery": estimated_delivery,
                "created_at": row.get("created_at"),
                "source_ticket_id": row.get("ticket_id"),
                "issue_hint": (row.get("expected_action") or "").strip(),
                "refund_status": None,
                "return_status": None,
            }

            existing = ORDERS.get(order_id)
            if existing is None:
                ORDERS[order_id] = base_order
            else:
                merged = _copy(existing)
                for key, value in base_order.items():
                    if merged.get(key) in (None, "", [], {}) and value not in (None, "", [], {}):
                        merged[key] = value
                    if key == "status" and merged.get("status") == "processing" and value in {"shipped", "delivered"}:
                        merged[key] = value
                ORDERS[order_id] = merged

            if order_id not in customer["order_ids"]:
                customer["order_ids"].append(order_id)
                customer["total_orders"] = len(customer["order_ids"])

        STATE_INITIALIZED = True


def _ensure_bootstrapped() -> None:
    if not STATE_INITIALIZED:
        _bootstrap_state()


def get_order(order_id: str) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("get_order")

    normalized = _normalize_order_id(order_id)
    if not normalized or normalized not in ORDERS:
        raise ToolFailure(f"order not found: {order_id}")

    order = _copy(ORDERS[normalized])

    if getattr(settings, "ENABLE_MOCK_FAILURES", False) and random.random() < 0.03:
        order.pop("status", None)

    return order


def get_customer(email: Optional[str] = None, customer_email: Optional[str] = None) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("get_customer")

    normalized_email = _normalize_email(customer_email or email)
    if not normalized_email or normalized_email not in CUSTOMERS:
        raise ToolFailure(f"customer not found: {customer_email or email}")

    customer = _copy(CUSTOMERS[normalized_email])
    customer["orders"] = [_copy(ORDERS[oid]) for oid in customer.get("order_ids", []) if oid in ORDERS]

    if getattr(settings, "ENABLE_MOCK_FAILURES", False) and random.random() < 0.03:
        customer.pop("tier", None)

    return customer


def list_customer_orders(customer_email: Optional[str] = None, email: Optional[str] = None) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("list_customer_orders")

    normalized_email = _normalize_email(customer_email or email)
    if not normalized_email or normalized_email not in CUSTOMERS:
        raise ToolFailure(f"customer not found: {customer_email or email}")

    customer = CUSTOMERS[normalized_email]
    orders = [_copy(ORDERS[oid]) for oid in customer.get("order_ids", []) if oid in ORDERS]

    return {
        "customer_email": normalized_email,
        "orders": orders,
        "count": len(orders),
    }


def get_product(product_id: str) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("get_product")

    if product_id not in PRODUCTS:
        raise ToolFailure(f"product not found: {product_id}")

    product = _copy(PRODUCTS[product_id])

    if getattr(settings, "ENABLE_MOCK_FAILURES", False) and random.random() < 0.03:
        product.pop("category", None)

    return product


def search_knowledge_base(query: str) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("search_knowledge_base")

    query_lower = (query or "").lower().strip()

    keyword_map = {
        "refund": ["refund", "return", "damaged", "defective", "wrong item", "broken"],
        "tracking": ["tracking", "shipped", "delay", "shipment", "eta", "where is my order"],
        "cancellation": ["cancel", "cancellation", "processing"],
        "delivery": ["delivered", "not received", "missing"],
        "warranty": ["warranty", "broken", "stopped working"],
    }

    matched_terms = set()
    for terms in keyword_map.values():
        for term in terms:
            if term in query_lower:
                matched_terms.add(term)

    results = []
    for item in KNOWLEDGE_BASE:
        haystack = f"{item['title']} {item['content']}".lower()
        if query_lower in haystack or any(term in haystack for term in matched_terms):
            results.append(dict(item))

    if not results:
        results = [{
            "id": "KB0",
            "title": "General support guidance",
            "content": "Use order, customer, and policy context to decide whether to reply autonomously or escalate.",
        }]

    return {
        "query": query,
        "results": results[:3],
        "count": len(results[:3]),
    }


def check_refund_eligibility(order_id: str) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("check_refund_eligibility")

    normalized = _normalize_order_id(order_id)
    if not normalized or normalized not in ORDERS:
        raise ToolFailure(f"order not found: {order_id}")

    order = ORDERS[normalized]
    delivered_days_ago = order.get("delivered_days_ago")
    status = order.get("status")
    issue_hint = str(order.get("issue_hint") or "").lower()

    eligible = (
        status == "delivered"
        and delivered_days_ago is not None
        and delivered_days_ago <= 7
    ) or (
        status == "delivered"
        and any(term in issue_hint for term in ["refund", "damaged", "defect", "wrong", "broken"])
    )

    with STATE_LOCK:
        REFUND_CHECKED_ORDERS.add(normalized)

    return {
        "order_id": normalized,
        "eligible": bool(eligible),
        "reason": (
            "Delivered within the refund window or matched a refund-eligible issue."
            if eligible
            else "Order is outside the refund window or not yet delivered."
        ),
        "refund_amount": float(order.get("price") or 0.0) if eligible else 0.0,
    }


def issue_refund(order_id: str, amount: float) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("issue_refund")

    normalized = _normalize_order_id(order_id)
    if not normalized:
        raise ToolFailure(f"order not found: {order_id}")

    with STATE_LOCK:
        if normalized not in REFUND_CHECKED_ORDERS:
            raise GuardrailViolation("Refund attempted before eligibility check")

        if normalized not in ORDERS:
            raise ToolFailure(f"order not found: {order_id}")

        ORDERS[normalized]["refund_status"] = "processed"

        refund = {
            "order_id": normalized,
            "refund_id": f"RF-{normalized.split('-')[-1]}-{int(float(amount))}",
            "refund_issued": True,
            "amount": float(amount),
            "status": "processed",
            "message": "Refund issued successfully.",
        }
        REFUNDS.append(_copy(refund))
        return refund


def create_refund(order_id: str, reason: Optional[str] = None, amount: Optional[float] = None) -> Dict[str, Any]:
    eligibility = check_refund_eligibility(order_id)
    if not eligibility["eligible"]:
        raise ToolFailure(eligibility["reason"])
    final_amount = float(amount if amount is not None else eligibility["refund_amount"])
    result = issue_refund(order_id, final_amount)
    result["reason"] = reason
    return result


def create_return(order_id: str, reason: Optional[str] = None) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("create_return")

    normalized = _normalize_order_id(order_id)
    if not normalized or normalized not in ORDERS:
        raise ToolFailure(f"order not found: {order_id}")

    order = ORDERS[normalized]
    if order.get("status") != "delivered":
        raise ToolFailure("Return can only be created for delivered orders")

    with STATE_LOCK:
        order["return_status"] = "initiated"
        result = {
            "order_id": normalized,
            "return_id": f"RT-{normalized.split('-')[-1]}",
            "status": "initiated",
            "reason": reason or "Customer requested return or replacement.",
            "message": "Return or replacement process created successfully.",
        }
        RETURNS.append(_copy(result))
        return result


def cancel_order(order_id: str, reason: Optional[str] = None) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("cancel_order")

    normalized = _normalize_order_id(order_id)
    if not normalized or normalized not in ORDERS:
        raise ToolFailure(f"order not found: {order_id}")

    with STATE_LOCK:
        order = ORDERS[normalized]
        status = str(order.get("status") or "").lower()

        if status not in {"processing", "pending", "confirmed"}:
            raise ToolFailure(f"order {normalized} is not cancellable in current status: {status}")

        order["status"] = "cancelled"

        return {
            "order_id": normalized,
            "cancelled": True,
            "status": "cancelled",
            "reason": reason or "Customer requested cancellation.",
            "message": "Order cancelled successfully.",
        }


def get_tracking(order_id: str) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("get_tracking")

    normalized = _normalize_order_id(order_id)
    if not normalized or normalized not in ORDERS:
        raise ToolFailure(f"order not found: {order_id}")

    order = ORDERS[normalized]
    status = order.get("status")

    tracking_status_map = {
        "processing": "Your order is being prepared for shipment.",
        "shipped": "Your order is in transit.",
        "delivered": "Your order has been delivered.",
        "cancelled": "Your order has been cancelled.",
    }

    return {
        "order_id": normalized,
        "tracking_id": order.get("tracking_id"),
        "status": status,
        "tracking_status": tracking_status_map.get(status, "Tracking information is limited."),
        "estimated_delivery": order.get("estimated_delivery"),
    }


def send_reply(ticket_id: str, message: str) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("send_reply")

    result = {
        "ticket_id": ticket_id,
        "sent": True,
        "channel": "customer_support",
        "message": message,
    }

    with STATE_LOCK:
        REPLIES.append(_copy(result))

    return result


def escalate(ticket_id: str, summary: str, priority: str) -> Dict[str, Any]:
    _ensure_bootstrapped()
    _sleep()
    maybe_fail("escalate")

    result = {
        "ticket_id": ticket_id,
        "escalated": True,
        "priority": priority,
        "summary": summary,
        "queue": "human_support",
    }

    with STATE_LOCK:
        ESCALATIONS.append(_copy(result))

    return result


def escalate_to_human(
    ticket_id: str,
    summary: str,
    priority: str = "medium",
    order_id: Optional[str] = None,
    customer_email: Optional[str] = None,
    intent: Optional[str] = None,
    reasoning: Optional[str] = None,
) -> Dict[str, Any]:
    result = escalate(ticket_id=ticket_id, summary=summary, priority=priority)
    if order_id:
        result["order_id"] = _normalize_order_id(order_id)
    if customer_email:
        result["customer_email"] = _normalize_email(customer_email)
    if intent:
        result["intent"] = intent
    if reasoning:
        result["reasoning"] = reasoning
    return result


def refresh_state() -> Dict[str, Any]:
    global STATE_INITIALIZED
    with STATE_LOCK:
        STATE_INITIALIZED = False
    _bootstrap_state()
    return {
        "refreshed": True,
        "orders": len(ORDERS),
        "customers": len(CUSTOMERS),
        "products": len(PRODUCTS),
    }


def main() -> None:
    print("\n=== TOOLS CHECK ===")

    try:
        refresh_state()

        if not ORDERS:
            print("No dataset-backed orders were loaded. Check dataset/email_tickets.json and dataset/ticket_queue.json.")
            print("TOOLS STATUS: PARTIAL")
            return

        first_order_id = sorted(ORDERS.keys())[0]
        first_order = get_order(first_order_id)
        print("get_order OK:", first_order)

        first_customer_email = first_order["customer_email"]
        customer = get_customer(first_customer_email)
        print("get_customer OK:", customer)

        customer_orders = list_customer_orders(first_customer_email)
        print("list_customer_orders OK:", customer_orders)

        product = get_product(first_order["product_id"])
        print("get_product OK:", product)

        kb = search_knowledge_base("refund damaged item")
        print("search_knowledge_base OK:", kb)

        tracking = get_tracking(first_order_id)
        print("get_tracking OK:", tracking)

        if first_order.get("status") == "delivered":
            eligibility = check_refund_eligibility(first_order_id)
            print("check_refund_eligibility OK:", eligibility)

            if eligibility["eligible"]:
                refund = issue_refund(first_order_id, eligibility["refund_amount"])
                print("issue_refund OK:", refund)

        reply = send_reply("TKT-CHECK", "Your request has been reviewed.")
        print("send_reply OK:", reply)

        esc = escalate("TKT-CHECK-2", "Need human support for an edge case.", "high")
        print("escalate OK:", esc)

        print("TOOLS STATUS: OK")

    except GuardrailViolation as e:
        print("GUARDRAIL ERROR:", str(e))
    except ToolFailure as e:
        print("TOOL FAILURE:", str(e))
    except Exception as e:
        print("UNEXPECTED ERROR:", str(e))


if __name__ == "__main__":
    main()