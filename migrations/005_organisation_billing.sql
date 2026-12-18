-- Paid domain entitlements are written only by the backend service role.
CREATE TABLE public.organisation_subscriptions (
    stripe_subscription_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    tier TEXT NOT NULL,
    purchaser_email TEXT NOT NULL,
    paid_through TIMESTAMP WITH TIME ZONE NOT NULL
);
CREATE INDEX organisation_subscriptions_domain_idx
    ON public.organisation_subscriptions (domain);
ALTER TABLE public.organisation_subscriptions ENABLE ROW LEVEL SECURITY;

CREATE TABLE public.organisation_verification_alerts (
    domain TEXT PRIMARY KEY,
    purchaser_email TEXT NOT NULL,
    tier TEXT NOT NULL,
    notified_at TIMESTAMP WITH TIME ZONE
);
ALTER TABLE public.organisation_verification_alerts ENABLE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION public.record_organisation_payment(
    p_subscription_id TEXT, p_domain TEXT, p_tier TEXT,
    p_email TEXT, p_paid_through TIMESTAMP WITH TIME ZONE
) RETURNS VOID LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    INSERT INTO public.organisation_subscriptions
        (stripe_subscription_id, domain, tier, purchaser_email, paid_through)
    VALUES (p_subscription_id, p_domain, p_tier, p_email, p_paid_through)
    ON CONFLICT (stripe_subscription_id) DO UPDATE
        SET paid_through = GREATEST(organisation_subscriptions.paid_through, EXCLUDED.paid_through);

    INSERT INTO public.organisation_verification_alerts (domain, purchaser_email, tier)
    VALUES (p_domain, p_email, p_tier)
    ON CONFLICT (domain) DO NOTHING;
END;
$$;
REVOKE ALL ON FUNCTION public.record_organisation_payment(TEXT, TEXT, TEXT, TEXT, TIMESTAMP WITH TIME ZONE)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.record_organisation_payment(TEXT, TEXT, TEXT, TEXT, TIMESTAMP WITH TIME ZONE)
    TO service_role;

-- Existing proton.me profiles previously shared a single company. Leave its
-- projects untouched for an administrator to verify and reassign individually.
INSERT INTO public.companies (id, name, is_solo)
SELECT 'solo_' || id::TEXT, 'Personal Workspace', true
FROM public.profiles
WHERE lower(split_part(email, '@', 2)) = 'proton.me'
ON CONFLICT (id) DO NOTHING;

UPDATE public.profiles
SET company_id = 'solo_' || id::TEXT
WHERE lower(split_part(email, '@', 2)) = 'proton.me'
  AND company_id IS DISTINCT FROM 'solo_' || id::TEXT;

CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    domain TEXT;
    is_generic BOOLEAN;
    comp_id TEXT;
    comp_name TEXT;
    generic_domains TEXT[] := ARRAY[
        'gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'live.com',
        'icloud.com', 'me.com', 'msn.com', 'proton.me'
    ];
BEGIN
    domain := lower(split_part(NEW.email, '@', 2));
    is_generic := domain = ANY(generic_domains);
    IF is_generic THEN
        comp_id := 'solo_' || NEW.id::TEXT;
        comp_name := 'Personal Workspace';
    ELSE
        comp_id := domain;
        comp_name := domain;
    END IF;
    INSERT INTO public.companies (id, name, is_solo)
    VALUES (comp_id, comp_name, is_generic) ON CONFLICT (id) DO NOTHING;
    INSERT INTO public.profiles (id, email, company_id, is_admin, eula_version, eula_accepted_at)
    VALUES (
        NEW.id, NEW.email, comp_id,
        CASE WHEN NEW.email = 'Patrick@innealta.com.au' THEN true ELSE false END,
        CASE WHEN NEW.raw_user_meta_data ->> 'eula_accepted' = 'true'
                  AND NEW.raw_user_meta_data ->> 'eula_version' = '2026-12-18'
             THEN '2026-12-18' ELSE NULL END,
        CASE WHEN NEW.raw_user_meta_data ->> 'eula_accepted' = 'true'
                  AND NEW.raw_user_meta_data ->> 'eula_version' = '2026-12-18'
             THEN timezone('utc'::text, now()) ELSE NULL END
    );
    RETURN NEW;
END;
$$;
