import logging
import os
from datetime import datetime, timezone
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
import requests
import stripe

from .auth_utils import get_current_admin, get_current_user, supabase_admin
from .legal import require_current_eula
from src.billing.credits import (
    adjust_project_credits,
    credit_project_purchase,
    normalize_project_code,
)
from src.billing.organisation import email_domain, verified_corporate_domain, WEBMAIL_DOMAINS


router = APIRouter()
LOGGER = logging.getLogger(__name__)

stripe.api_key = os.environ.get("STRIPE_API_KEY", "placeholder")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
BASIM_FRONTEND_URL = os.environ.get("BASIM_FRONTEND_URL", "").rstrip("/")
ADMIN_VERIFICATION_WEBHOOK_URL = os.environ.get("BASIM_ADMIN_VERIFICATION_WEBHOOK_URL", "")

CREDIT_PACKAGES = {
    # Keep historical package IDs for webhooks from checkout sessions already open.
    "starter": {
        "credits": 1_000,
        "unit_amount": 1_000,
        "label": "1,000 BaSIM Simulation Credits",
    },
    "standard": {
        "credits": 10_000,
        "unit_amount": 10_000,
        "label": "10,000 BaSIM Simulation Credits",
    },
    "project_pack": {
        "credits": 1_000,
        "unit_amount": 10_000,
        "label": "1,000 BaSIM Simulation Credits",
    },
}

ORGANISATION_PLANS = {
    "boutique_year": {"amount": 25_000, "interval": "year", "name": "Boutique / Solo"},
    "boutique_month": {"amount": 2_500, "interval": "month", "name": "Boutique / Solo"},
    "mid_tier": {"amount": 99_000, "interval": "year", "name": "Mid-Tier"},
    "enterprise": {"amount": 250_000, "interval": "year", "name": "Enterprise"},
}


class CreditAdjustment(BaseModel):
    project_code: str
    amount: int
    description: str


class OrganisationCheckout(BaseModel):
    tier: str
    billing: str
    request_id: UUID
    purchase_order: str = ""


def _project_code(value: str) -> str:
    try:
        return normalize_project_code(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _company_id(user: dict) -> str:
    company_id = user.get("company_id")
    if not company_id:
        raise HTTPException(
            status_code=403,
            detail="User is not assigned to a company",
        )
    return str(company_id)


def _get_project(project_code: str) -> dict | None:
    response = (
        supabase_admin.table("projects")
        .select("*")
        .eq("project_code", project_code)
        .execute()
    )
    return response.data[0] if response.data else None


def _assert_project_access(project: dict, user: dict) -> None:
    if user.get("is_admin"):
        return
    if project["company_id"] != _company_id(user):
        raise HTTPException(
            status_code=403,
            detail="Not authorized to access this project",
        )


def _checkout_return_url(
    request: Request,
    status_value: str,
    project_code: str,
) -> str:
    origin = BASIM_FRONTEND_URL or request.headers.get(
        "origin",
        "https://basim.innealta.com.au",
    ).rstrip("/")
    query = urlencode(
        {"checkout": status_value, "project_code": project_code}
    )
    return f"{origin}/billing.html?{query}"


@router.get("/balance/{project_code}")
def get_balance(project_code: str, user: dict = Depends(require_current_eula)):
    """Fetch a company-owned project's credit balance without mutating it."""
    normalized = _project_code(project_code)
    project = _get_project(normalized)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_project_access(project, user)
    return {
        "project_code": normalized,
        "credit_balance": project["credit_balance"],
    }


@router.post("/checkout/{project_code}")
def create_checkout_link(
    project_code: str,
    request: Request,
    user: dict = Depends(require_current_eula),
    package: str = "project_pack",
):
    """Create a Stripe Checkout session for a fixed project-credit package."""
    selected_package = CREDIT_PACKAGES.get(package)
    if selected_package is None or package != "project_pack":
        raise HTTPException(status_code=400, detail="Invalid credit package")
    normalized = _project_code(project_code)
    company_id = _company_id(user)
    project = _get_project(normalized)
    if project is None:
        supabase_admin.table("projects").insert(
            {
                "project_code": normalized,
                "company_id": company_id,
                "credit_balance": 0,
            }
        ).execute()
    else:
        _assert_project_access(project, user)

    try:
        checkout_session = stripe.checkout.Session.create(
            payment_method_types=["card"],
            line_items=[
                {
                    "price_data": {
                        "currency": "aud",
                        "product_data": {
                            "name": selected_package["label"],
                        },
                        "unit_amount": selected_package["unit_amount"],
                    },
                    "quantity": 1,
                }
            ],
            mode="payment",
            success_url=_checkout_return_url(
                request,
                "success",
                normalized,
            ),
            cancel_url=_checkout_return_url(
                request,
                "cancelled",
                normalized,
            ),
            client_reference_id=normalized,
            metadata={
                "project_code": normalized,
                "user_id": user["id"],
                "credit_package": package,
                "credits": str(selected_package["credits"]),
            },
        )
        return {"payment_url": checkout_session.url}
    except Exception as exc:
        LOGGER.exception("Failed to create Stripe checkout for %s", normalized)
        raise HTTPException(
            status_code=502,
            detail="Unable to create checkout",
        ) from exc


@router.post("/organisation/checkout")
def create_organisation_checkout(
    selection: OrganisationCheckout,
    request: Request,
    user: dict = Depends(require_current_eula),
):
    plan = ORGANISATION_PLANS.get(selection.tier)
    if plan is None or selection.billing not in ("card", "invoice"):
        raise HTTPException(status_code=400, detail="Invalid organisation plan")
    if (selection.tier == "enterprise" and selection.billing != "invoice") or (
        selection.tier.startswith("boutique_") and selection.billing != "card"
    ):
        raise HTTPException(status_code=400, detail="Billing method is not available for this plan")
    purchase_order = selection.purchase_order.strip()
    if len(purchase_order) > 100 or (selection.tier == "enterprise" and not purchase_order):
        raise HTTPException(status_code=400, detail="Enter a purchase order number of up to 100 characters")
    domain = verified_corporate_domain(user)
    if domain.endswith(".gov.au"):
        raise HTTPException(status_code=400, detail="Government email addresses already receive free access")
    if not ADMIN_VERIFICATION_WEBHOOK_URL or not STRIPE_WEBHOOK_SECRET:
        raise HTTPException(status_code=503, detail="Organisation billing is not configured")
    email = str(user["email"]).strip().lower()
    metadata = {
        "basim_domain": domain,
        "basim_tier": selection.tier,
        "basim_email": email,
        "basim_user_id": str(user["id"]),
    }
    key = f"basim-{user['id']}-{selection.request_id}"
    try:
        if selection.billing == "card":
            session = stripe.checkout.Session.create(
                mode="subscription",
                payment_method_types=["card"],
                customer_email=email,
                line_items=[{
                    "price_data": {
                        "currency": "aud",
                        "unit_amount": plan["amount"],
                        "recurring": {"interval": plan["interval"]},
                        "product_data": {"name": f"BaSIM {plan['name']}"},
                    },
                    "quantity": 1,
                }],
                subscription_data={"metadata": metadata},
                success_url=_checkout_return_url(request, "success", ""),
                cancel_url=_checkout_return_url(request, "cancelled", ""),
                idempotency_key=f"{key}-checkout",
            )
            return {"payment_url": session.url}

        customer_options = {"email": email, "metadata": metadata}
        if purchase_order:
            customer_options["invoice_settings"] = {
                "custom_fields": [{"name": "Purchase order", "value": purchase_order}]
            }
        customer = stripe.Customer.create(**customer_options, idempotency_key=f"{key}-customer")
        price = stripe.Price.create(
            currency="aud",
            unit_amount=plan["amount"],
            recurring={"interval": "year"},
            product_data={"name": f"BaSIM {plan['name']}"},
            idempotency_key=f"{key}-price",
        )
        stripe.Subscription.create(
            customer=customer.id,
            items=[{"price": price.id}],
            collection_method="send_invoice",
            days_until_due=7,
            metadata=metadata,
            idempotency_key=f"{key}-subscription",
        )
        return {"status": "invoice_pending"}
    except stripe.error.StripeError as exc:
        LOGGER.exception("Failed to create organisation checkout")
        raise HTTPException(status_code=502, detail="Unable to create organisation billing") from exc


def _record_paid_invoice(invoice: dict) -> None:
    subscription_id = invoice.get("subscription")
    if not subscription_id:
        subscription_id = (
            (invoice.get("parent") or {}).get("subscription_details") or {}
        ).get("subscription")
    if not subscription_id:
        return
    subscription = stripe.Subscription.retrieve(subscription_id)
    metadata = subscription.get("metadata") or {}
    if not metadata.get("basim_domain"):
        return
    domain = metadata["basim_domain"]
    email = metadata.get("basim_email", "")
    tier = metadata.get("basim_tier", "")
    if tier not in ORGANISATION_PLANS or email_domain(email) != domain or domain in WEBMAIL_DOMAINS:
        raise HTTPException(status_code=400, detail="Invalid subscription metadata")
    ends = [
        line.get("period", {}).get("end")
        for line in invoice.get("lines", {}).get("data", [])
        if line.get("period", {}).get("end")
    ]
    if not ends or not ADMIN_VERIFICATION_WEBHOOK_URL:
        raise HTTPException(status_code=503, detail="Organisation payment processing is not configured")
    paid_through = datetime.fromtimestamp(max(ends), timezone.utc).isoformat()
    supabase_admin.rpc("record_organisation_payment", {
        "p_subscription_id": subscription_id,
        "p_domain": domain,
        "p_tier": tier,
        "p_email": email,
        "p_paid_through": paid_through,
    }).execute()
    alerts = (
        supabase_admin.table("organisation_verification_alerts")
        .select("*").eq("domain", domain).execute().data
    )
    if not alerts:
        raise RuntimeError("Organisation verification alert was not recorded")
    if not alerts[0].get("notified_at"):
        alert = alerts[0]
        response = requests.post(
            ADMIN_VERIFICATION_WEBHOOK_URL,
            json={"domain": domain, "user_email": alert["purchaser_email"], "tier": alert["tier"]},
            timeout=10,
        )
        response.raise_for_status()
        (
            supabase_admin.table("organisation_verification_alerts")
            .update({"notified_at": datetime.now(timezone.utc).isoformat()})
            .eq("domain", domain).execute()
        )


@router.post("/webhook/stripe")
async def stripe_webhook(request: Request):
    """Verify Stripe events and idempotently credit completed purchases."""
    if not STRIPE_WEBHOOK_SECRET:
        raise HTTPException(
            status_code=503,
            detail="Stripe webhook is not configured",
        )
    signature = request.headers.get("stripe-signature")
    if not signature:
        raise HTTPException(status_code=400, detail="Missing Stripe signature")

    try:
        event = stripe.Webhook.construct_event(
            await request.body(),
            signature,
            STRIPE_WEBHOOK_SECRET,
        )
    except (ValueError, stripe.error.SignatureVerificationError) as exc:
        raise HTTPException(
            status_code=400,
            detail="Invalid Stripe webhook",
        ) from exc

    if event["type"] == "invoice.paid":
        try:
            await run_in_threadpool(_record_paid_invoice, event["data"]["object"])
        except Exception as exc:
            LOGGER.exception("Failed to process organisation invoice")
            raise HTTPException(status_code=502, detail="Unable to process organisation invoice") from exc
    elif event["type"] == "checkout.session.completed":
        session = event["data"]["object"]
        if session.get("mode") == "subscription":
            return {"status": "ok"}
        if session.get("payment_status") != "paid":
            return {"status": "ignored", "reason": "payment_not_paid"}
        metadata = session.get("metadata", {})
        project_code = metadata.get("project_code")
        user_id = metadata.get("user_id")
        package = metadata.get("credit_package")
        selected_package = CREDIT_PACKAGES.get(package or "")
        if not project_code or not user_id or selected_package is None:
            raise HTTPException(
                status_code=400,
                detail="Checkout metadata is incomplete",
            )
        credit_project_purchase(
            project_code,
            user_id,
            session["id"],
            amount=selected_package["credits"],
        )

    return {"status": "ok"}


@router.post("/admin/adjust_credits")
def admin_adjust_credits(
    adjustment: CreditAdjustment,
    admin: dict = Depends(get_current_admin),
):
    """Atomically add or deduct credits as an administrator."""
    balance = adjust_project_credits(
        adjustment.project_code,
        str(admin["id"]),
        adjustment.amount,
        adjustment.description,
    )
    return {
        "status": "success",
        "adjusted": adjustment.amount,
        "balance": balance,
    }