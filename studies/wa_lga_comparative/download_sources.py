"""Download and fingerprint the public documents used by the WA study."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
SOURCES = {
    "nedlands_ocm_2023_02_28.pdf": "https://www.nedlands.wa.gov.au/council-meetings/ordinary-council-meeting/ordinary-council-meeting-28-february-2023/514/documents/2023-council-meeting-agenda-28-february.pdf",
    "carabooda_dsp_dwms_2026_08.pdf": "https://www.wa.gov.au/system/files/2026-09/carabooda-dsp-appendix-6-district-water-management-strategy-pentium-rev-0-3-aug-2026.pdf",
    "rockingham_city_centre_lwms_addendum_2021_12.pdf": "https://rockingham.wa.gov.au/getContentAsset/941ea8a6-2db2-4eee-985e-f44ba0347bd6/3ca954ad-3848-47c6-8f97-68cebe0b47a2/Appendix-1-Water-Management-Strategy.pdf?language=en",
    "dianella_centre_psp_lwmr_2026_08.pdf": "https://www.stirling.wa.gov.au/awcontent/Web/Documents/City%20and%20Council/Shaping%20our%20City/Strategies%20and%20plans/Appendix-D-Water-Management-Report.pdf",
    "lot5131_jandakot_rd_treeby_lwms_2021_11.pdf": "https://hdp-au-prod-app-ckbr-comment-files.s3.ap-southeast-2.amazonaws.com/5017/2379/3177/2d93c7a2e219e7066914bf875a42c8a7_Appendix_4_-_Local_Water_Management_Strategy.pdf",
    "melville_stormwater_info_sheet_2022_12.pdf": "https://www.melvillecity.com.au/getContentAsset/64d360f7-116c-4f50-a80b-c1b1e5b44d4c/3ca954ad-3848-47c6-8f97-68cebe0b47a2/Stormwater-Drainage-Information-Sheet.pdf?language=en",
    "wbh_osborne_park_sms_2025_10.pdf": "https://haveyoursay.dplh.wa.gov.au/104476/widgets/478060/documents/319947",
}
USER_AGENT = "Mozilla/5.0 (compatible; BaSIM research source verification)"
MAX_BYTES = 250 * 1024 * 1024


def download(filename, url):
    dest = ROOT / "sources" / filename
    temp = dest.with_suffix(".part")
    record = {
        "url": url, "download_url": url, "filename": filename, "http_status": None,
        "size_bytes": None, "downloaded_at_utc": None, "sha256": None, "error": None,
    }
    if filename == "wbh_osborne_park_sms_2025_10.pdf":
        # The public landing page's document_show script redirects to /download.
        record["download_url"] = url + "/download"
    for attempt in range(3):
        digest = hashlib.sha256()
        size = 0
        try:
            with urlopen(Request(record["download_url"], headers={"User-Agent": USER_AGENT}), timeout=45) as response:
                record["http_status"] = response.status
                with temp.open("wb") as stream:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise ValueError("Document exceeds the 250 MiB download limit.")
                        digest.update(chunk)
                        stream.write(chunk)
            with temp.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    raise ValueError("Response is not a PDF (missing %PDF- header).")
            temp.replace(dest)
            record.update(size_bytes=size, sha256=digest.hexdigest(), error=None,
                          downloaded_at_utc=datetime.now(timezone.utc).isoformat())
            print(f"OK {filename}: {size} bytes", flush=True)
            return record
        except (HTTPError, URLError, OSError, ValueError, TimeoutError) as exc:
            if isinstance(exc, HTTPError):
                record["http_status"] = exc.code
            record["error"] = f"{type(exc).__name__}: {exc}"
            if temp.exists():
                temp.unlink()
            if attempt < 2:
                time.sleep(2 ** attempt)
    print(f"FAILED {filename}: {record['error']}", flush=True)
    return record


def main():
    (ROOT / "sources").mkdir(parents=True, exist_ok=True)
    records = [download(filename, url) for filename, url in SOURCES.items()]
    (ROOT / "sources_manifest.json").write_text(
        json.dumps(records, indent=2) + "\n", encoding="utf-8")
    return 1 if any(record["error"] for record in records) else 0


if __name__ == "__main__":
    raise SystemExit(main())
