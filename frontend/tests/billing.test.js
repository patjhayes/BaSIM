import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";
import { describe, expect, it, vi } from "vitest";

function billingPage(fetch) {
  const html = readFileSync(new URL("../billing.html", import.meta.url), "utf8");
  const dom = new JSDOM(html, { url: "https://basim.example/billing.html", runScripts: "outside-only" });
  const { window } = dom;
  window.BASIM_CONFIG = {};
  window.supabase = { createClient: () => ({ auth: { getSession: async () => ({ data: { session: { access_token: "test" } } }) } }) };
  window.fetch = fetch;
  const scripts = window.document.querySelectorAll("script");
  window.eval(scripts[scripts.length - 1].textContent);
  return window;
}

describe("billing selection", () => {
  it("submits an annual invoice selection without requiring a project code", async () => {
    const fetch = vi.fn(async () => ({ ok: true, json: async () => ({ status: "invoice_pending" }) }));
    const window = billingPage(fetch);
    const doc = window.document;
    const option = doc.querySelector('[value="mid_invoice"]');
    option.checked = true;
    option.dispatchEvent(new window.Event("change"));
    expect(doc.querySelector("#project-fields").hidden).toBe(true);
    doc.querySelector("#buy-credits").click();
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledOnce());
    const [url, request] = fetch.mock.calls[0];
    expect(url).toBe("/api/billing/organisation/checkout");
    expect(JSON.parse(request.body)).toMatchObject({ tier: "mid_tier", billing: "invoice" });
    await vi.waitFor(() => expect(doc.querySelector("#message").textContent).toContain("after payment"));
    window.close();
  });

  describe("beta notice", () => {
    it.each([
      ["2026-12-31T15:59:59Z", true],
      ["2026-12-31T16:00:00Z", false],
    ])("reflects the beta deadline at %s", (now, active) => {
      const dom = new JSDOM('<span data-beta-notice hidden>Beta</span><span data-outside-beta>Plans</span>', {
        runScripts: "outside-only",
      });
      dom.window.Date.now = () => Date.parse(now);
      dom.window.eval(readFileSync(new URL("../public/static/beta-notice.js", import.meta.url), "utf8"));
      expect(dom.window.document.querySelector("[data-beta-notice]").hidden).toBe(!active);
      expect(dom.window.document.querySelector("[data-outside-beta]").hidden).toBe(active);
      dom.window.close();
    });
  });

  it("shows a friendly server rejection for personal email addresses", async () => {
    const fetch = vi.fn(async () => ({
      ok: false,
      json: async () => ({ detail: "Please sign in with a work email address, or purchase the $100 AUD Project Credit Pack (1,000 simulations) instead." }),
    }));
    const window = billingPage(fetch);
    const option = window.document.querySelector('[value="boutique_year"]');
    option.checked = true;
    option.dispatchEvent(new window.Event("change"));
    window.document.querySelector("#buy-credits").click();
    await vi.waitFor(() => expect(window.document.querySelector("#message").textContent).toContain("Project Credit Pack"));
    expect(window.document.querySelector("#buy-credits").disabled).toBe(false);
    window.close();
  });
});
