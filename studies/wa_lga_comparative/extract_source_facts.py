"""Verify downloaded sources and extract short, page-numbered evidence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from pypdf import PdfReader


ROOT = Path(__file__).resolve().parent
# PDF page numbers, not printed report page numbers.
EVIDENCE = {
    "nedlands_ocm_2023_02_28.pdf": [(38, "8.0m / day infiltration"), (1, "Nedlands")],
    "carabooda_dsp_dwms_2026_08.pdf": [(23, "7 to 15 m/day"), (39, "17.68"), (39, "8 m/day")],
    "rockingham_city_centre_lwms_addendum_2021_12.pdf": [(2, "30/10/2025"), (30, "2 m/day"), (30, "790")],
    "dianella_centre_psp_lwmr_2026_08.pdf": [(20, "5 m/day"), (21, "2,255"), (21, "2,145")],
    "lot5131_jandakot_rd_treeby_lwms_2021_11.pdf": [
        (113, "6 hour"), (114, "Aquifer Storage Coefficient"), (114, "20.5"),
        (114, "28.9801"), (115, "Critical"),
    ],
    "melville_stormwater_info_sheet_2022_12.pdf": [(1, "stormwater drainage design calculator")],
    "wbh_osborne_park_sms_2025_10.pdf": [(4, "5m/day"), (4, "277")],
}


def main():
    manifest = json.loads((ROOT / "sources_manifest.json").read_text(encoding="utf-8"))
    lines = [
        "# Source verification",
        "",
        "Page numbers below are 1-based PDF page numbers. Short excerpts are included",
        "only to identify source locations; consult the original documents for context.",
        "",
    ]
    for record in manifest:
        filename = record["filename"]
        lines += [f"## {filename}", "", f"Source: {record['url']}", ""]
        if record["error"]:
            lines += [f"Download failed: {record['error']}", ""]
            continue
        path = ROOT / "sources" / filename
        if hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]:
            raise ValueError(f"Checksum mismatch: {filename}")
        reader = PdfReader(path)
        for page, term in EVIDENCE[filename]:
            text = reader.pages[page - 1].extract_text() or ""
            text = re.sub(r"\s+", " ", text)
            match = re.search(re.escape(term), text, flags=re.IGNORECASE)
            if not match:
                raise ValueError(f"{filename}, PDF page {page}: could not find {term!r}")
            excerpt = text[match.start(): min(len(text), match.end() + 24)].strip()
            lines.append(f"- PDF page {page}: “{excerpt}”")
        lines.append("")
    lines += [
        "## Important source limitations",
        "",
        "- Rockingham's Table 7-6 gives assumed infiltration areas and a rate, not",
        "  individual basin invert elevations, contributing hydrographs, or paired",
        "  groundwater levels. The supplied addendum is dated 2025, not 2021.",
        "- Carabooda uses 8 m/day in a preliminary model; the Nedlands policy",
        "  specifies an infiltration coefficient. Neither establishes a universal",
        "  cap on measured soil conductivity.",
        "- The Treeby c2 PCSump table leaves suction and clogging fields blank.",
        "  Published peak results use PCSump rainfall losses and temporal patterns;",
        "  synthetic forcing is not a like-for-like validation.",
        "- The Osborne Park document reports a Melville calculator sensitivity; the",
        "  actual calculator input workbook and equations are not in the supplied",
        "  information sheet. Its published comparison cannot be independently rerun",
        "  from these two PDFs alone.",
        "",
    ]
    (ROOT / "extracted_evidence.md").write_text("\n".join(lines), encoding="utf-8")
    print("Source checksums verified and page references extracted.")


if __name__ == "__main__":
    main()
