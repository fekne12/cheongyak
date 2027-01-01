#!/usr/bin/env python3
"""청약 한눈에 SEO 정적 페이지 생성기.

index.html 안의 기존 데이터(현재 공고·전국 정책·서울/경기/수원 지역 정책)만
읽어 notice/, policy/, region-policy/ 아래 정적 페이지를 만들고
sitemap.xml을 갱신한다. 금액·자격은 데이터에 있는 값만 쓴다.
daily update에서 index.html 데이터를 바꾼 뒤 이 스크립트를 다시 실행하면 된다.
"""
import html
import json
import re
import shutil
from pathlib import Path
from urllib.parse import quote

BASE = Path(__file__).resolve().parent
SITE = "https://cheongyakhannune.kr"
SRC = (BASE / "index.html").read_text(encoding="utf-8")
BASIS_DATE = "2026.12.26"
try:
    _auto = json.loads((BASE / "data" / "notices.json").read_text(encoding="utf-8"))
    if _auto.get("updatedAt"):
        BASIS_DATE = str(_auto["updatedAt"])[:10].replace("-", ".")
except Exception:
    _auto = {}


def field(block, name):
    m = re.search(r'(?:^|[{,\s])' + name + r':\s*"((?:[^"\\]|\\.)*)"', block)
    return json.loads('"' + m.group(1) + '"') if m else ""


def slugify(text, fallback):
    s = re.sub(r"[^0-9A-Za-z가-힣]+", "-", text).strip("-")
    s = re.sub(r"-+", "-", s)[:70].strip("-")
    return s or fallback


# ---------- 데이터 추출 (index.html 기존 값만) ----------
def parse_programs():
    seg = SRC.split("var programs = [", 1)[1].split("\n  ];", 1)[0]
    links_seg = SRC.split("var officialLinks = {", 1)[1].split("\n  };", 1)[0]
    links = {}
    for m in re.finditer(r'(\w+):\s*\{ href: "([^"]+)", text: "([^"]+)", where: "([^"]+)" \}', links_seg):
        links[m.group(1)] = {"href": m.group(2), "text": m.group(3), "where": m.group(4)}
    out = []
    for m in re.finditer(r'\{ id: "(\w+)", category: "([^"]+)", name: "([^"]+)", benefit: "([^"]+)"(.*?)(?=\n    \{ id: |\Z)', seg, re.S):
        pid, cat, name, benefit, rest = m.groups()
        out.append({
            "id": pid, "category": cat, "name": name, "benefit": benefit,
            "nowLabel": field(rest, "nowLabel"), "nowText": field(rest, "nowText"),
            "applyPeriod": field(rest, "applyPeriod"), "keywords": field(rest, "keywords"),
            "link": links.get(pid, {}),
        })
    return out


def lh_url(pan, upp, ais):
    return ("https://apply.lh.or.kr/lhapply/apply/wt/wrtanc/selectWrtancInfo.do?panId=" + pan +
            "&ccrCnntSysDsCd=03&uppAisTpCd=" + upp + "&aisTpCd=" + ais + "&mi=1026")


def parse_notices():
    notices = []
    seg = SRC.split("var lhRows = [", 1)[1].split("\n  ];", 1)[0]
    for line in seg.splitlines():
        line = line.strip().rstrip(",")
        if not line.startswith("["):
            continue
        r = json.loads(line)
        notices.append({
            "agency": "LH", "type": r[0], "title": r[2], "region": r[3],
            "status": r[6].replace("공고중", "공고 중").replace("접수중", "접수 중"),
            "meta": "공고 " + r[4] + " · 마감 " + r[5] + (" · " + r[10] if r[10] else ""),
            "url": lh_url(r[7], r[8], r[9]), "deadline": r[5], "posted": r[4],
        })
    # SH·GH 객체 공고 + 분양 공고
    for start, end in [("}).concat([", "\n  ]);"), ("var bunyangNotices = [", "\n  ];")]:
        seg = SRC.split(start, 1)[1].split(end, 1)[0]
        for m in re.finditer(r'\{ agency: "([^"]+)", type: "([^"]+)", target: "[^"]+", title: "([^"]+)", region: "([^"]+)"(.*?)(?=\n    \{ agency: |\Z)', seg, re.S):
            agency, typ, title, region, rest = m.groups()
            if '"closed: true"' in rest or "closed: true" in rest:
                continue
            notices.append({
                "agency": agency, "type": typ, "title": title, "region": region,
                "meta": field(rest, "meta"), "url": field(rest, "url"),
                "deadline": field(rest, "deadline"), "applyStart": field(rest, "applyStart"),
                "price": field(rest, "price"), "deposit": field(rest, "deposit"),
                "monthlyRent": field(rest, "monthlyRent"),
                "contractAmount": field(rest, "contractAmount"),
            })
    money_seg = SRC.split("var noticeMoneyByTitle = {", 1)[1].split("\n  };", 1)[0]
    for m in re.finditer(r'"([^"]+)":\s*\{([^}]+)\}', money_seg):
        for n in notices:
            if n["title"] == m.group(1):
                for k in ("deposit", "monthlyRent", "contractAmount"):
                    v = field(m.group(2), k)
                    if v:
                        n[k] = v
    # 자동 수집 JSON이 있으면 LH·청약홈만 교체하고 SH·GH 수동 데이터는 유지
    try:
        auto = json.loads((BASE / "data" / "notices.json").read_text(encoding="utf-8"))
    except Exception:
        auto = {}
    manual = [n for n in notices if n["agency"] in ("SH", "GH")]
    replaced = manual[:]
    if isinstance(auto.get("lh"), list) and auto["lh"]:
        replaced = auto["lh"] + replaced
    else:
        replaced = [n for n in notices if n["agency"] == "LH"] + replaced
    if isinstance(auto.get("bunyang"), list) and auto["bunyang"]:
        replaced = replaced + auto["bunyang"]
    else:
        replaced = replaced + [n for n in notices if n["agency"] == "청약홈"]
    for n in replaced:
        n.setdefault("status", "")
        n.setdefault("meta", "")
        n.setdefault("deadline", "")
        n.setdefault("applyStart", "")
        for k in ("price", "deposit", "monthlyRent", "contractAmount"):
            n.setdefault(k, "")
    return replaced


def parse_region_policies():
    seg = SRC.split("var DATA = {", 1)[1].split('"인천":', 1)[0]
    labels = {"seoul": "서울", "gyeonggi": "경기", "suwon": "수원"}
    out = []
    for key, label in labels.items():
        part = seg.split(key + ": [", 1)[1]
        part = part.split("\n    ]", 1)[0]
        for m in re.finditer(r'\{ name: "([^"]+)", benefit: "([^"]+)", who: "([^"]+)", when: "([^"]+)", url: "([^"]+)"', part):
            out.append({"region": label, "name": m.group(1), "benefit": m.group(2),
                        "who": m.group(3), "when": m.group(4), "url": m.group(5)})
    return out


# ---------- 페이지 템플릿 ----------
CSS = """
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;font-family:"Pretendard Variable",Pretendard,-apple-system,"Malgun Gothic",sans-serif;background:#f4f5f7;color:#1c1917;-webkit-font-smoothing:antialiased}
a{color:inherit}
.wrap{max-width:760px;margin:0 auto;padding:0 18px 56px}
header{display:flex;align-items:center;gap:8px;padding:18px 0 6px}
header img{width:28px;height:28px}
header a{font-weight:800;font-size:18px;text-decoration:none;letter-spacing:-.02em}
.crumb{font-size:13px;color:#6b7684;margin:10px 0 14px}
.crumb a{text-decoration:none}
.card{background:#fff;border:1px solid #e5e8ec;border-radius:20px;padding:24px 22px;box-shadow:0 8px 24px rgba(0,0,0,.05)}
.badge{display:inline-block;font-size:12.5px;font-weight:700;padding:5px 11px;border-radius:999px;margin:0 6px 12px 0}
.badge.blue{background:#e8eff8;color:#2f5ea8}.badge.coral{background:#fbeae5;color:#d95f43}
h1{font-size:clamp(23px,5.6vw,32px);line-height:1.32;margin:0 0 12px;letter-spacing:-.02em;word-break:keep-all}
.lead{font-size:16.5px;line-height:1.65;color:#333d4b;margin:0 0 6px;word-break:keep-all}
table{width:100%;border-collapse:collapse;margin:18px 0 4px;font-size:15px}
th,td{text-align:left;padding:11px 4px;border-top:1px solid #eef0f3;vertical-align:top;line-height:1.55;word-break:keep-all}
th{width:104px;color:#6b7684;font-weight:600;white-space:nowrap}
.btn{display:block;text-align:center;text-decoration:none;font-weight:700;font-size:16px;padding:15px;border-radius:14px;margin-top:14px}
.btn.blue{background:#2f5ea8;color:#fff}.btn.coral{background:#d95f43;color:#fff}
.btn.ghost{background:#fff;border:1px solid #d3d8e0;color:#1c1917}
.note{font-size:13px;color:#8a94a6;line-height:1.6;margin:16px 2px 0}
h2{font-size:18px;margin:30px 2px 12px;letter-spacing:-.01em}
.rel{display:block;background:#fff;border:1px solid #e5e8ec;border-radius:14px;padding:14px 16px;margin-bottom:9px;text-decoration:none;font-size:15px;line-height:1.5;word-break:keep-all}
.rel small{display:block;color:#6b7684;font-size:13px;margin-top:3px}
footer{font-size:12.5px;color:#8a94a6;text-align:center;margin-top:36px;line-height:1.7}
"""

HEAD_EXTRA = """<meta name="naver-site-verification" content="fb6b963daa794a69209557d0595ce85845e51743" />
<script async src="https://www.googletagmanager.com/gtag/js?id=GTM-KWDN64CF"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}gtag('js',new Date());gtag('config','GTM-KWDN64CF');</script>
<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-7540445827657249" crossorigin="anonymous"></script>
<link rel="preconnect" href="https://cdn.jsdelivr.net" crossorigin />
<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" />"""


def page(title, desc, canonical, body):
    t, d = html.escape(title), html.escape(desc)
    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<meta name="color-scheme" content="only light" />
<meta name="theme-color" content="#f4f5f7" />
<link rel="icon" type="image/svg+xml" href="/favicon.svg?v=20261226-black-coral" />
<title>{t}</title>
<meta name="description" content="{d}">
<meta name="robots" content="index, follow">
<link rel="canonical" href="{canonical}">
<meta property="og:title" content="{t}">
<meta property="og:description" content="{d}">
<meta property="og:type" content="website">
<meta property="og:url" content="{canonical}">
{HEAD_EXTRA}
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
<header><img src="/favicon.svg?v=20261226-black-coral" alt=""><a href="/">청약 한눈에</a></header>
{body}
<footer>공고·정책 기준일 {BASIS_DATE} · 참고용 정보예요. 신청 전 공식 공고문을 꼭 확인하세요.<br><a href="/">청년·신혼 청약 한눈에</a>에서 LH·SH·GH 공고와 지원 정책을 한눈에 볼 수 있어요.</footer>
</div>
</body>
</html>
"""


def rows_html(rows):
    trs = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(v)}</td></tr>" for k, v in rows if v)
    return f"<table>{trs}</table>" if trs else ""


def related_html(items):
    if not items:
        return ""
    links = "".join(
        f'<a class="rel" href="{u}">{html.escape(t)}<small>{html.escape(s)}</small></a>'
        for t, s, u in items)
    return f"<h2>함께 보면 좋아요</h2>{links}"


def main():
    programs = parse_programs()
    notices = parse_notices()
    regionals = parse_region_policies()
    urls = [(SITE + "/", "daily", "1.0")]

    for d in ("notice", "policy", "region-policy"):
        shutil.rmtree(BASE / d, ignore_errors=True)
        (BASE / d).mkdir()

    # 공고 페이지
    seen = {}
    notice_pages = []
    for i, n in enumerate(notices):
        slug = slugify(n["title"], f"notice-{i+1}")
        if slug in seen:
            slug = f"{slug}-{i+1}"
        seen[slug] = True
        n["path"] = f"/notice/{quote(slug)}/"
        notice_pages.append((n, slug))
    for n, slug in notice_pages:
        money = [("분양가", n.get("price", "")), ("보증금", n.get("deposit", "")),
                 ("월세", n.get("monthlyRent", "")), ("예상 계약금", n.get("contractAmount", ""))]
        rows = [("기관", n["agency"]), ("종류", n["type"]), ("지역", n["region"]),
                ("상태", n.get("status", "")), ("일정", n["meta"])] + money
        rel = [(o["title"], f'{o["agency"]} · {o["type"]} · {o["region"]}', o["path"])
               for o, _ in notice_pages if o is not n and o["type"] == n["type"]][:4]
        if len(rel) < 4:
            rel += [(o["title"], f'{o["agency"]} · {o["type"]} · {o["region"]}', o["path"])
                    for o, _ in notice_pages if o is not n and o["agency"] == n["agency"]
                    and all(o["path"] != r[2] for r in rel)][:4 - len(rel)]
        body = f"""<nav class="crumb"><a href="/">홈</a> › <a href="/#/cheongyak">청약 공고</a> › {html.escape(n['agency'])}</nav>
<article class="card">
<span class="badge blue">{html.escape(n['agency'])}</span><span class="badge blue">{html.escape(n['type'])}</span>
<h1>{html.escape(n['title'])}</h1>
<p class="lead">{html.escape(n['region'])} · {html.escape(n['meta'])}</p>
{rows_html(rows)}
<a class="btn blue" href="{html.escape(n['url'])}" target="_blank" rel="noopener">공식 공고문 보러 가기</a>
<a class="btn ghost" href="/#/notice/{quote(n['title'])}">내 조건으로 신청 가능성 확인하기</a>
<p class="note">자격·금액·일정은 공식 공고문이 기준이에요. 마감 전에 공고문에서 다시 확인하세요.</p>
</article>
{related_html(rel)}"""
        desc = f"{n['region']} {n['type']} 모집공고. {n['title']} — {n['agency']} 공고, {n['meta']}. 마감일과 내 조건 신청 가능성을 청약 한눈에에서 확인하세요."
        folder = BASE / "notice" / slug
        folder.mkdir()
        (folder / "index.html").write_text(
            page(f"{n['title']} — {n['region']} {n['type']} 모집공고 | 청약 한눈에", desc, SITE + n["path"], body), encoding="utf-8")
        urls.append((SITE + n["path"], "daily", "0.8"))

    # 전국 정책 페이지
    for p in programs:
        slug = slugify(p["name"], p["id"])
        p["path"] = f"/policy/{quote(slug)}/"
    for p in programs:
        slug = slugify(p["name"], p["id"])
        rows = [("지원 내용", p["benefit"]), ("지금 상태", " · ".join(x for x in [p["nowLabel"], p["nowText"]] if x)),
                ("신청 기간", p["applyPeriod"]),
                ("공식 경로", p["link"].get("where", ""))]
        rel = [(o["name"], o["benefit"], o["path"]) for o in programs
               if o is not p and o["category"] == p["category"]][:4]
        official = (f'<a class="btn coral" href="{html.escape(p["link"]["href"])}" target="_blank" rel="noopener">'
                    f'{html.escape(p["link"].get("text", "공식 페이지 보러 가기"))}</a>') if p["link"] else ""
        body = f"""<nav class="crumb"><a href="/">홈</a> › <a href="/#/policy">지원 정책</a> › {html.escape(p['category'])}</nav>
<article class="card">
<span class="badge coral">{html.escape(p['category'])}</span>
<h1>{html.escape(p['name'])}</h1>
<p class="lead">{html.escape(p['benefit'])}</p>
{rows_html(rows)}
{official}
<a class="btn ghost" href="/#/policy/{quote(p['id'])}">내 조건으로 신청 가능성 확인하기</a>
<p class="note">자격 기준은 소득·자산·혼인 기간 등에 따라 달라져요. 신청 전에 공식 페이지에서 확인하세요.</p>
</article>
{related_html(rel)}"""
        desc = f"{p['name']} — {p['benefit']}. 신청 기간과 공식 신청 경로, 내 조건 신청 가능성을 청약 한눈에에서 확인하세요."
        folder = BASE / "policy" / slug
        folder.mkdir(exist_ok=True)
        (folder / "index.html").write_text(
            page(f"{p['name']} | 청약 한눈에", desc, SITE + p["path"], body), encoding="utf-8")
        urls.append((SITE + p["path"], "weekly", "0.8"))

    # 지역 정책 페이지 (서울·경기·수원)
    for p in regionals:
        slug = slugify(p["name"], "region-policy")
        p["path"] = f"/region-policy/{quote(slug)}/"
    for p in regionals:
        slug = slugify(p["name"], "region-policy")
        rows = [("지역", p["region"]), ("지원 내용", p["benefit"]),
                ("대상", p["who"]), ("신청", p["when"])]
        rel = [(o["name"], o["benefit"], o["path"]) for o in regionals
               if o is not p and o["region"] == p["region"]][:4]
        body = f"""<nav class="crumb"><a href="/">홈</a> › <a href="/#/policy">지원 정책</a> › {html.escape(p['region'])} 정책</nav>
<article class="card">
<span class="badge coral">{html.escape(p['region'])} 정책</span>
<h1>{html.escape(p['name'])}</h1>
<p class="lead">{html.escape(p['benefit'])}</p>
{rows_html(rows)}
<a class="btn coral" href="{html.escape(p['url'])}" target="_blank" rel="noopener">공식 페이지 보러 가기</a>
<a class="btn ghost" href="/#/policy">내 조건으로 신청 가능성 확인하기</a>
<p class="note">모집 시기와 자격은 해마다 달라질 수 있어요. 신청 전에 공식 공고를 확인하세요.</p>
</article>
{related_html(rel)}"""
        desc = f"{p['name']} — {p['benefit']}. 대상: {p['who']}. 신청 방법과 공식 페이지를 청약 한눈에에서 확인하세요."
        folder = BASE / "region-policy" / slug
        folder.mkdir(exist_ok=True)
        (folder / "index.html").write_text(
            page(f"{p['name']} | 청약 한눈에", desc, SITE + p["path"], body), encoding="utf-8")
        urls.append((SITE + p["path"], "weekly", "0.7"))

    # 허브 페이지
    hubs = [
        ("notice", "청약 공고 모음", "LH·SH·GH·청약홈 현재 공고",
         [(n["title"], f'{n["agency"]} · {n["type"]} · {n["region"]} · {n["meta"]}', n["path"]) for n, _ in notice_pages]),
        ("policy", "청년·신혼 지원 정책 모음", "대출·월세·적금·출산 지원 정책",
         [(p["name"], p["benefit"], p["path"]) for p in programs]),
        ("region-policy", "서울·경기 지역 정책 모음", "서울·경기·수원 청년·신혼 정책",
         [(p["name"], f'{p["region"]} · {p["benefit"]}', p["path"]) for p in regionals]),
    ]
    for folder_name, title, lead, items in hubs:
        body = f"""<nav class="crumb"><a href="/">홈</a> › {html.escape(title)}</nav>
<article class="card"><h1>{html.escape(title)}</h1><p class="lead">{html.escape(lead)} {len(items)}건을 한눈에 모았어요.</p></article>
<h2>전체 목록</h2>
{''.join(f'<a class="rel" href="{u}">{html.escape(t)}<small>{html.escape(s)}</small></a>' for t, s, u in items)}"""
        (BASE / folder_name / "index.html").write_text(
            page(f"{title} | 청약 한눈에", f"{lead} {len(items)}건. 마감일·신청 기간과 공식 공고 링크를 청약 한눈에에서 확인하세요.",
                 f"{SITE}/{folder_name}/", body), encoding="utf-8")
        urls.append((f"{SITE}/{folder_name}/", "daily", "0.9"))

    sm = ['<?xml version="1.0" encoding="UTF-8"?>',
          '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, freq, pri in urls:
        sm += ["  <url>", f"    <loc>{html.escape(loc)}</loc>",
               f"    <changefreq>{freq}</changefreq>", f"    <priority>{pri}</priority>", "  </url>"]
    sm.append("</urlset>")
    (BASE / "sitemap.xml").write_text("\n".join(sm) + "\n", encoding="utf-8")
    print(f"notices={len(notices)} programs={len(programs)} regionals={len(regionals)} urls={len(urls)}")


if __name__ == "__main__":
    main()
