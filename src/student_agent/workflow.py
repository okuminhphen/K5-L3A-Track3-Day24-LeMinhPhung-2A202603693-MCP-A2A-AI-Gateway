"""Multi-agent L3A complaint investigation workflow over MCP Evidence Gateway.

Agents and strict tool ownership:
- coordinator: parses complaint intent, assigns tasks, merges specialist findings.
- order-agent: calls ``get_order`` and ``get_order_items``.
- payment-agent: calls ``get_payments``.
- shipment-agent: calls ``get_shipment``.
- refund-agent: calls ``get_refunds``.
- policy-agent: calls ``get_policy`` and records ``policy_decided``.
- verifier: calls no tools; validates output invariants and emits ``verification_completed``.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .resilience import ResilientGateway
from .trace import TraceWriter

PAYMENT_KEYWORDS = (
    "charge",
    "charged",
    "payment",
    "payments",
    "twice",
    "double",
    "extra",
    "more than",
    "price",
    "amount",
    "statement",
    "card",
)
DELIVERY_KEYWORDS = (
    "late",
    "promised",
    "arrived",
    "deliver",
    "delivery",
    "package",
    "never received",
)
REFUND_KEYWORDS = ("refund", "haven't received my refund", "where is the refund")


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.strip().replace("T", " ").replace("Z", "")
    return datetime.fromisoformat(normalized)


def _classify_intent(message: str) -> str:
    """Rule-based preliminary intent from customer text (never treated as fact)."""
    lower = message.lower()
    if any(k in lower for k in DELIVERY_KEYWORDS):
        return "delivery"
    if any(k in lower for k in PAYMENT_KEYWORDS):
        return "payment"
    if any(k in lower for k in REFUND_KEYWORDS):
        return "refund"
    return "generic"


def _round_brl(amount: float) -> float:
    return round(max(0.0, float(amount)), 2)


class _TraceHelper:
    """Emit structured workflow events while tracking every consumed evidence ref."""

    def __init__(self, case_id: str, trace: TraceWriter) -> None:
        self.case_id = case_id
        self.trace = trace
        self.received_refs: set[str] = set()
        self.consumed_refs: set[str] = set()

    def assign(self, target: str, decision_code: str) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="task_assigned",
            actor="coordinator",
            target=target,
            decision_code=decision_code,
        )

    def consumed(self, actor: str, tool_name: str, evidence: dict[str, Any]) -> str:
        ref = str(evidence["evidence_ref"])
        self.received_refs.add(ref)
        self.consumed_refs.add(ref)
        self.trace.emit(
            case_id=self.case_id,
            event_type="tool_result_consumed",
            actor=actor,
            tool_name=tool_name,
            evidence_refs=[ref],
        )
        return ref

    def handoff(self, actor: str, decision_code: str) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="handoff",
            actor=actor,
            target="coordinator",
            decision_code=decision_code,
        )

    def policy_decided(self, decision_code: str, evidence_refs: list[str]) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="policy_decided",
            actor="policy-agent",
            decision_code=decision_code,
            evidence_refs=evidence_refs,
        )


async def _order_agent_lookup(
    cid: str,
    order_id: str,
    gateway: ResilientGateway,
    th: _TraceHelper,
) -> tuple[dict[str, Any], str]:
    th.assign("order-agent", "LOOKUP_ORDER")
    order_ev = await gateway.call("get_order", case_id=cid, order_id=order_id)
    order_ref = th.consumed("order-agent", "get_order", order_ev)
    order_data = order_ev["data"]
    found = order_data.get("found", True)
    th.handoff("order-agent", "ORDER_FOUND" if found else "ORDER_NOT_FOUND")
    return order_data, order_ref


async def _order_agent_items(
    cid: str,
    order_id: str,
    gateway: ResilientGateway,
    th: _TraceHelper,
) -> tuple[list[dict[str, Any]], str]:
    th.assign("order-agent", "LOOKUP_ORDER_ITEMS")
    items_ev = await gateway.call("get_order_items", case_id=cid, order_id=order_id)
    items_ref = th.consumed("order-agent", "get_order_items", items_ev)
    items = list(items_ev["data"].get("items", []))
    th.handoff("order-agent", "ITEMS_FOUND" if items else "ITEMS_EMPTY")
    return items, items_ref


async def _payment_agent_check(
    cid: str,
    order_id: str,
    gateway: ResilientGateway,
    th: _TraceHelper,
) -> tuple[list[dict[str, Any]], str]:
    th.assign("payment-agent", "CHECK_PAYMENTS")
    pay_ev = await gateway.call("get_payments", case_id=cid, order_id=order_id)
    pay_ref = th.consumed("payment-agent", "get_payments", pay_ev)
    payments = list(pay_ev["data"].get("payments", []))
    th.handoff("payment-agent", "PAYMENTS_RETRIEVED")
    return payments, pay_ref


async def _shipment_agent_check(
    cid: str,
    order_id: str,
    gateway: ResilientGateway,
    th: _TraceHelper,
) -> tuple[dict[str, Any], str]:
    th.assign("shipment-agent", "CHECK_SHIPMENT")
    ship_ev = await gateway.call("get_shipment", case_id=cid, order_id=order_id)
    ship_ref = th.consumed("shipment-agent", "get_shipment", ship_ev)
    ship_data = ship_ev["data"]
    found = ship_data.get("found", True)
    th.handoff("shipment-agent", "SHIPMENT_FOUND" if found else "SHIPMENT_NOT_FOUND")
    return ship_data, ship_ref


async def _refund_agent_check(
    cid: str,
    order_id: str,
    gateway: ResilientGateway,
    th: _TraceHelper,
) -> tuple[list[dict[str, Any]], str]:
    th.assign("refund-agent", "CHECK_REFUNDS")
    ref_ev = await gateway.call("get_refunds", case_id=cid, order_id=order_id)
    ref_ref = th.consumed("refund-agent", "get_refunds", ref_ev)
    refunds = list(ref_ev["data"].get("refunds", []))
    th.handoff("refund-agent", "REFUNDS_FOUND" if refunds else "NO_REFUNDS")
    return refunds, ref_ref


async def _policy_agent_check(
    cid: str,
    topic: str,
    decision_code: str,
    gateway: ResilientGateway,
    th: _TraceHelper,
) -> tuple[dict[str, Any], str]:
    th.assign("policy-agent", f"CHECK_POLICY_{topic.upper()}")
    pol_ev = await gateway.call("get_policy", case_id=cid, topic=topic)
    pol_ref = th.consumed("policy-agent", "get_policy", pol_ev)
    th.policy_decided(decision_code, [pol_ref])
    th.handoff("policy-agent", f"POLICY_{topic.upper()}_APPLIED")
    return pol_ev["data"], pol_ref


def _find_duplicate_capture(
    captured_payments: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Return the duplicate payment record when two captures share (authorization_id, value)."""
    counts = Counter(
        (p.get("authorization_id"), _round_brl(p.get("payment_value", 0.0)))
        for p in captured_payments
    )
    for (auth_id, amount), count in counts.items():
        if auth_id and count >= 2:
            matching = [
                p
                for p in captured_payments
                if p.get("authorization_id") == auth_id
                and _round_brl(p.get("payment_value", 0.0)) == amount
            ]
            # Refund the later duplicate capture (highest payment_sequential).
            matching.sort(key=lambda p: int(p.get("payment_sequential", 0)))
            return matching[-1]
    return None


def _verify_output(
    output: dict[str, Any],
    th: _TraceHelper,
    known_entities: dict[str, set[str]],
) -> dict[str, Any]:
    """Verifier agent: calls no MCP tools; enforces invariants and downgrades on violation."""
    violations: list[str] = []

    assessment = output["assessment"]
    primary_issue = assessment["primary_issue"]
    case_status = assessment["case_status"]
    confidence = assessment["confidence"]
    fin = output["financial_resolution"]
    refund_total = _round_brl(fin["recommended_refund_brl"])
    lines_total = _round_brl(sum(float(line["amount_brl"]) for line in fin["refund_lines"]))

    # 1. Refund lines must sum to recommended_refund_brl.
    if abs(refund_total - lines_total) > 0.01:
        violations.append("REFUND_SUM_MISMATCH")

    # 2. Status vs refund / action consistency.
    if case_status == "no_action" and refund_total > 0:
        violations.append("NO_ACTION_WITH_REFUND")
    if case_status == "action_required" and not output["resolution_actions"]:
        violations.append("ACTION_REQUIRED_WITHOUT_ACTIONS")

    # 3. Insufficient evidence must carry low confidence and zero refund.
    if primary_issue == "insufficient_evidence":
        if refund_total > 0:
            violations.append("INSUFFICIENT_EVIDENCE_WITH_REFUND")
        if confidence > 0.5:
            violations.append("INSUFFICIENT_EVIDENCE_HIGH_CONFIDENCE")

    # 4. Confidence bounds.
    if not (0.0 <= confidence <= 1.0):
        violations.append("CONFIDENCE_OUT_OF_BOUNDS")

    # 5. Evidence ownership & trace linkage: every cited ref must come from this case's gateway.
    cited_refs = output["evidence_refs"]
    if not cited_refs:
        violations.append("MISSING_EVIDENCE_REFS")
    if any(ref not in th.received_refs for ref in cited_refs):
        violations.append("UNOWNED_EVIDENCE_REF")
    if any(ref not in th.consumed_refs for ref in cited_refs):
        violations.append("UNLINKED_EVIDENCE_REF")

    # 6. Entity scope: every reported entity ID must match evidence received in this case.
    for key, allowed in known_entities.items():
        reported = output["affected_entities"].get(key, [])
        if any(eid not in allowed for eid in reported):
            violations.append(f"ENTITY_MISMATCH_{key.upper()}")

    # 7. Deduplicate resolution_actions & evidence_refs cleanly.
    output["evidence_refs"] = list(dict.fromkeys(cited_refs))[:30]
    output["resolution_actions"] = list(dict.fromkeys(output["resolution_actions"]))[:8]

    if violations:
        reason = violations[0]
        output["assessment"] = {
            "primary_issue": "insufficient_evidence",
            "case_status": "needs_investigation",
            "confidence": 0.2,
        }
        output["financial_resolution"] = {
            "currency": "BRL",
            "recommended_refund_brl": 0.0,
            "refund_lines": [],
        }
        output["root_cause_analysis"] = {
            "ranked_causes": [{"cause_code": f"VERIFIER_{reason}", "rank": 1}],
            "responsible_parties": [{"party_type": "unknown", "party_id": None}],
        }
        output["resolution_actions"] = ["ESCALATE_TO_MANUAL_REVIEW"]
        valid_refs = [ref for ref in output["evidence_refs"] if ref in th.received_refs]
        output["evidence_refs"] = valid_refs
        th.trace.emit(
            case_id=th.case_id,
            event_type="verification_completed",
            actor="verifier",
            decision_code=f"DOWNGRADED_{reason}"[:80],
            evidence_refs=valid_refs[:20],
        )
        return output

    th.trace.emit(
        case_id=th.case_id,
        event_type="verification_completed",
        actor="verifier",
        decision_code="PASS",
        evidence_refs=output["evidence_refs"][:20],
    )
    return output


def _build_output(
    *,
    case_id: str,
    primary_issue: str,
    case_status: str,
    confidence: float,
    order_ids: list[str] | None = None,
    item_ids: list[str] | None = None,
    seller_ids: list[str] | None = None,
    payment_references: list[str] | None = None,
    shipment_ids: list[str] | None = None,
    cause_code: str,
    responsible_parties: list[dict[str, Any]],
    evidence_refs: list[str],
    data_conflicts: list[dict[str, Any]] | None = None,
    recommended_refund_brl: float = 0.0,
    refund_lines: list[dict[str, Any]] | None = None,
    resolution_actions: list[str],
) -> dict[str, Any]:
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {
            "primary_issue": primary_issue,
            "case_status": case_status,
            "confidence": confidence,
        },
        "affected_entities": {
            "order_ids": list(dict.fromkeys(order_ids or [])),
            "item_ids": list(dict.fromkeys(item_ids or [])),
            "seller_ids": list(dict.fromkeys(seller_ids or [])),
            "payment_references": list(dict.fromkeys(payment_references or [])),
            "shipment_ids": list(dict.fromkeys(shipment_ids or [])),
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": cause_code, "rank": 1}],
            "responsible_parties": responsible_parties,
        },
        "evidence_refs": list(dict.fromkeys(evidence_refs)),
        "data_conflicts": data_conflicts or [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": _round_brl(recommended_refund_brl),
            "refund_lines": refund_lines or [],
        },
        "resolution_actions": list(dict.fromkeys(resolution_actions)),
    }


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Coordinate specialist agents to investigate a customer complaint using MCP evidence."""
    cid = case["case_id"]
    th = _TraceHelper(cid, trace)
    known_entities: dict[str, set[str]] = {
        "order_ids": set(),
        "item_ids": set(),
        "seller_ids": set(),
        "payment_references": set(),
        "shipment_ids": set(),
    }

    referenced_orders = case.get("referenced_order_ids") or []
    order_id = referenced_orders[0] if referenced_orders else None
    if not order_id:
        draft = _build_output(
            case_id=cid,
            primary_issue="insufficient_evidence",
            case_status="needs_investigation",
            confidence=0.2,
            cause_code="MISSING_ORDER_REFERENCE",
            responsible_parties=[{"party_type": "unknown", "party_id": None}],
            evidence_refs=[],
            resolution_actions=["REQUEST_ORDER_ID_FROM_CUSTOMER"],
        )
        return _verify_output(draft, th, known_entities)

    # 1. Order agent: verify order existence and status.
    order_data, order_ref = await _order_agent_lookup(cid, order_id, gateway, th)
    if order_data.get("found") is False:
        draft = _build_output(
            case_id=cid,
            primary_issue="insufficient_evidence",
            case_status="needs_investigation",
            confidence=0.2,
            cause_code="ORDER_NOT_FOUND",
            responsible_parties=[{"party_type": "unknown", "party_id": None}],
            evidence_refs=[order_ref],
            resolution_actions=["ESCALATE_TO_MANUAL_REVIEW"],
        )
        return _verify_output(draft, th, known_entities)

    known_entities["order_ids"].add(order_id)
    order_status = str(order_data.get("order_status", "")).lower()
    intent = _classify_intent(case.get("customer_message", ""))

    # 2. Canceled orders: check refunds first, then payments if no refund exists.
    if order_status == "canceled":
        refunds, refund_ref = await _refund_agent_check(cid, order_id, gateway, th)
        if refunds:
            refund = refunds[0]
            refund_id = refund["refund_id"]
            refund_amount = _round_brl(refund.get("amount", 0.0))
            pay_ref_id = refund.get("payment_reference")
            if pay_ref_id:
                known_entities["payment_references"].add(pay_ref_id)

            _, policy_ref = await _policy_agent_check(
                cid, "refund_sla", "APPLY_REFUND_SLA_POLICY", gateway, th
            )
            refund_status = str(refund.get("status", "")).lower()
            if refund_status == "failed":
                draft = _build_output(
                    case_id=cid,
                    primary_issue="refund_failed",
                    case_status="action_required",
                    confidence=0.96,
                    order_ids=[order_id],
                    payment_references=[pay_ref_id] if pay_ref_id else [],
                    cause_code="PAYMENT_PROVIDER_REFUND_FAILURE",
                    responsible_parties=[{"party_type": "payment_provider", "party_id": None}],
                    evidence_refs=[order_ref, refund_ref, policy_ref],
                    recommended_refund_brl=refund_amount,
                    refund_lines=[
                        {
                            "reason_code": "REFUND_FAILED_REISSUE",
                            "amount_brl": refund_amount,
                            "entity_id": refund_id,
                        }
                    ],
                    resolution_actions=["REISSUE_REFUND", "NOTIFY_PAYMENT_PROVIDER"],
                )
                return _verify_output(draft, th, known_entities)

            # Refund is pending within SLA.
            draft = _build_output(
                case_id=cid,
                primary_issue="refund_pending",
                case_status="no_action",
                confidence=0.95,
                order_ids=[order_id],
                payment_references=[pay_ref_id] if pay_ref_id else [],
                cause_code="REFUND_PENDING_WITHIN_SLA",
                responsible_parties=[{"party_type": "platform", "party_id": None}],
                evidence_refs=[order_ref, refund_ref, policy_ref],
                recommended_refund_brl=0.0,
                refund_lines=[],
                resolution_actions=["INFORM_CUSTOMER_REFUND_EXPECTED_DATE"],
            )
            return _verify_output(draft, th, known_entities)

        # No refund record: check captured payments for canceled_order_paid.
        payments, pay_ref = await _payment_agent_check(cid, order_id, gateway, th)
        captured = [p for p in payments if str(p.get("status", "")).lower() == "captured"]
        pay_ids = [p["payment_reference"] for p in captured if p.get("payment_reference")]
        known_entities["payment_references"].update(pay_ids)
        total_captured = _round_brl(sum(float(p.get("payment_value", 0.0)) for p in captured))

        _, policy_ref = await _policy_agent_check(
            cid, "refund", "APPLY_CANCELED_ORDER_REFUND_POLICY", gateway, th
        )
        draft = _build_output(
            case_id=cid,
            primary_issue="canceled_order_paid",
            case_status="action_required",
            confidence=0.96,
            order_ids=[order_id],
            payment_references=pay_ids,
            cause_code="CANCELED_ORDER_CAPTURED_PAYMENT",
            responsible_parties=[{"party_type": "platform", "party_id": None}],
            evidence_refs=[order_ref, pay_ref, policy_ref],
            recommended_refund_brl=total_captured,
            refund_lines=[
                {
                    "reason_code": "CANCELED_ORDER_FULL_REFUND",
                    "amount_brl": total_captured,
                    "entity_id": order_id,
                }
            ],
            resolution_actions=["ISSUE_FULL_REFUND"],
        )
        return _verify_output(draft, th, known_entities)

    # 3. Unavailable orders: inspect items (may be empty) and captured payments.
    if order_status == "unavailable":
        items, items_ref = await _order_agent_items(cid, order_id, gateway, th)
        item_ids = [it["item_id"] for it in items if it.get("item_id")]
        seller_ids = sorted({it["seller_id"] for it in items if it.get("seller_id")})
        known_entities["item_ids"].update(item_ids)
        known_entities["seller_ids"].update(seller_ids)

        payments, pay_ref = await _payment_agent_check(cid, order_id, gateway, th)
        captured = [p for p in payments if str(p.get("status", "")).lower() == "captured"]
        pay_ids = [p["payment_reference"] for p in captured if p.get("payment_reference")]
        known_entities["payment_references"].update(pay_ids)
        total_captured = _round_brl(sum(float(p.get("payment_value", 0.0)) for p in captured))

        _, policy_ref = await _policy_agent_check(
            cid, "refund", "APPLY_UNAVAILABLE_ORDER_REFUND_POLICY", gateway, th
        )
        parties = (
            [{"party_type": "seller", "party_id": sid} for sid in seller_ids]
            if seller_ids
            else [{"party_type": "platform", "party_id": None}]
        )
        draft = _build_output(
            case_id=cid,
            primary_issue="unavailable_order_paid",
            case_status="action_required",
            confidence=0.96,
            order_ids=[order_id],
            item_ids=item_ids,
            seller_ids=seller_ids,
            payment_references=pay_ids,
            cause_code="UNAVAILABLE_ORDER_CAPTURED_PAYMENT",
            responsible_parties=parties,
            evidence_refs=[order_ref, items_ref, pay_ref, policy_ref],
            recommended_refund_brl=total_captured,
            refund_lines=[
                {
                    "reason_code": "UNAVAILABLE_ORDER_FULL_REFUND",
                    "amount_brl": total_captured,
                    "entity_id": order_id,
                }
            ],
            resolution_actions=["ISSUE_FULL_REFUND"],
        )
        return _verify_output(draft, th, known_entities)

    # 4. Delivered orders: route by complaint intent (payment vs delivery).
    if intent == "payment":
        payments, pay_ref = await _payment_agent_check(cid, order_id, gateway, th)
        captured = [p for p in payments if str(p.get("status", "")).lower() == "captured"]
        pay_ids = [p["payment_reference"] for p in captured if p.get("payment_reference")]
        known_entities["payment_references"].update(pay_ids)

        dup = _find_duplicate_capture(captured)
        if dup is not None:
            dup_amount = _round_brl(dup.get("payment_value", 0.0))
            dup_pay_id = dup["payment_reference"]
            _, policy_ref = await _policy_agent_check(
                cid, "payments", "APPLY_DUPLICATE_CAPTURE_POLICY", gateway, th
            )
            draft = _build_output(
                case_id=cid,
                primary_issue="duplicate_charge",
                case_status="action_required",
                confidence=0.97,
                order_ids=[order_id],
                payment_references=pay_ids,
                cause_code="DUPLICATE_PAYMENT_CAPTURE",
                responsible_parties=[{"party_type": "payment_provider", "party_id": None}],
                evidence_refs=[order_ref, pay_ref, policy_ref],
                recommended_refund_brl=dup_amount,
                refund_lines=[
                    {
                        "reason_code": "DUPLICATE_CAPTURE_REFUND",
                        "amount_brl": dup_amount,
                        "entity_id": dup_pay_id,
                    }
                ],
                resolution_actions=["REFUND_DUPLICATE_CAPTURE"],
            )
            return _verify_output(draft, th, known_entities)

        # Compare captured sum with items price + freight.
        items, items_ref = await _order_agent_items(cid, order_id, gateway, th)
        item_ids = [it["item_id"] for it in items if it.get("item_id")]
        seller_ids = sorted({it["seller_id"] for it in items if it.get("seller_id")})
        known_entities["item_ids"].update(item_ids)
        known_entities["seller_ids"].update(seller_ids)

        total_paid = _round_brl(sum(float(p.get("payment_value", 0.0)) for p in captured))
        total_expected = _round_brl(
            sum(float(it.get("price", 0.0)) + float(it.get("freight_value", 0.0)) for it in items)
        )
        overcharge = _round_brl(total_paid - total_expected)

        _, policy_ref = await _policy_agent_check(
            cid, "payments", "APPLY_PAYMENTS_POLICY", gateway, th
        )
        if overcharge > 0.01:
            primary_pay_id = pay_ids[0] if pay_ids else order_id
            draft = _build_output(
                case_id=cid,
                primary_issue="payment_mismatch",
                case_status="action_required",
                confidence=0.96,
                order_ids=[order_id],
                item_ids=item_ids,
                seller_ids=seller_ids,
                payment_references=pay_ids,
                cause_code="PAYMENT_AMOUNT_EXCEEDS_ORDER_TOTAL",
                responsible_parties=[{"party_type": "payment_provider", "party_id": None}],
                evidence_refs=[order_ref, items_ref, pay_ref, policy_ref],
                recommended_refund_brl=overcharge,
                refund_lines=[
                    {
                        "reason_code": "PAYMENT_OVERCHARGE_REFUND",
                        "amount_brl": overcharge,
                        "entity_id": primary_pay_id,
                    }
                ],
                resolution_actions=["REFUND_PAYMENT_DIFFERENCE"],
            )
            return _verify_output(draft, th, known_entities)

        # Multiple captures whose sum matches items price + freight = valid split payment.
        draft = _build_output(
            case_id=cid,
            primary_issue="valid_split_payment",
            case_status="no_action",
            confidence=0.96,
            order_ids=[order_id],
            item_ids=item_ids,
            seller_ids=seller_ids,
            payment_references=pay_ids,
            cause_code="VALID_MULTI_CAPTURE_PAYMENT",
            responsible_parties=[{"party_type": "customer", "party_id": None}],
            evidence_refs=[order_ref, items_ref, pay_ref, policy_ref],
            recommended_refund_brl=0.0,
            refund_lines=[],
            resolution_actions=["EXPLAIN_VALID_SPLIT_PAYMENT"],
        )
        return _verify_output(draft, th, known_entities)

    # 5. Delivery investigation (late delivery vs unsupported claim).
    ship_data, ship_ref = await _shipment_agent_check(cid, order_id, gateway, th)
    ship_found = ship_data.get("found", True)
    shipment_ids = [ship_data["shipment_id"]] if ship_found and ship_data.get("shipment_id") else []
    known_entities["shipment_ids"].update(shipment_ids)

    data_conflicts: list[dict[str, Any]] = []
    extra_policy_refs: list[str] = []

    order_delivered_str = order_data.get("order_delivered_customer_date")
    ship_delivered_str = ship_data.get("delivered_at") if ship_found else None
    if order_delivered_str and ship_delivered_str and order_delivered_str != ship_delivered_str:
        _, ds_policy_ref = await _policy_agent_check(
            cid, "data_sources", "RESOLVE_DELIVERY_DATE_CONFLICT", gateway, th
        )
        extra_policy_refs.append(ds_policy_ref)
        data_conflicts.append(
            {
                "field": "delivered_at",
                "sources": ["order", "shipment"],
                "selected_source": "shipment",
                "resolution_code": "CARRIER_TRACKING_AUTHORITATIVE",
            }
        )

    # Carrier tracking (shipment) is authoritative over the order record.
    delivered_dt = _parse_dt(ship_delivered_str) or _parse_dt(order_delivered_str)
    estimated_dt = _parse_dt(
        (ship_data.get("estimated_delivery_date") if ship_found else None)
        or order_data.get("order_estimated_delivery_date")
    )

    _, late_policy_ref = await _policy_agent_check(
        cid, "late_delivery", "APPLY_LATE_DELIVERY_POLICY", gateway, th
    )

    # Calendar-day comparison for delivery lateness.
    is_late = bool(delivered_dt and estimated_dt and delivered_dt.date() > estimated_dt.date())
    if not is_late:
        draft = _build_output(
            case_id=cid,
            primary_issue="unsupported_claim",
            case_status="no_action",
            confidence=0.95,
            order_ids=[order_id],
            shipment_ids=shipment_ids,
            cause_code="DELIVERED_ON_TIME_PER_CARRIER",
            responsible_parties=[{"party_type": "customer", "party_id": None}],
            evidence_refs=[order_ref, ship_ref, late_policy_ref, *extra_policy_refs],
            data_conflicts=data_conflicts,
            recommended_refund_brl=0.0,
            refund_lines=[],
            resolution_actions=["REJECT_UNSUPPORTED_CLAIM"],
        )
        return _verify_output(draft, th, known_entities)

    # Order is late: fetch items to compute freight refund and seller vs logistics responsibility.
    items, items_ref = await _order_agent_items(cid, order_id, gateway, th)
    item_ids = [it["item_id"] for it in items if it.get("item_id")]
    seller_ids = sorted({it["seller_id"] for it in items if it.get("seller_id")})
    known_entities["item_ids"].update(item_ids)
    known_entities["seller_ids"].update(seller_ids)

    total_freight = _round_brl(sum(float(it.get("freight_value", 0.0)) for it in items))
    handed_dt = _parse_dt(
        (ship_data.get("handed_to_carrier_at") if ship_found else None)
        or order_data.get("order_delivered_carrier_date")
    )
    latest_shipping_limit = max(
        (dt for it in items if (dt := _parse_dt(it.get("shipping_limit_date"))) is not None),
        default=None,
    )

    # Full timestamp (date + time) comparison for seller carrier handoff SLA.
    seller_late = bool(handed_dt and latest_shipping_limit and handed_dt > latest_shipping_limit)
    if seller_late:
        responsible = (
            [{"party_type": "seller", "party_id": sid} for sid in seller_ids]
            if seller_ids
            else [{"party_type": "seller", "party_id": None}]
        )
        draft = _build_output(
            case_id=cid,
            primary_issue="late_delivery_seller",
            case_status="action_required",
            confidence=0.95,
            order_ids=[order_id],
            item_ids=item_ids,
            seller_ids=seller_ids,
            shipment_ids=shipment_ids,
            cause_code="SELLER_LATE_CARRIER_HANDOFF",
            responsible_parties=responsible,
            evidence_refs=[order_ref, items_ref, ship_ref, late_policy_ref, *extra_policy_refs],
            data_conflicts=data_conflicts,
            recommended_refund_brl=total_freight,
            refund_lines=[
                {
                    "reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                    "amount_brl": total_freight,
                    "entity_id": order_id,
                }
            ],
            resolution_actions=["REFUND_FREIGHT_FEE", "LOG_SELLER_SLA_BREACH"],
        )
        return _verify_output(draft, th, known_entities)

    carrier_id = ship_data.get("carrier_id") if ship_found else None
    draft = _build_output(
        case_id=cid,
        primary_issue="late_delivery_logistics",
        case_status="action_required",
        confidence=0.95,
        order_ids=[order_id],
        item_ids=item_ids,
        seller_ids=seller_ids,
        shipment_ids=shipment_ids,
        cause_code="CARRIER_TRANSIT_DELAY",
        responsible_parties=[{"party_type": "logistics_provider", "party_id": carrier_id}],
        evidence_refs=[order_ref, items_ref, ship_ref, late_policy_ref, *extra_policy_refs],
        data_conflicts=data_conflicts,
        recommended_refund_brl=total_freight,
        refund_lines=[
            {
                "reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                "amount_brl": total_freight,
                "entity_id": order_id,
            }
        ],
        resolution_actions=["REFUND_FREIGHT_FEE", "ESCALATE_TO_CARRIER"],
    )
    return _verify_output(draft, th, known_entities)
