"""Verified corporate-domain subscription access."""

from datetime import datetime, timezone
import logging
import re

from fastapi import HTTPException
import stripe

from src.api.auth_utils import supabase_admin


LOGGER = logging.getLogger(__name__)
WEBMAIL_DOMAINS = frozenset({
    "gmail.com", "outlook.com", "hotmail.com", "yahoo.com",
    "icloud.com", "proton.me", "live.com", "me.com", "msn.com",
})
PERSONAL_EMAIL_MESSAGE = (
    "Please sign in with a work email address, or purchase the "
    "$100 AUD Project Credit Pack (1,000 simulations) instead."
)
DOMAIN_PATTERN = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def email_domain(email: str) -> str:
    parts = email.strip().lower().split("@")
    if len(parts) != 2 or not parts[0] or not DOMAIN_PATTERN.fullmatch(parts[1]):
        raise HTTPException(status_code=403, detail="A valid email address is required")
    return parts[1]


def verified_corporate_domain(user: dict) -> str:
    email = str(user.get("email") or "").strip().lower()
    domain = email_domain(email)
    if domain in WEBMAIL_DOMAINS:
        raise HTTPException(status_code=403, detail=PERSONAL_EMAIL_MESSAGE)
    try:
        result = supabase_admin.auth.admin.get_user_by_id(str(user["id"]))
        account = result.user
    except Exception as exc:
        LOGGER.exception("Unable to verify account email for organisation access")
        raise HTTPException(status_code=503, detail="Unable to verify your email address") from exc
    if (
        account is None
        or not account.email_confirmed_at
        or str(account.email or "").strip().lower() != email
    ):
        raise HTTPException(status_code=403, detail="Please verify your work email address first")
    return domain


def has_organisation_access(user: dict) -> bool:
    email = str(user.get("email") or "")
    try:
        domain = email_domain(email)
    except HTTPException:
        return False
    if domain in WEBMAIL_DOMAINS:
        return False
    try:
        response = (
            supabase_admin.table("organisation_subscriptions")
            .select("stripe_subscription_id,paid_through")
            .eq("domain", domain)
            .gt("paid_through", datetime.now(timezone.utc).isoformat())
            .execute()
        )
        if not response.data:
            return False
        verified_corporate_domain(user)
        for row in response.data:
            subscription = stripe.Subscription.retrieve(row["stripe_subscription_id"])
            if subscription.status == "active":
                return True
        return False
    except HTTPException:
        raise
    except Exception as exc:
        LOGGER.exception("Unable to check organisation subscription")
        raise HTTPException(status_code=503, detail="Organisation billing is unavailable") from exc
