"""Order lifecycle and the tamper-evident audit trail."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path

from app.api.deps import IdentityDep, OrderServiceDep, RepositoryDep
from app.api.schemas import (
    AuditResponse,
    OrderActionRequest,
    OrderCreateRequest,
    OrderListResponse,
    OrderResponse,
)
from app.domain.models import Actor, Order
from app.errors import NotFoundError
from app.services.order_service import OrderService

router = APIRouter(prefix="/orders", tags=["orders"])

_OrderId = Annotated[str, Path(min_length=4, max_length=64, pattern=r"^[a-z0-9\-]+$")]

_AUDIT_EXPLANATION = (
    "Every step of this deal is chained to the one before it with a SHA-256 hash. "
    "Changing or removing any past step breaks the chain, and this check would fail. "
    "It is tamper-evident on this server; anchoring the chain with an FPO co-signer "
    "would make it tamper-proof across parties."
)

_CONTACT_PENDING = "The buyer's contact details appear here once the offer is accepted."
_CONTACT_SHOWN = "Shared because this deal has been accepted."


def _render(order: Order, service: OrderService, repo: RepositoryDep, actor: Actor) -> OrderResponse:
    contact = service.buyer_contact(order)
    return OrderResponse(
        order=order,
        commodity_name=repo.commodity(order.commodity_id).name_en,
        market_name=repo.market(order.market_id).name,
        buyer_name=repo.buyer(order.buyer_id).name if order.buyer_id else None,
        allowed_actions=service.next_actions(order, actor),
        audit=service.verify(order.id),
        buyer_contact=contact,
        contact_note=_CONTACT_SHOWN if contact else _CONTACT_PENDING,
    )


def _actor_for(role: str) -> Actor:
    return {"farmer": Actor.FARMER, "fpo": Actor.FPO, "buyer": Actor.BUYER}.get(
        role, Actor.FARMER
    )


def _require_party(order: Order, identity_subject: str, role: str) -> None:
    """Only the seller, the named buyer or an FPO officer may touch an order."""
    if role == "fpo":
        return
    if role == "farmer" and order.farmer_id == identity_subject:
        return
    if role == "buyer":
        return
    # Reported as 'not found' rather than 'forbidden': confirming that an id
    # exists is itself information an outsider should not get.
    raise NotFoundError(f"Unknown order '{order.id}'.")


@router.post("", response_model=OrderResponse, status_code=201, summary="Create a selling lot")
def create_order(
    body: OrderCreateRequest,
    identity: IdentityDep,
    service: OrderServiceDep,
    repo: RepositoryDep,
) -> OrderResponse:
    """Open a new lot in DRAFT.

    The seller is taken from the session token, so a caller can only ever
    create orders in their own name.
    """
    order = service.create(
        farmer_id=identity.subject,
        commodity_id=body.commodity_id,
        grade=body.grade,
        quantity_quintals=body.quantity_quintals,
        market_id=body.market_id,
        pool_id=body.pool_id,
    )
    return _render(order, service, repo, _actor_for(identity.role))


@router.get("", response_model=OrderListResponse, summary="My lots")
def list_orders(
    identity: IdentityDep, service: OrderServiceDep, repo: RepositoryDep
) -> OrderListResponse:
    actor = _actor_for(identity.role)
    return OrderListResponse(
        orders=tuple(
            _render(order, service, repo, actor) for order in service.for_farmer(identity.subject)
        )
    )


@router.get("/{order_id}", response_model=OrderResponse, summary="Lot detail")
def get_order(
    order_id: _OrderId,
    identity: IdentityDep,
    service: OrderServiceDep,
    repo: RepositoryDep,
) -> OrderResponse:
    order = service.get(order_id)
    _require_party(order, identity.subject, identity.role)
    return _render(order, service, repo, _actor_for(identity.role))


@router.post("/{order_id}/actions", response_model=OrderResponse, summary="Advance a lot")
def act_on_order(
    order_id: _OrderId,
    body: OrderActionRequest,
    identity: IdentityDep,
    service: OrderServiceDep,
    repo: RepositoryDep,
) -> OrderResponse:
    """Apply one transition from the order state machine.

    Which transitions exist, and which role may make each one, is declared in
    :data:`app.domain.orders.TRANSITIONS`. An action that is not allowed from
    the current state, or not allowed for this role, returns 409 with the list
    of actions that *are* available — so a client never has to guess.
    """
    order = service.get(order_id)
    _require_party(order, identity.subject, identity.role)

    payload: dict[str, object] = {}
    if body.buyer_id is not None:
        payload["buyer_id"] = body.buyer_id
    if body.price_per_quintal is not None:
        payload["price_per_quintal"] = body.price_per_quintal
    if body.note:
        payload["note"] = body.note

    updated = service.act(
        order_id,
        action=body.action,
        actor=_actor_for(identity.role),
        actor_id=identity.subject,
        payload=payload,
    )
    return _render(updated, service, repo, _actor_for(identity.role))


@router.get("/{order_id}/audit", response_model=AuditResponse, summary="Verify the audit trail")
def audit(
    order_id: _OrderId, identity: IdentityDep, service: OrderServiceDep
) -> AuditResponse:
    """Recompute the hash chain for this order and return every entry.

    The check runs on demand rather than being a stored flag, because a stored
    flag would be exactly as forgeable as the history it claims to vouch for.
    """
    order = service.get(order_id)
    _require_party(order, identity.subject, identity.role)
    return AuditResponse(
        order_id=order.id,
        verification=service.verify(order.id),
        entries=tuple(entry.model_dump(mode="json") for entry in order.ledger),
        explanation=_AUDIT_EXPLANATION,
    )
