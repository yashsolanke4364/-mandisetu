"""Order lifecycle: an explicit state machine, not a free-text status column.

Both *which* transitions exist and *who* may make them are declared in one
table, :data:`TRANSITIONS`.  Nothing else in the code base is allowed to set an
order's status.  That gives three things the problem statement asks for:

* a workflow a farmer can see and predict,
* an authorisation check that cannot be forgotten at a call site, and
* an audit entry for every change, appended to the hash chain in
  :mod:`app.domain.ledger`.

Terminal states have no outgoing transitions, so a closed or cancelled order can
never be quietly revived.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.domain.ledger import append_entry
from app.domain.models import Actor, LedgerEntry, Order, OrderStatus

__all__ = [
    "TRANSITIONS",
    "TERMINAL_STATES",
    "TransitionNotAllowed",
    "allowed_actions",
    "apply_transition",
    "open_order",
]


@dataclass(frozen=True, slots=True)
class Transition:
    action: str
    to: OrderStatus
    actors: frozenset[Actor]
    summary: str


def _t(action: str, to: OrderStatus, *actors: Actor, summary: str) -> Transition:
    return Transition(action=action, to=to, actors=frozenset(actors), summary=summary)


#: ``from_status -> {action -> Transition}``. The single source of truth.
TRANSITIONS: dict[OrderStatus, dict[str, Transition]] = {
    OrderStatus.DRAFT: {
        "list": _t("list", OrderStatus.LISTED, Actor.FARMER, Actor.FPO,
                   summary="Lot listed for buyers to see"),
        "cancel": _t("cancel", OrderStatus.CANCELLED, Actor.FARMER, Actor.FPO,
                     summary="Draft cancelled before listing"),
    },
    OrderStatus.LISTED: {
        "offer": _t("offer", OrderStatus.OFFER_RECEIVED, Actor.BUYER,
                    summary="Buyer made a price offer"),
        "cancel": _t("cancel", OrderStatus.CANCELLED, Actor.FARMER, Actor.FPO,
                     summary="Listing withdrawn"),
    },
    OrderStatus.OFFER_RECEIVED: {
        "accept": _t("accept", OrderStatus.ACCEPTED, Actor.FARMER, Actor.FPO,
                     summary="Offer accepted by the seller"),
        "offer": _t("offer", OrderStatus.OFFER_RECEIVED, Actor.BUYER,
                    summary="Buyer revised the offer"),
        "reject": _t("reject", OrderStatus.LISTED, Actor.FARMER, Actor.FPO,
                     summary="Offer declined; lot back on the board"),
        "cancel": _t("cancel", OrderStatus.CANCELLED, Actor.FARMER, Actor.FPO,
                     summary="Listing withdrawn"),
    },
    OrderStatus.ACCEPTED: {
        "dispatch": _t("dispatch", OrderStatus.DISPATCHED, Actor.FARMER, Actor.FPO,
                       summary="Vehicle loaded and dispatched"),
        "dispute": _t("dispute", OrderStatus.DISPUTED, Actor.FARMER, Actor.FPO, Actor.BUYER,
                      summary="Dispute raised before dispatch"),
        "cancel": _t("cancel", OrderStatus.CANCELLED, Actor.FARMER, Actor.FPO, Actor.BUYER,
                     summary="Deal cancelled by agreement"),
    },
    OrderStatus.DISPATCHED: {
        "deliver": _t("deliver", OrderStatus.DELIVERED, Actor.BUYER,
                      summary="Consignment received at the buyer's yard"),
        "dispute": _t("dispute", OrderStatus.DISPUTED, Actor.FARMER, Actor.FPO, Actor.BUYER,
                      summary="Dispute raised in transit"),
    },
    OrderStatus.DELIVERED: {
        "quality_check": _t("quality_check", OrderStatus.QUALITY_CHECKED, Actor.BUYER,
                            summary="Weight and grade recorded at the yard"),
        "dispute": _t("dispute", OrderStatus.DISPUTED, Actor.FARMER, Actor.FPO, Actor.BUYER,
                      summary="Dispute raised on delivery"),
    },
    OrderStatus.QUALITY_CHECKED: {
        "raise_invoice": _t("raise_invoice", OrderStatus.PAYMENT_PENDING, Actor.FARMER,
                            Actor.FPO, Actor.SYSTEM,
                            summary="Invoice raised against recorded weight and grade"),
        "dispute": _t("dispute", OrderStatus.DISPUTED, Actor.FARMER, Actor.FPO, Actor.BUYER,
                      summary="Dispute raised on weight or grade"),
    },
    OrderStatus.PAYMENT_PENDING: {
        "pay": _t("pay", OrderStatus.PAID, Actor.BUYER,
                  summary="Payment released to the seller"),
        "dispute": _t("dispute", OrderStatus.DISPUTED, Actor.FARMER, Actor.FPO,
                      summary="Payment dispute raised"),
    },
    OrderStatus.PAID: {
        "close": _t("close", OrderStatus.CLOSED, Actor.FARMER, Actor.FPO, Actor.SYSTEM,
                    summary="Transaction closed and settled"),
    },
    OrderStatus.DISPUTED: {
        "resolve": _t("resolve", OrderStatus.PAYMENT_PENDING, Actor.FPO, Actor.SYSTEM,
                      summary="Dispute resolved; payment to follow"),
        "cancel": _t("cancel", OrderStatus.CANCELLED, Actor.FPO, Actor.SYSTEM,
                     summary="Dispute closed by cancelling the deal"),
    },
    OrderStatus.CLOSED: {},
    OrderStatus.CANCELLED: {},
}

TERMINAL_STATES = frozenset(
    status for status, actions in TRANSITIONS.items() if not actions
)


class TransitionNotAllowed(Exception):
    """Raised when an action is not valid for the order's state or the actor."""

    def __init__(self, message: str, *, allowed: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.message = message
        self.allowed = allowed


def allowed_actions(status: OrderStatus, actor: Actor | None = None) -> tuple[str, ...]:
    """Actions available from ``status``, optionally filtered to one ``actor``."""
    options = TRANSITIONS.get(status, {})
    if actor is None:
        return tuple(sorted(options))
    return tuple(sorted(name for name, t in options.items() if actor in t.actors))


def open_order(
    *,
    order_id: str,
    farmer_id: str,
    commodity_id: str,
    grade: str,
    quantity_quintals: float,
    market_id: str,
    created_at: datetime,
    pool_id: str | None = None,
    actor: Actor = Actor.FARMER,
    actor_id: str | None = None,
) -> Order:
    """Create a DRAFT order with its genesis ledger entry already in place."""
    payload = {
        "order_id": order_id,
        "farmer_id": farmer_id,
        "commodity_id": commodity_id,
        "grade": grade,
        "quantity_quintals": quantity_quintals,
        "market_id": market_id,
        "pool_id": pool_id,
    }
    genesis = append_entry(
        (),
        actor=actor,
        actor_id=actor_id or farmer_id,
        action="order.created",
        summary=f"Lot of {quantity_quintals:g} quintal(s) created",
        payload=payload,
        recorded_at=created_at,
    )
    return Order(
        id=order_id,
        farmer_id=farmer_id,
        buyer_id=None,
        pool_id=pool_id,
        commodity_id=commodity_id,
        grade=grade,
        quantity_quintals=quantity_quintals,
        agreed_price_per_quintal=None,
        market_id=market_id,
        status=OrderStatus.DRAFT,
        created_at=created_at,
        updated_at=created_at,
        ledger=(genesis,),
    )


def apply_transition(
    order: Order,
    *,
    action: str,
    actor: Actor,
    actor_id: str,
    now: datetime,
    payload: dict[str, Any] | None = None,
) -> Order:
    """Return a new :class:`Order` advanced by ``action``.

    The input order is never mutated; the ledger entry for the change is
    appended to the returned copy.

    Args:
        order: Current order state.
        action: Transition name, e.g. ``"accept"``.
        actor: Role performing the action — checked against the transition table.
        actor_id: Identifier recorded in the audit trail.
        now: Timestamp injected by the caller for reproducibility.
        payload: Extra details for the transition. ``buyer_id`` and
            ``price_per_quintal`` are promoted onto the order itself.

    Raises:
        TransitionNotAllowed: if the order is terminal, the action is unknown
            for the current state, or this actor is not permitted to perform it.
    """
    payload = dict(payload or {})
    options = TRANSITIONS.get(order.status, {})

    if order.status in TERMINAL_STATES:
        raise TransitionNotAllowed(
            f"Order is {order.status.value}; no further changes are possible."
        )

    transition = options.get(action)
    if transition is None:
        raise TransitionNotAllowed(
            f"'{action}' is not a valid step from status '{order.status.value}'.",
            allowed=allowed_actions(order.status),
        )
    if actor not in transition.actors:
        raise TransitionNotAllowed(
            f"A {actor.value} cannot perform '{action}' on this order.",
            allowed=allowed_actions(order.status, actor),
        )

    buyer_id = payload.get("buyer_id") or order.buyer_id
    price = payload.get("price_per_quintal")
    agreed_price = (
        float(price) if price is not None else order.agreed_price_per_quintal
    )

    audit_payload = {
        "order_id": order.id,
        "action": action,
        "from": order.status.value,
        "to": transition.to.value,
        **payload,
    }
    entry: LedgerEntry = append_entry(
        order.ledger,
        actor=actor,
        actor_id=actor_id,
        action=f"order.{action}",
        summary=transition.summary,
        payload=audit_payload,
        recorded_at=now,
    )

    return order.model_copy(
        update={
            "status": transition.to,
            "buyer_id": buyer_id,
            "agreed_price_per_quintal": agreed_price,
            "updated_at": now,
            "ledger": (*order.ledger, entry),
        }
    )
