"""Live Source Spike tool for inspecting hoe.com.ua and capturing raw fixtures.

Polite diagnostic script for Stage 0 (does not bypass any CAPTCHA/WAF).
"""

from __future__ import annotations

import hashlib
import json
import random
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import requests
from lxml import html as lxml_html

BASE_URL = "https://hoe.com.ua"
KYIV_TZ = ZoneInfo("Europe/Kyiv")
ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "tests" / "fixtures" / "raw"

USER_AGENT = (
    "Parser-SvitloSk2-Spike/0.1 (+https://github.com/starokostiantyniv-open-data; "
    "researching public outage schedules)"
)


def polite_delay() -> None:
    """Sleep 350-750 ms between HTTP requests."""
    time.sleep(random.uniform(0.35, 0.75))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def save_fixture(
    name: str,
    *,
    url: str,
    method: str,
    payload: bytes,
    ext: str,
    detected_state: str,
    http_status: int | None,
    params: dict[str, Any] | None = None,
    headers_sent: dict[str, str] | None = None,
    notes: str = "",
) -> Path:
    target_dir = RAW_DIR / name
    target_dir.mkdir(parents=True, exist_ok=True)
    payload_path = target_dir / f"response.{ext}"
    payload_path.write_bytes(payload)

    meta = {
        "url": url,
        "method": method,
        "params": params or {},
        "headers_sent": headers_sent or {},
        "http_status": http_status,
        "fetched_at": datetime.now(KYIV_TZ).isoformat(timespec="seconds"),
        "sha256": sha256_bytes(payload),
        "byte_length": len(payload),
        "detected_state": detected_state,
        "notes": notes,
    }
    meta_path = target_dir / "meta.json"
    meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return payload_path


def classify_eventlist_response(status_code: int, text: str) -> str:
    lower = text.lower()
    if status_code in (403, 429):
        return "blocked"
    if status_code >= 400:
        return "http_error"
    if "cf-turnstile" in lower or "attention required" in lower or "verify you are human" in lower:
        return "blocked"
    if "виберіть потрібний рем" in lower:
        return "not_selected"
    if "відключень не знайдено" in lower:
        return "no_events"
    if "table-shutdowns" in lower or "table-post-list" in lower:
        return "table"
    if "g-recaptcha" in lower and "event-list" not in lower:
        return "blocked"
    return "layout_changed"


def classify_page_response(status_code: int, text: str, expected_marker: str) -> str:
    lower = text.lower()
    if status_code in (403, 429):
        return "blocked"
    if status_code >= 400:
        return "http_error"
    if "cf-turnstile" in lower or "attention required" in lower or "verify you are human" in lower:
        return "blocked"
    if expected_marker.lower() in lower:
        return "ok"
    return "layout_changed"


def inspect_shutdown_page(html_bytes: bytes) -> dict[str, Any]:
    doc = lxml_html.fromstring(html_bytes.decode("utf-8", errors="replace"))
    forms: list[dict[str, Any]] = []
    for form in doc.xpath("//form"):
        inputs = []
        for inp in form.xpath(".//input"):
            inputs.append(
                {
                    "name": inp.get("name"),
                    "id": inp.get("id"),
                    "type": inp.get("type"),
                    "value": inp.get("value"),
                }
            )
        selects = []
        for sel in form.xpath(".//select"):
            opts = [
                {"value": opt.get("value"), "text": "".join(opt.itertext()).strip()}
                for opt in sel.xpath(".//option")
            ]
            selects.append({"name": sel.get("name"), "id": sel.get("id"), "options": opts})
        forms.append(
            {
                "id": form.get("id"),
                "action": form.get("action"),
                "method": form.get("method"),
                "data_ajax": form.get("data-ajax"),
                "data_ajax_update": form.get("data-ajax-update"),
                "inputs": inputs,
                "selects": selects,
            }
        )

    scripts = [
        {
            "src": s.get("src"),
            "inline_snippet": (s.text or "").strip()[:400] if not s.get("src") else None,
        }
        for s in doc.xpath("//script")
    ]
    recaptcha_hits = [s for s in scripts if s.get("src") and "recaptcha" in s["src"].lower()]
    recaptcha_elems = [
        {"tag": el.tag, "class": el.get("class"), "attrs": dict(el.attrib)}
        for el in doc.xpath("//*[contains(@class, 'recaptcha') or @data-sitekey]")
    ]
    return {
        "title": "".join(doc.xpath("//title/text()")).strip(),
        "forms": forms,
        "script_srcs": [s["src"] for s in scripts if s.get("src")],
        "inline_scripts": [s["inline_snippet"] for s in scripts if s.get("inline_snippet")],
        "recaptcha_scripts": recaptcha_hits,
        "recaptcha_elements": recaptcha_elems,
    }


def inspect_eventlist_table(html_bytes: bytes) -> dict[str, Any]:
    doc = lxml_html.fromstring(html_bytes.decode("utf-8", errors="replace"))
    tables = doc.xpath("//table")
    rows_info: list[dict[str, Any]] = []
    for table in tables:
        for idx, tr in enumerate(table.xpath(".//tr")):
            cls = tr.get("class") or ""
            cities = [
                "".join(p.itertext()).strip() for p in tr.xpath(".//p[contains(@class,'city')]")
            ]
            stimes = [
                "".join(s.itertext()).strip() for s in tr.xpath(".//*[contains(@class,'stime')]")
            ]
            strongs = ["".join(s.itertext()).strip() for s in tr.xpath(".//strong")]
            houses = [
                "".join(h.itertext()).strip() for h in tr.xpath(".//*[contains(@class,'house')]")
            ]
            tds = ["".join(td.itertext()).strip() for td in tr.xpath("./td|./th")]
            rows_info.append(
                {
                    "row_index": idx,
                    "tag": tr.tag,
                    "class": cls,
                    "td_count": len(tds),
                    "cities": cities,
                    "stimes": stimes,
                    "strongs_count": len(strongs),
                    "strongs_sample": strongs[:3],
                    "houses_sample": houses[:3],
                    "tds_preview": [t[:100] for t in tds],
                }
            )
    pager_links = [
        {"text": "".join(a.itertext()).strip(), "href": a.get("href"), "attrs": dict(a.attrib)}
        for a in doc.xpath(
            "//*[contains(@class,'pagination') or contains(@class,'pager')]//a | "
            "//*[contains(@class,'pagination') or contains(@class,'pager')]//span"
        )
    ]
    return {
        "table_count": len(tables),
        "table_classes": [t.get("class") for t in tables],
        "row_count": len(rows_info),
        "rows_sample": rows_info[:14],
        "pager_links": pager_links[:20],
    }


def inspect_gpv_page(html_bytes: bytes) -> dict[str, Any]:
    doc = lxml_html.fromstring(html_bytes.decode("utf-8", errors="replace"))
    posts = doc.xpath("//*[contains(@class,'post')]")
    if not posts:
        return {"post_count": 0}
    post = posts[0]
    raw_post_html = lxml_html.tostring(post, encoding="unicode")
    hr_count = len(post.xpath(".//hr"))
    child_tags = [c.tag for c in post if isinstance(c.tag, str)]
    text_sample = "".join(post.itertext())[:2000]
    return {
        "post_count": len(posts),
        "post_class": post.get("class"),
        "hr_count": hr_count,
        "direct_child_tags": child_tags[:40],
        "has_nbsp": "\xa0" in raw_post_html or "&nbsp;" in raw_post_html,
        "has_en_dash": "–" in text_sample,
        "has_hyphen": "-" in text_sample,
        "text_preview": text_sample,
    }


def inspect_news_list(html_bytes: bytes) -> dict[str, Any]:
    doc = lxml_html.fromstring(html_bytes.decode("utf-8", errors="replace"))
    posts = doc.xpath("//*[contains(@class,'post') or contains(@class,'news') or self::article]")
    links = []
    for a in doc.xpath("//a[@href]"):
        href = a.get("href") or ""
        txt = " ".join("".join(a.itertext()).split())
        if "/post/" in href and txt and href != "/post/novini-kompaniji":
            links.append({"text": txt, "href": urljoin(BASE_URL, href)})
    gpv_links = [
        item
        for item in links
        if any(k in item["text"].lower() for k in ("гпв", "погодинн", "графік"))
    ]
    return {
        "candidate_containers": len(posts),
        "post_links_count": len(links),
        "post_links_top10": links[:10],
        "gpv_news_top5": gpv_links[:5],
        "pager_links": [
            {"text": "".join(a.itertext()).strip(), "href": a.get("href")}
            for a in doc.xpath("//*[contains(@class,'pagination') or contains(@class,'pager')]//a")
        ][:15],
    }


def run_spike() -> dict[str, Any]:
    report: dict[str, Any] = {
        "ran_at": datetime.now(KYIV_TZ).isoformat(timespec="seconds"),
        "probes": {},
    }
    base_headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "uk-UA,uk;q=0.9,en;q=0.8",
    }
    session = requests.Session()
    session.headers.update(base_headers)

    # 1. robots.txt
    url = f"{BASE_URL}/robots.txt"
    resp = session.get(url, timeout=15)
    save_fixture(
        "robots_txt",
        url=url,
        method="GET",
        payload=resp.content,
        ext="txt",
        detected_state="ok" if resp.status_code == 200 else f"http_{resp.status_code}",
        http_status=resp.status_code,
        headers_sent=dict(base_headers),
    )
    report["probes"]["robots_txt"] = {
        "status": resp.status_code,
        "body": resp.text[:2000],
    }
    polite_delay()

    # 2. GET /shutdown/all
    shutdown_url = f"{BASE_URL}/shutdown/all"
    resp = session.get(shutdown_url, timeout=20)
    shutdown_state = classify_page_response(resp.status_code, resp.text, "eventlist")
    save_fixture(
        "shutdown_page",
        url=shutdown_url,
        method="GET",
        payload=resp.content,
        ext="html",
        detected_state=shutdown_state,
        http_status=resp.status_code,
        headers_sent=dict(base_headers),
    )
    shutdown_info = inspect_shutdown_page(resp.content) if resp.status_code == 200 else {}
    report["probes"]["shutdown_page"] = {
        "status": resp.status_code,
        "state": shutdown_state,
        "cookies_received": session.cookies.get_dict(),
        "info": shutdown_info,
    }
    if shutdown_state == "blocked":
        return report
    polite_delay()

    # Check if there is any custom local script referenced on /shutdown/all
    eventlist_url = f"{BASE_URL}/shutdown/eventlist"
    ajax_headers = {
        "X-Requested-With": "XMLHttpRequest",
        "Referer": shutdown_url,
        "Origin": BASE_URL,
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    }

    # 3. Stateless POST without session cookies and without X-Requested-With
    stateless_params = {
        "TypeId": "1",
        "RemId": "12",
        "DateRange": "29.11.2026 - 30.11.2026",
        "PageNumber": "1",
    }
    stateless_headers = {**base_headers, "Referer": shutdown_url}
    r_stateless = requests.post(
        eventlist_url, data=stateless_params, headers=stateless_headers, timeout=20
    )
    st_stateless = classify_eventlist_response(r_stateless.status_code, r_stateless.text)
    save_fixture(
        "eventlist_stateless_no_xhr",
        url=eventlist_url,
        method="POST",
        payload=r_stateless.content,
        ext="html",
        detected_state=st_stateless,
        http_status=r_stateless.status_code,
        params=stateless_params,
        headers_sent=stateless_headers,
        notes="Fresh requests.post without cookies and without X-Requested-With",
    )
    report["probes"]["eventlist_stateless_no_xhr"] = {
        "status": r_stateless.status_code,
        "state": st_stateless,
        "bytes": len(r_stateless.content),
        "has_html_shell": "<html" in r_stateless.text.lower(),
    }
    if st_stateless == "blocked":
        return report
    polite_delay()

    # 4. not_selected state
    ns_params = {"TypeId": "1", "RemId": "", "PageNumber": "1"}
    r_ns = session.post(eventlist_url, data=ns_params, headers=ajax_headers, timeout=20)
    st_ns = classify_eventlist_response(r_ns.status_code, r_ns.text)
    save_fixture(
        "eventlist_not_selected",
        url=eventlist_url,
        method="POST",
        payload=r_ns.content,
        ext="html",
        detected_state=st_ns,
        http_status=r_ns.status_code,
        params=ns_params,
        headers_sent=ajax_headers,
    )
    report["probes"]["eventlist_not_selected"] = {
        "status": r_ns.status_code,
        "state": st_ns,
        "preview": r_ns.text.strip()[:300],
    }
    if st_ns == "blocked":
        return report
    polite_delay()

    # 5. Emergency TypeId=1, RemId=12 (no DateRange vs default DateRange vs current DateRange)
    em_no_dr_params = {"TypeId": "1", "RemId": "12", "PageNumber": "1"}
    r_em_no_dr = session.post(eventlist_url, data=em_no_dr_params, headers=ajax_headers, timeout=20)
    st_em_no_dr = classify_eventlist_response(r_em_no_dr.status_code, r_em_no_dr.text)
    save_fixture(
        "eventlist_emergency_rem12_no_daterange",
        url=eventlist_url,
        method="POST",
        payload=r_em_no_dr.content,
        ext="html",
        detected_state=st_em_no_dr,
        http_status=r_em_no_dr.status_code,
        params=em_no_dr_params,
        headers_sent=ajax_headers,
    )
    report["probes"]["eventlist_emergency_rem12_no_daterange"] = {
        "status": r_em_no_dr.status_code,
        "state": st_em_no_dr,
        "table_info": inspect_eventlist_table(r_em_no_dr.content)
        if st_em_no_dr == "table"
        else None,
    }
    if st_em_no_dr == "blocked":
        return report
    polite_delay()

    em_cur_params = {
        "TypeId": "1",
        "RemId": "12",
        "DateRange": "29.11.2026 - 30.11.2026",
        "PageNumber": "1",
    }
    r_em_cur = session.post(eventlist_url, data=em_cur_params, headers=ajax_headers, timeout=20)
    st_em_cur = classify_eventlist_response(r_em_cur.status_code, r_em_cur.text)
    save_fixture(
        "eventlist_emergency_rem12_current",
        url=eventlist_url,
        method="POST",
        payload=r_em_cur.content,
        ext="html",
        detected_state=st_em_cur,
        http_status=r_em_cur.status_code,
        params=em_cur_params,
        headers_sent=ajax_headers,
    )
    report["probes"]["eventlist_emergency_rem12_current"] = {
        "status": r_em_cur.status_code,
        "state": st_em_cur,
        "table_info": inspect_eventlist_table(r_em_cur.content) if st_em_cur == "table" else None,
    }
    if st_em_cur == "blocked":
        return report
    polite_delay()

    # If RemId=12 had no emergency table, check up to 4 other REMs for a TypeId=1 sample
    if st_em_no_dr != "table" and st_em_cur != "table":
        rem_options: list[str] = []
        for form in shutdown_info.get("forms", []):
            for sel in form.get("selects", []):
                if sel.get("name") == "RemId":
                    for opt in sel.get("options", []):
                        val = (opt.get("value") or "").strip()
                        if val and val != "12" and val not in rem_options:
                            rem_options.append(val)
        for rem_val in rem_options[:4]:
            p = {
                "TypeId": "1",
                "RemId": rem_val,
                "DateRange": "29.11.2026 - 30.11.2026",
                "PageNumber": "1",
            }
            r_other = session.post(eventlist_url, data=p, headers=ajax_headers, timeout=20)
            st_other = classify_eventlist_response(r_other.status_code, r_other.text)
            if st_other == "blocked":
                save_fixture(
                    f"eventlist_emergency_rem{rem_val}_blocked",
                    url=eventlist_url,
                    method="POST",
                    payload=r_other.content,
                    ext="html",
                    detected_state="blocked",
                    http_status=r_other.status_code,
                    params=p,
                    headers_sent=ajax_headers,
                )
                return report
            if st_other == "table":
                save_fixture(
                    "eventlist_emergency_sample_table",
                    url=eventlist_url,
                    method="POST",
                    payload=r_other.content,
                    ext="html",
                    detected_state="table",
                    http_status=r_other.status_code,
                    params=p,
                    headers_sent=ajax_headers,
                    notes=f"Sample TypeId=1 table captured from RemId={rem_val}",
                )
                report["probes"]["eventlist_emergency_sample_table"] = {
                    "rem_id": rem_val,
                    "status": r_other.status_code,
                    "state": st_other,
                    "table_info": inspect_eventlist_table(r_other.content),
                }
                break
            polite_delay()

    # 6. Planned TypeId=2, RemId=12 (current D..D+7 and wider window for multi-page table)
    pl_cur_params = {
        "TypeId": "2",
        "RemId": "12",
        "DateRange": "29.11.2026 - 06.12.2026",
        "PageNumber": "1",
    }
    r_pl_cur = session.post(eventlist_url, data=pl_cur_params, headers=ajax_headers, timeout=20)
    st_pl_cur = classify_eventlist_response(r_pl_cur.status_code, r_pl_cur.text)
    save_fixture(
        "eventlist_planned_rem12_current",
        url=eventlist_url,
        method="POST",
        payload=r_pl_cur.content,
        ext="html",
        detected_state=st_pl_cur,
        http_status=r_pl_cur.status_code,
        params=pl_cur_params,
        headers_sent=ajax_headers,
    )
    pl_cur_info = inspect_eventlist_table(r_pl_cur.content) if st_pl_cur == "table" else None
    report["probes"]["eventlist_planned_rem12_current"] = {
        "status": r_pl_cur.status_code,
        "state": st_pl_cur,
        "table_info": pl_cur_info,
    }
    if st_pl_cur == "blocked":
        return report
    polite_delay()

    pl_wide_params = {
        "TypeId": "2",
        "RemId": "12",
        "DateRange": "20.11.2026 - 06.12.2026",
        "PageNumber": "1",
    }
    r_pl_wide = session.post(eventlist_url, data=pl_wide_params, headers=ajax_headers, timeout=20)
    st_pl_wide = classify_eventlist_response(r_pl_wide.status_code, r_pl_wide.text)
    save_fixture(
        "eventlist_planned_rem12_wide",
        url=eventlist_url,
        method="POST",
        payload=r_pl_wide.content,
        ext="html",
        detected_state=st_pl_wide,
        http_status=r_pl_wide.status_code,
        params=pl_wide_params,
        headers_sent=ajax_headers,
    )
    pl_wide_info = inspect_eventlist_table(r_pl_wide.content) if st_pl_wide == "table" else None
    report["probes"]["eventlist_planned_rem12_wide"] = {
        "status": r_pl_wide.status_code,
        "state": st_pl_wide,
        "table_info": pl_wide_info,
    }
    if st_pl_wide == "blocked":
        return report
    polite_delay()

    # Check page 2 and out-of-range page 99 on wide planned query if it returned a table
    if st_pl_wide == "table":
        for page_num in ("2", "99"):
            p_pg = {**pl_wide_params, "PageNumber": page_num}
            r_pg = session.post(eventlist_url, data=p_pg, headers=ajax_headers, timeout=20)
            st_pg = classify_eventlist_response(r_pg.status_code, r_pg.text)
            save_fixture(
                f"eventlist_planned_rem12_page{page_num}",
                url=eventlist_url,
                method="POST",
                payload=r_pg.content,
                ext="html",
                detected_state=st_pg,
                http_status=r_pg.status_code,
                params=p_pg,
                headers_sent=ajax_headers,
            )
            report["probes"][f"eventlist_planned_rem12_page{page_num}"] = {
                "status": r_pg.status_code,
                "state": st_pg,
                "table_info": inspect_eventlist_table(r_pg.content) if st_pg == "table" else None,
            }
            polite_delay()

    # 7. GET /page/pogodinni-vidkljuchennja
    gpv_url = f"{BASE_URL}/page/pogodinni-vidkljuchennja"
    r_gpv = session.get(gpv_url, timeout=20)
    st_gpv = classify_page_response(r_gpv.status_code, r_gpv.text, "Підчерга")
    save_fixture(
        "gpv_page",
        url=gpv_url,
        method="GET",
        payload=r_gpv.content,
        ext="html",
        detected_state=st_gpv,
        http_status=r_gpv.status_code,
        headers_sent=dict(base_headers),
    )
    report["probes"]["gpv_page"] = {
        "status": r_gpv.status_code,
        "state": st_gpv,
        "info": inspect_gpv_page(r_gpv.content) if r_gpv.status_code == 200 else None,
    }
    polite_delay()

    # 8. GET /post/novini-kompaniji + latest GPV news detail
    news_url = f"{BASE_URL}/post/novini-kompaniji"
    r_news = session.get(news_url, timeout=20)
    st_news = classify_page_response(r_news.status_code, r_news.text, "новини")
    save_fixture(
        "news_list",
        url=news_url,
        method="GET",
        payload=r_news.content,
        ext="html",
        detected_state=st_news,
        http_status=r_news.status_code,
        headers_sent=dict(base_headers),
    )
    news_info = inspect_news_list(r_news.content) if r_news.status_code == 200 else {}
    report["probes"]["news_list"] = {
        "status": r_news.status_code,
        "state": st_news,
        "info": news_info,
    }
    gpv_news = news_info.get("gpv_news_top5") or []
    if gpv_news:
        polite_delay()
        item_url = gpv_news[0]["href"]
        r_item = session.get(item_url, timeout=20)
        st_item = classify_page_response(r_item.status_code, r_item.text, "Підчерга")
        save_fixture(
            "news_gpv_item",
            url=item_url,
            method="GET",
            payload=r_item.content,
            ext="html",
            detected_state=st_item,
            http_status=r_item.status_code,
            headers_sent=dict(base_headers),
            notes=gpv_news[0]["text"],
        )
        report["probes"]["news_gpv_item"] = {
            "url": item_url,
            "title": gpv_news[0]["text"],
            "status": r_item.status_code,
            "state": st_item,
            "info": inspect_gpv_page(r_item.content) if r_item.status_code == 200 else None,
        }

    return report


def main() -> None:
    report = run_spike()
    report_path = (
        Path(
            r"C:\Users\ATom\.gemini\antigravity\brain\05d315b8-5c8a-41bb-b779-434dfc2f2e95\scratch"
        )
        / "spike_report.json"
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"Spike finished. Report saved to {report_path}")


if __name__ == "__main__":
    main()
