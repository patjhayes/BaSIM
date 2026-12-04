import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";
import { describe, expect, it } from "vitest";

const readPage = name => new JSDOM(readFileSync(new URL(`../${name}`, import.meta.url), "utf8")).window.document;
const text = element => element.textContent.replace(/\s+/g, " ").trim();

describe("public FAQ", () => {
  it("keeps all questions and answers in initial HTML and mirrors them in FAQPage schema", () => {
    const doc = readPage("faq.html");
    const schema = JSON.parse(doc.head.querySelector('script[type="application/ld+json"]').textContent);
    const faq = schema["@graph"].find(entity => entity["@type"] === "FAQPage");
    const software = schema["@graph"].find(entity => entity["@type"] === "SoftwareApplication");
    const organization = schema["@graph"].find(entity => entity["@type"] === "Organization");
    const articles = [...doc.querySelectorAll(".faq-item")];

    expect(articles).toHaveLength(8);
    expect(faq.about["@id"]).toBe(software["@id"]);
    expect(software.publisher["@id"]).toBe(organization["@id"]);
    expect(faq.mainEntity).toHaveLength(articles.length);
    for (const [index, article] of articles.entries()) {
      const heading = article.querySelector("h3[id]");
      const answer = article.querySelector(".answer");
      expect(heading).not.toBeNull();
      expect(answer.querySelector("p")).not.toBeNull();
      expect(answer.closest("[hidden], [aria-hidden='true'], details:not([open])")).toBeNull();
      expect(faq.mainEntity[index].name).toBe(text(heading));
      expect(faq.mainEntity[index]["@id"]).toBe(`https://basim.innealta.com.au/faq.html#${heading.id}`);
      expect(heading.querySelector("a").getAttribute("href")).toBe(`#${heading.id}`);
      expect(faq.mainEntity[index].acceptedAnswer.text).toBe(text(answer));
    }
    const ids = [...doc.querySelectorAll("[id]")].map(element => element.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const link of doc.querySelectorAll(".categories a")) {
      expect(doc.getElementById(link.getAttribute("href").slice(1))).not.toBeNull();
    }
    expect(doc.querySelector('link[rel="canonical"]').href).toBe("https://basim.innealta.com.au/faq.html");
  });

  it("links to the public FAQ from the product navigation and footer", () => {
    const doc = readPage("product.html");
    expect(doc.querySelector('header nav a[href="/faq.html"]')).not.toBeNull();
    expect(doc.querySelector('footer a[href="/faq.html"]')).not.toBeNull();
  });
});
