"""Order creation and transitions, with the audit chain kept honest.

Thin by design: the state machine lives in :mod:`app.domain.orders` and the
audit chain in :mod:`app.domain.ledger`.  This layer only does the things that
need the outside world — generating ids, reading the clock, checking that the
buyer and commodity exist, and persisting through the repository.

Two rules it enforces that the domain cannot:

* **Buyer eligibility.** A buyer may only offer on a commodity it actually
  deals in, and only for a lot at or above its minimum.
* **Contact privacy.** A buyer's phone number is never returned until the deal
  has been accepted; before that the UI shows the verification record instead.
  Collecting a farmer's produce details should not hand out anyone's number.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from app.data.repository import Repository
from app.domain.ledger import verify_chain
from app.domain.models import Actor, ChainVerification, Order, OrderStatus
from app.domain.orders import (
    TransitionNotAllowed,
    allowed_actions,
    apply_transition,
    open_order,
)
from app.errors import ConflictError, NotFoundError, ValidationError

__all__ = ["OrderService", "CONTACT_VISIBLE_FROM"]

#: Statuses from which a buyer's phone number may be shown to the seller.
CONTACT_VISIBLE_FROM = frozenset(
    {
        OrderStatus.ACCEPTED,
        OrderStatus.DISPATCHED,
        OrderStatus.DELIVERED,
        OrderStatus.QUALITY_CHECKED,
        OrderStatus.PAYMENT_PENDING,
        OrderStatus.PAID,
        OrderStatus.CLOSED,
        OrderStatus.DISPUTED,
    }
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class OrderService:
    def __init__(self, repository: Repository) -> None:
        self._repo = repository

    # ------------------------------------------------------------------

    def create(
        self,
        *,
        farmer_id: str,
        commodity_id: str,
        grade: str,
        quantity_quintals: float,
        market_id: str,
        pool_id: str | None = None,
    ) -> Order:
        """Open a new DRAFT lot.

        Raises:
            NotFoundError: unknown commodity, market or pool.
            ValidationError: quantity out of range, or a grade the commodity
                does not have.
        """
        commodity = self._repo.commodity(commodity_id)
        self._repo.market(market_id)
        if pool_id is not None:
            self._repo.pool(pool_id)
        if grade not in commodity.grades:
            raise ValidationError(
                f"'{grade}' is not a grade for {commodity.name_en}.",
                details={"valid_grades": list(commodity.grades)},
            )
        if not 0 < quantity_quintals <= 100_000:
            raise ValidationError("Quantity must be between 0 and 100000 quintals.")

        order = open_order(
            order_id=self._new_id(),
            farmer_id=farmer_id,
            commodity_id=commodity_id,
            grade=grade,
            quantity_quintals=round(quantity_quintals, 2),
            market_id=market_id,
            pool_id=pool_id,
            created_at=_now(),
        )
        return self._repo.save_order(order)

    def act(
        self,
        order_id: str,
        *,
        action: str,
        actor: Actor,
        actor_id: str,
        payload: dict[str, Any] | None = None,
    ) -> Order:
        """Apply ``action`` to an order and persist the result.

        Raises:
            NotFoundError: unknown order or buyer.
            ConflictError: the action is not allowed from the current state, or
                not allowed for this actor.
            ValidationError: the payload is not valid for this action.
        """
        order = self._repo.order(order_id)
        payload = dict(payload or {})

        if action == "offer":
            payload = self._validate_offer(order, payload, actor_id)

        try:
            updated = apply_transition(
                order, action=action, actor=actor, actor_id=actor_id, now=_now(), payload=payload
            )
        except TransitionNotAllowed as exc:
            raise ConflictError(
                exc.message, details={"allowed_actions": list(exc.allowed)}
            ) from exc

        return self._repo.save_order(updated)

    def get(self, order_id: str) -> Order:
        return self._repo.order(order_id)

    def for_farmer(self, farmer_id: str) -> tuple[Order, ...]:
        orders = self._repo.orders_for_farmer(farmer_id)
        return tuple(sorted(orders, key=lambda o: o.created_at, reverse=True))

    def verify(self, order_id: str) -> ChainVerification:
        """Recompute the audit chain for an order, so the UI can prove it."""
        return verify_chain(self._repo.order(order_id).ledger)

    def next_actions(self, order: Order, actor: Actor | None = None) -> tuple[str, ...]:
        return allowed_actions(order.status, actor)

    def buyer_contact(self, order: Order) -> str | None:
        """The buyer's phone number, but only once the deal has been accepted."""
        if order.buyer_id is None or order.status not in CONTACT_VISIBLE_FROM:
            return None
        return self._repo.buyer(order.buyer_id).contact_phone

    # ------------------------------------------------------------------

    def _validate_offer(
        self, order: Order, payload: dict[str, Any], actor_id: str
    ) -> dict[str, Any]:
        buyer_id = payload.get("buyer_id") or actor_id
        buyer = self._repo.buyer(str(buyer_id))

        if order.commodity_id not in buyer.commodities:
            raise ConflictError(
                f"{buyer.name} does not deal in this commodity.",
                details={"commodities": list(buyer.commodities)},
            )
        if order.quantity_quintals < buyer.min_lot_quintals:
            raise ConflictError(
                f"{buyer.name} buys lots of at least {buyer.min_lot_quintals:g} quintals.",
                details={"min_lot_quintals": buyer.min_lot_quintals},
            )
        if order.pool_id is not None and not buyer.accepts_fpo_lots:
            raise ConflictError(f"{buyer.name} does not take pooled FPO lots.")

        price = payload.get("price_per_quintal")
        if price is None:
            raise ValidationError("An offer must include a price per quintal.")
        try:
            price_value = float(price)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Offer price must be a number.") from exc
        if not 0 < price_value <= 1_000_000:
            raise ValidationError("Offer price must be between 0 and 10,00,000 per quintal.")

        return {**payload, "buyer_id": buyer.id, "price_per_quintal": round(price_value, 2)}

    @staticmethod
    def _new_id() -> str:
        """URL-safe, unguessable order id.

        Sequential ids would let anyone with one order id enumerate every other
        farmer's lots, so ids come from :mod:`secrets`, not from a counter.
        """
        return f"ord-{secrets.token_hex(8)}"

    def matching_buyers(self, order: Order) -> tuple[Any, ...]:
        """Buyers eligible to bid on this lot, best verification first."""
        candidates = [
            buyer
            for buyer in self._repo.buyers_for(order.commodity_id)
            if order.quantity_quintals >= buyer.min_lot_quintals
            and (order.pool_id is None or buyer.accepts_fpo_lots)
        ]
        candidates.sort(
            key=lambda b: (
                b.verification.gstin_verified
                + b.verification.apmc_licence_verified
                + b.verification.bank_account_verified,
                b.rating,
                -b.avg_payment_days,
            ),
            reverse=True,
        )
        return tuple(candidates)


def is_terminal(order: Order) -> bool:
    return not allowed_actions(order.status)
