const betaNow = Date.now();
const betaActive = betaNow >= Date.parse("2026-11-18T02:54:00Z")
  && betaNow < Date.parse("2026-12-31T16:00:00Z");
document.querySelectorAll("[data-beta-notice]").forEach(element => { element.hidden = !betaActive; });
document.querySelectorAll("[data-outside-beta]").forEach(element => { element.hidden = betaActive; });
