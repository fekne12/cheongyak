#!/usr/bin/env python3
"""청약 한눈에 공고 자동 수집.

공공데이터포털 인증키는 환경변수 DATA_GO_KR_KEY로만 받는다.
- 청약홈: 한국부동산원_청약홈 분양정보 조회 서비스 (APT)
- LH: 한국토지주택공사_분양임대공고문 조회 서비스
  (분양임대공고별 공급정보 조회만 신청한 상태면 LH 호출은 실패할 수 있고,
   그 경우 기존 LH 데이터를 그대로 둔다)
SH·GH는 API가 없어 사이트의 기존 수동 데이터를 유지한다.
수집 결과가 비정상적으로 적으면 기존 데이터를 덮지 않는다.
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "data" / "notices.json"
KST = timezone(timedelta(hours=9))
KEY = urllib.parse.unquote(os.environ.get("DATA_GO_KR_KEY", "").strip())


def describe_error(e):
    """URLError 등의 상세 이유. 인증키가 든 URL은 절대 찍지 않는다."""
    import urllib.error
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTPError {e.code} {e.reason}"
    if isinstance(e, urllib.error.URLError):
        r = e.reason
        return f"URLError reason={r!r} errno={getattr(r, 'errno', None)}"
    return f"{type(e).__name__}: {e}"


def get_json(url, params, timeout=10, attempts=3):
    # apis.data.go.kr는 간헐적으로 연결을 끊거나(해외 IP 차단 시) 응답이 없다.
    # 오래 매달리지 않게 타임아웃·재시도를 짧게 잡는다.
    # 최악: attempts x timeout = 30초/호출.
    qs = urllib.parse.urlencode(params, safe="[]:")
    urls = [url]
    if url.startswith("https://apis.data.go.kr"):
        urls.append("http://" + url[len("https://"):])
    last = None
    for attempt in range(attempts):
        u = urls[attempt % len(urls)]
        try:
            req = urllib.request.Request(
                u + "?" + qs,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
                    "Accept": "application/json, text/plain, */*",
                    "Connection": "close",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            last = e
            print(f"  호출 실패 {attempt + 1}/{attempts} {u.split('?')[0]}: {describe_error(e)}", file=sys.stderr)
            if attempt + 1 < attempts:
                time.sleep(1)
    raise last


def dot(v):
    s = re.sub(r"\D", "", str(v or ""))
    if len(s) >= 8:
        return f"{s[:4]}.{s[4:6]}.{s[6:8]}"
    return str(v or "").strip()


def parse_dot(s):
    try:
        return datetime.strptime(s, "%Y.%m.%d").date()
    except Exception:
        return None


def target_for(title, typ):
    if "신혼희망" in title:
        return "happyHope"
    if "신혼" in title or "신생아" in title:
        return "newlywed"
    if "청년" in title:
        return "youth"
    if typ == "행복주택":
        return "happy"
    return "general"


def fetch_bunyang(today):
    """청약홈 APT 분양: 접수 종료가 최근 3개월 이후인 공고."""
    rows, page = [], 1
    start = (today - timedelta(days=120)).isoformat()
    while page <= 20:
        data = get_json(
            "https://api.odcloud.kr/api/ApplyhomeInfoDetailSvc/v1/getAPTLttotPblancDetail",
            {
                "page": page,
                "perPage": 100,
                "returnType": "JSON",
                "cond[RCRIT_PBLANC_DE::GTE]": start,
                "serviceKey": KEY,
            },
        )
        batch = data.get("data") or []
        rows.extend(batch)
        total = int(data.get("totalCount") or len(rows))
        if not batch or len(rows) >= total:
            break
        page += 1

    open_rows, closed_rows = [], []
    cutoff = today - timedelta(days=92)
    for r in rows:
        title = str(r.get("HOUSE_NM") or "").strip()
        if not title:
            continue
        if "입주자모집공고" not in title:
            title += " 입주자모집공고"
        posted = dot(r.get("RCRIT_PBLANC_DE"))
        apply_start = dot(r.get("RCEPT_BGNDE"))
        deadline = dot(r.get("RCEPT_ENDDE"))
        end = parse_dot(deadline)
        if not end or end < cutoff:
            continue
        house_no = str(r.get("HOUSE_MANAGE_NO") or r.get("PBLANC_NO") or "")
        url = str(r.get("PBLANC_URL") or "").strip()
        if not url and house_no:
            url = (
                "https://www.applyhome.co.kr/ai/aia/selectAPTLttotPblancDetail.do"
                f"?houseManageNo={house_no}&pblancNo={house_no}"
            )
        house_type = str(r.get("HOUSE_SECD_NM") or "")
        typ = "공공분양" if "국민" in house_type or "공공" in title else "분양"
        region = str(r.get("SUBSCRPT_AREA_CODE_NM") or "").strip()
        address = str(r.get("HSSPLY_ADRES") or "").strip()
        if address:
            region = address.split()[0] + (" " + address.split()[1] if len(address.split()) > 1 else "")
        households = r.get("TOT_SUPLY_HSHLDCO")
        meta_bits = []
        if households:
            meta_bits.append(f"{households}세대")
        if posted:
            meta_bits.append(f"공고 {posted}")
        if apply_start and deadline:
            meta_bits.append(f"접수 {apply_start}~{deadline[5:]}")
        item = {
            "agency": "청약홈",
            "type": typ,
            "target": "bunyang",
            "title": title,
            "region": region or "전국",
            "meta": " · ".join(meta_bits),
            "closed": end < today,
            "applyStart": apply_start or None,
            "deadline": deadline,
            "posted": posted or None,
            "url": url,
        }
        (closed_rows if item["closed"] else open_rows).append(item)
    open_rows.sort(key=lambda x: x["deadline"])
    closed_rows.sort(key=lambda x: x["deadline"], reverse=True)
    return open_rows, closed_rows


def lh_items_from_payload(payload):
    """LH 응답 구조가 배열/객체로 달라질 수 있어 방어적으로 꺼낸다."""
    found = []

    def walk(v):
        if isinstance(v, dict):
            if v.get("PAN_NM") and (v.get("PAN_ID") or v.get("DTL_URL")):
                found.append(v)
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(payload)
    return found


def fetch_lh(today):
    """LH 공고문 목록: 임대·주거복지·신혼희망타운 위주.

    필요한 서비스는 '분양임대공고별 공급정보'가 아니라
    '분양임대공고문 조회 서비스'다.
    """
    rows = []
    # 06 임대주택, 13 주거복지, 39 신혼희망타운
    # PAN_SS(상태) 필터 없이 유형당 1번만 호출한다(12조합 -> 3호출).
    # 상태는 응답의 PAN_SS로 판정한다. 호출이 적어야 해외 IP 차단/지연에도
    # 전체 실행이 5분을 넘지 않는다.
    failures = 0
    for upp in ("06", "13", "39"):
        if failures >= 2:
            print("LH 연속 실패로 나머지 유형 호출을 중단합니다(서버 차단 가능성).", file=sys.stderr)
            break
        page = 1
        while page <= 10:
            try:
                data = get_json(
                    "https://apis.data.go.kr/B552555/lhLeaseNoticeInfo1/lhLeaseNoticeInfo1",
                    {
                        "ServiceKey": KEY,
                        "PG_SZ": 100,
                        "PAGE": page,
                        "UPP_AIS_TP_CD": upp,
                        "PAN_NT_ST_DT": (today - timedelta(days=120)).strftime("%Y.%m.%d"),
                        "CLSG_DT": (today + timedelta(days=120)).strftime("%Y.%m.%d"),
                    },
                )
                batch = lh_items_from_payload(data)
                rows.extend(batch)
                failures = 0
                if len(batch) < 100:
                    break
                page += 1
                time.sleep(0.3)
            except Exception as e:
                failures += 1
                print(f"LH {upp} 실패, 건너뜀: {describe_error(e)}", file=sys.stderr)
                break

    open_rows, closed_rows, seen = [], [], set()
    cutoff = today - timedelta(days=92)
    for r in rows:
        pan_id = str(r.get("PAN_ID") or "")
        title = str(r.get("PAN_NM") or "").strip()
        if not title or (pan_id and pan_id in seen):
            continue
        seen.add(pan_id)
        typ = str(r.get("AIS_TP_CD_NM") or r.get("UPP_AIS_TP_NM") or "임대주택").strip()
        # 사이트 범위를 벗어나는 토지·상가·가정어린이집 등은 제외
        if any(k in title + typ for k in ("가정어린이집", "상가", "토지")):
            continue
        posted = dot(r.get("PAN_NT_ST_DT") or r.get("PAN_DT"))
        deadline = dot(r.get("CLSG_DT"))
        end = parse_dot(deadline)
        if deadline and end and end < cutoff:
            continue
        status = str(r.get("PAN_SS") or "").strip()
        closed = status == "접수마감" or bool(end and end < today)
        url = str(r.get("DTL_URL") or "").strip()
        if not url and pan_id:
            url = (
                "https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do"
                f"?panId={pan_id}&ccrCnntSysDsCd=03"
                f"&uppAisTpCd={r.get('UPP_AIS_TP_CD','')}&aisTpCd={r.get('AIS_TP_CD','')}&mi=1026"
            )
        item = {
            "agency": "LH",
            "type": typ,
            "target": target_for(title, typ),
            "title": title,
            "region": str(r.get("CNP_CD_NM") or "전국").strip(),
            "status": "접수 마감" if closed else status.replace("공고중", "공고 중").replace("접수중", "접수 중"),
            "meta": " · ".join(x for x in [f"공고 {posted}" if posted else "", f"마감 {deadline}" if deadline else ""] if x),
            "closed": closed,
            "deadline": deadline or None,
            "posted": posted or None,
            "url": url,
        }
        (closed_rows if closed else open_rows).append(item)
    open_rows.sort(key=lambda x: (x["deadline"] or "9999", x["title"]))
    closed_rows.sort(key=lambda x: x["deadline"] or "", reverse=True)
    return open_rows, closed_rows[:400]


def preserve_money(new_rows, old_rows):
    old = {r.get("title"): r for r in old_rows}
    for r in new_rows:
        o = old.get(r.get("title")) or {}
        for k in ("price", "deposit", "monthlyRent", "contractAmount"):
            if not r.get(k) and o.get(k):
                r[k] = o[k]
    return new_rows


def main():
    if not KEY:
        print("DATA_GO_KR_KEY가 없어 기존 데이터를 유지합니다.", file=sys.stderr)
        return 0
    old = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:
            old = {}
    today = datetime.now(KST).date()
    result = {
        "version": 1,
        "updatedAt": datetime.now(KST).isoformat(timespec="seconds"),
        "sources": {},
        "lh": old.get("lh") or [],
        "bunyang": old.get("bunyang") or [],
        "closed": old.get("closed") or [],
    }
    closed_parts = {
        "LH": [r for r in result["closed"] if r.get("agency") == "LH"],
        "청약홈": [r for r in result["closed"] if r.get("agency") == "청약홈"],
    }

    try:
        bunyang, bunyang_closed = fetch_bunyang(today)
        if len(bunyang) >= 1:
            result["bunyang"] = preserve_money(bunyang, result["bunyang"])
            closed_parts["청약홈"] = bunyang_closed
            result["sources"]["bunyang"] = f"ok:{len(bunyang)}"
        else:
            result["sources"]["bunyang"] = "empty-kept-old"
    except Exception as e:
        result["sources"]["bunyang"] = f"error-kept-old:{type(e).__name__}"
        print(f"청약홈 수집 실패, 기존 유지: {e}", file=sys.stderr)

    try:
        lh, lh_closed = fetch_lh(today)
        # LH는 평소 수십 건이라 너무 적으면 부분 응답으로 보고 덮지 않는다.
        if len(lh) >= 10:
            result["lh"] = preserve_money(lh, result["lh"])
            closed_parts["LH"] = lh_closed
            result["sources"]["lh"] = f"ok:{len(lh)}"
        else:
            result["sources"]["lh"] = f"too-few-kept-old:{len(lh)}"
    except Exception as e:
        result["sources"]["lh"] = f"error-kept-old:{type(e).__name__}"
        print(f"LH 수집 실패, 기존 유지: {e}", file=sys.stderr)

    result["closed"] = closed_parts["LH"] + closed_parts["청약홈"]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["sources"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
