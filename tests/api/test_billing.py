from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest
from starlette.requests import Request

from src.api import billing
from src.billing import organisation


class ProjectQuery:
    def __init__(self, project: dict | None) -> None:
        self.project = project
        self.inserted = None

    def select(self, _columns: str):
        return self

    def eq(self, _column: str, _value: str):
        return self

    def insert(self, payload: dict):
        self.inserted = payload
        return self

    def execute(self):
        return SimpleNamespace(data=[self.project] if self.project else [])


class SupabaseStub:
    def __init__(self, project: dict | None) -> None:
        self.query = ProjectQuery(project)

    def table(self, table_name: str):
        assert table_name == "projects"
        return self.query


def _request(path: str = "/api/billing/checkout/project-1") -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": path,
            "headers": [(b"origin", b"https://basim.innealta.com.au")],
        }
    )


def test_balance_lookup_is_read_only_for_unknown_project(monkeypatch) -> None:
    supabase = SupabaseStub(None)
    monkeypatch.setattr(billing, "supabase_admin", supabase)

    with pytest.raises(HTTPException) as error:
        billing.get_balance(
            " project-1 ",
            {"id": "user-1", "company_id": "company-1", "is_admin": False},
        )

    assert error.value.status_code == 404
    assert supabase.query.inserted is None


def test_checkout_registers_project_and_returns_to_static_page(monkeypatch) -> None:
    supabase = SupabaseStub(None)
    create_session = Mock(return_value=SimpleNamespace(url="https://stripe.test/pay"))
    monkeypatch.setattr(billing, "supabase_admin", supabase)
    monkeypatch.setattr(billing.stripe.checkout.Session, "create", create_session)
    monkeypatch.setattr(billing, "BASIM_FRONTEND_URL", "")

    response = billing.create_checkout_link(
        " project-1 ",
        _request(),
        {"id": "user-1", "company_id": "company-1", "is_admin": False},
    )

    assert response == {"payment_url": "https://stripe.test/pay"}
    assert supabase.query.inserted == {
        "project_code": "PROJECT-1",
        "company_id": "company-1",
        "credit_balance": 0,
    }
    checkout = create_session.call_args.kwargs
    assert checkout["client_reference_id"] == "PROJECT-1"
    assert checkout["success_url"] == (
        "https://basim.innealta.com.au/billing.html?"
        "checkout=success&project_code=PROJECT-1"
    )
    assert checkout["cancel_url"] == (
        "https://basim.innealta.com.au/billing.html?"
        "checkout=cancelled&project_code=PROJECT-1"
    )
    assert checkout["line_items"][0]["price_data"]["unit_amount"] == 10000
    assert checkout["metadata"]["credit_package"] == "project_pack"
    assert checkout["metadata"]["credits"] == "1000"


def test_old_packages_cannot_be_purchased():
    with pytest.raises(HTTPException) as error:
        billing.create_checkout_link(
            "project-1", _request(), package="standard",
            user={"id": "user-1", "company_id": "company-1"},
        )
    assert error.value.status_code == 400


def test_webhook_requires_configuration(monkeypatch) -> None:
    monkeypatch.setattr(billing, "STRIPE_WEBHOOK_SECRET", "")

    with pytest.raises(HTTPException) as error:
        asyncio.run(billing.stripe_webhook(_request("/api/billing/webhook/stripe")))

    assert error.value.status_code == 503


def test_paid_webhook_uses_session_id_for_idempotent_credit(monkeypatch) -> None:
    event = {
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": "cs_test_123",
                "payment_status": "paid",
                "metadata": {
                    "project_code": "PROJECT-1",
                    "user_id": "user-1",
                    "credit_package": "starter",
                    "credits": "1000",
                },
            }
        },
    }
    credit = Mock(return_value=1000)
    monkeypatch.setattr(billing, "STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setattr(billing.stripe.Webhook, "construct_event", Mock(return_value=event))
    monkeypatch.setattr(billing, "credit_project_purchase", credit)
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/billing/webhook/stripe",
            "headers": [(b"stripe-signature", b"signed")],
        },
        receive=AsyncMock(
            return_value={"type": "http.request", "body": b"{}"}
        ),
    )

    response = asyncio.run(billing.stripe_webhook(request))

    assert response == {"status": "ok"}
    credit.assert_called_once_with(
        "PROJECT-1", "user-1", "cs_test_123", amount=1000
    )


def test_paid_webhook_credits_selected_package(monkeypatch) -> None:
    event = {
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": "cs_test_10000",
                "payment_status": "paid",
                "metadata": {
                    "project_code": "PROJECT-1",
                    "user_id": "user-1",
                    "credit_package": "standard",
                    "credits": "10000",
                },
            }
        },
    }
    credit = Mock(return_value=10_000)
    monkeypatch.setattr(billing, "STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setattr(billing.stripe.Webhook, "construct_event", Mock(return_value=event))
    monkeypatch.setattr(billing, "credit_project_purchase", credit)
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/billing/webhook/stripe",
            "headers": [(b"stripe-signature", b"signed")],
        },
        receive=AsyncMock(return_value={"type": "http.request", "body": b"{}"}),
    )

    asyncio.run(billing.stripe_webhook(request))

    credit.assert_called_once_with(
        "PROJECT-1", "user-1", "cs_test_10000", amount=10_000
    )


@pytest.mark.parametrize(
    ("tier", "amount", "interval"),
    [("boutique_year", 25000, "year"), ("boutique_month", 2500, "month"), ("mid_tier", 99000, "year")],
)
def test_organisation_card_checkout(monkeypatch, tier, amount, interval):
    create = Mock(return_value=SimpleNamespace(url="https://stripe.test/pay"))
    monkeypatch.setattr(billing, "verified_corporate_domain", Mock(return_value="company.com.au"))
    monkeypatch.setattr(billing, "ADMIN_VERIFICATION_WEBHOOK_URL", "https://admin.example.test/hook")
    monkeypatch.setattr(billing, "STRIPE_WEBHOOK_SECRET", "test")
    monkeypatch.setattr(billing.stripe.checkout.Session, "create", create)
    result = billing.create_organisation_checkout(
        billing.OrganisationCheckout(tier=tier, billing="card", request_id=uuid4()),
        _request(), {"id": "user-1", "email": "user@company.com.au"},
    )
    price = create.call_args.kwargs["line_items"][0]["price_data"]
    assert result["payment_url"] == "https://stripe.test/pay"
    assert (price["currency"], price["unit_amount"], price["recurring"]["interval"]) == ("aud", amount, interval)
    assert create.call_args.kwargs["subscription_data"]["metadata"]["basim_domain"] == "company.com.au"


@pytest.mark.parametrize(("tier", "amount"), [("mid_tier", 99000), ("enterprise", 250000)])
def test_invoice_checkout_uses_seven_day_terms(monkeypatch, tier, amount):
    monkeypatch.setattr(billing, "verified_corporate_domain", Mock(return_value="company.com.au"))
    monkeypatch.setattr(billing, "ADMIN_VERIFICATION_WEBHOOK_URL", "https://admin.example.test/hook")
    monkeypatch.setattr(billing, "STRIPE_WEBHOOK_SECRET", "test")
    customer = Mock(return_value=SimpleNamespace(id="cus_123"))
    price = Mock(return_value=SimpleNamespace(id="price_123"))
    subscription = Mock()
    monkeypatch.setattr(billing.stripe.Customer, "create", customer)
    monkeypatch.setattr(billing.stripe.Price, "create", price)
    monkeypatch.setattr(billing.stripe.Subscription, "create", subscription)
    result = billing.create_organisation_checkout(
        billing.OrganisationCheckout(tier=tier, billing="invoice", request_id=uuid4(), purchase_order="PO-123"),
        _request(), {"id": "user-1", "email": "user@company.com.au"},
    )
    assert result == {"status": "invoice_pending"}
    assert price.call_args.kwargs["unit_amount"] == amount
    assert subscription.call_args.kwargs["days_until_due"] == 7
    assert subscription.call_args.kwargs["collection_method"] == "send_invoice"
    assert customer.call_args.kwargs["invoice_settings"]["custom_fields"][0]["value"] == "PO-123"


def test_paid_subscription_invoice_records_entitlement_and_alert(monkeypatch):
    subscription = {"metadata": {
        "basim_domain": "company.com.au", "basim_email": "user@company.com.au",
        "basim_tier": "enterprise",
    }}
    monkeypatch.setattr(billing.stripe.Subscription, "retrieve", Mock(return_value=subscription))
    monkeypatch.setattr(billing, "ADMIN_VERIFICATION_WEBHOOK_URL", "https://admin.example.test/hook")
    query = Mock()
    query.select.return_value.eq.return_value.execute.return_value.data = [{
        "notified_at": None, "purchaser_email": "user@company.com.au", "tier": "enterprise",
    }]
    query.update.return_value.eq.return_value.execute.return_value = None
    db = Mock()
    db.table.return_value = query
    monkeypatch.setattr(billing, "supabase_admin", db)
    post = Mock()
    monkeypatch.setattr(billing.requests, "post", post)
    billing._record_paid_invoice({
        "parent": {"subscription_details": {"subscription": "sub_123"}},
        "lines": {"data": [{"period": {"end": 2000000000}}]},
    })
    assert db.rpc.call_args.args[1]["p_subscription_id"] == "sub_123"
    assert db.rpc.call_args.args[1]["p_paid_through"].startswith("2033-")
    assert post.call_args.kwargs["json"] == {
        "domain": "company.com.au", "user_email": "user@company.com.au", "tier": "enterprise",
    }


def test_verification_alert_failure_is_not_silenced(monkeypatch):
    monkeypatch.setattr(billing, "_record_paid_invoice", Mock(side_effect=RuntimeError("unavailable")))
    monkeypatch.setattr(billing, "STRIPE_WEBHOOK_SECRET", "test")
    monkeypatch.setattr(billing.stripe.Webhook, "construct_event", Mock(return_value={
        "type": "invoice.paid", "data": {"object": {}},
    }))
    request = Request(
        {"type": "http", "method": "POST", "path": "/", "headers": [(b"stripe-signature", b"test")]},
        receive=AsyncMock(return_value={"type": "http.request", "body": b"{}"}),
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(billing.stripe_webhook(request))
    assert error.value.status_code == 502


@pytest.mark.parametrize("domain", [
    "gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com", "proton.me",
])
def test_personal_email_cannot_buy_organisation_plan(domain):
    with pytest.raises(HTTPException) as error:
        organisation.verified_corporate_domain({"id": "user-1", "email": f"user@{domain.upper()}"})
    assert error.value.status_code == 403
    assert "$100 AUD Project Credit Pack (1,000 simulations)" in error.value.detail


def test_work_email_must_be_confirmed_and_match_account(monkeypatch):
    lookup = Mock(return_value=SimpleNamespace(user=SimpleNamespace(
        email="user@company.com.au", email_confirmed_at=None,
    )))
    db = Mock()
    db.auth.admin.get_user_by_id = lookup
    monkeypatch.setattr(organisation, "supabase_admin", db)
    user = {"id": "user-1", "email": "user@company.com.au"}
    with pytest.raises(HTTPException) as error:
        organisation.verified_corporate_domain(user)
    assert error.value.status_code == 403
    lookup.return_value.user.email_confirmed_at = "2026-12-18T00:00:00Z"
    assert organisation.verified_corporate_domain(user) == "company.com.au"
    lookup.return_value.user.email = "user@other.com"
    with pytest.raises(HTTPException):
        organisation.verified_corporate_domain(user)


@pytest.mark.parametrize(("status", "expected"), [("active", True), ("canceled", False), ("past_due", False)])
def test_domain_access_requires_paid_record_and_active_subscription(monkeypatch, status, expected):
    query = Mock()
    query.select.return_value.eq.return_value.gt.return_value.execute.return_value.data = [
        {"stripe_subscription_id": "sub_123", "paid_through": "2099-01-01T00:00:00Z"},
    ]
    db = Mock()
    db.table.return_value = query
    monkeypatch.setattr(organisation, "supabase_admin", db)
    verify = Mock(return_value="company.com.au")
    monkeypatch.setattr(organisation, "verified_corporate_domain", verify)
    monkeypatch.setattr(organisation.stripe.Subscription, "retrieve", Mock(return_value=SimpleNamespace(status=status)))
    assert organisation.has_organisation_access({"id": "colleague", "email": "other@company.com.au"}) is expected
    assert query.select.return_value.eq.call_args.args == ("domain", "company.com.au")
    verify.assert_called_once()


def test_domain_without_paid_record_has_no_access(monkeypatch):
    db = Mock()
    db.table.return_value.select.return_value.eq.return_value.gt.return_value.execute.return_value.data = []
    monkeypatch.setattr(organisation, "supabase_admin", db)
    verify = Mock()
    monkeypatch.setattr(organisation, "verified_corporate_domain", verify)
    assert not organisation.has_organisation_access({"id": "user-1", "email": "user@company.com.au"})
    verify.assert_not_called()


def test_organisation_checkout_route_rejects_personal_email_before_stripe(monkeypatch):
    app = FastAPI()
    app.include_router(billing.router, prefix="/api/billing")
    app.dependency_overrides[billing.require_current_eula] = lambda: {
        "id": "user-1", "email": "user@gmail.com",
    }
    create = Mock()
    monkeypatch.setattr(billing.stripe.checkout.Session, "create", create)
    with TestClient(app) as client:
        response = client.post("/api/billing/organisation/checkout", json={
            "tier": "boutique_year", "billing": "card", "request_id": str(uuid4()),
        })
    assert response.status_code == 403
    assert "Project Credit Pack" in response.json()["detail"]
    create.assert_not_called()