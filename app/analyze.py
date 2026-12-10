"""Turn fetched HTML into structured facts: text chunks, outline, links, tech stack, SEO and security checks."""
from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Comment

from .crawler import Fetched, site_key
from .keywords import guess_category

NOISE_TAGS = ["script", "style", "noscript", "template", "svg", "iframe", "form", "button", "select"]
CHROME_TAGS = ["nav", "header", "footer", "aside"]

TECH_SIGNATURES = [
    # (name, category, regex over html, header name, header regex)
    ("WordPress", "CMS", r"wp-content|wp-includes", None, None),
    ("Shopify", "E-commerce", r"cdn\.shopify\.com|Shopify\.theme", None, None),
    ("Wix", "Site builder", r"static\.wixstatic\.com|wix-bolt", None, None),
    ("Squarespace", "Site builder", r"squarespace\.com|static1\.squarespace", None, None),
    ("Webflow", "Site builder", r"webflow\.(com|js)|data-wf-page", None, None),
    ("Ghost", "CMS", r"ghost-(url|portal)|content=\"Ghost", None, None),
    ("Drupal", "CMS", r"drupal-settings-json|/sites/default/files", None, None),
    ("Next.js", "Framework", r"__NEXT_DATA__|/_next/static", "x-powered-by", r"Next\.js"),
    ("Nuxt", "Framework", r"__NUXT__|/_nuxt/", None, None),
    ("Gatsby", "Framework", r"___gatsby|gatsby-", None, None),
    ("Astro", "Framework", r"astro-island|data-astro-", None, None),
    ("SvelteKit", "Framework", r"__sveltekit|svelte-", None, None),
    ("React", "JS library", r"data-reactroot|react-dom|__REACT", None, None),
    ("Vue.js", "JS library", r"data-v-[0-9a-f]{6,}|vue(\.min)?\.js", None, None),
    ("Angular", "Framework", r"ng-version=|ng-app", None, None),
    ("jQuery", "JS library", r"jquery(\.min)?\.js|jquery-\d", None, None),
    ("Alpine.js", "JS library", r"alpinejs|alpine(\.min)?\.js", None, None),
    ("htmx", "JS library", r"hx-(get|post|target)=|htmx(\.min)?\.js", None, None),
    ("Tailwind CSS", "CSS", r"\b(?:sm|md|lg):(?:flex|grid|hidden|block)\b|tailwind", None, None),
    ("Bootstrap", "CSS", r"bootstrap(\.min)?\.(css|js)|class=\"[^\"]*\bcol-(sm|md|lg)-\d", None, None),
    ("Font Awesome", "Icons", r"font-?awesome|fa-solid|fa-brands", None, None),
    ("Google Fonts", "Fonts", r"fonts\.googleapis\.com", None, None),
    ("Google Analytics", "Analytics", r"google-analytics\.com|gtag\(|googletagmanager\.com/gtag", None, None),
    ("Google Tag Manager", "Tag manager", r"googletagmanager\.com/gtm\.js|GTM-[A-Z0-9]+", None, None),
    ("Plausible", "Analytics", r"plausible\.io/js", None, None),
    ("Hotjar", "Analytics", r"static\.hotjar\.com", None, None),
    ("Meta Pixel", "Advertising", r"connect\.facebook\.net/.+/fbevents\.js", None, None),
    ("Stripe", "Payments", r"js\.stripe\.com", None, None),
    ("reCAPTCHA", "Security", r"google\.com/recaptcha", None, None),
    ("Cloudflare", "CDN", r"cdnjs\.cloudflare\.com|/cdn-cgi/", "server", r"cloudflare"),
    ("Vercel", "Hosting", None, "server", r"Vercel"),
    ("Netlify", "Hosting", None, "server", r"Netlify"),
    ("GitHub Pages", "Hosting", None, "server", r"GitHub\.com"),
    ("Nginx", "Web server", None, "server", r"nginx"),
    ("Apache", "Web server", None, "server", r"Apache"),
    ("Microsoft IIS", "Web server", None, "server", r"IIS"),
    ("Amazon CloudFront", "CDN", None, "via", r"CloudFront"),
    ("Fastly", "CDN", None, "x-served-by", r"cache-"),
    ("PHP", "Language", None, "x-powered-by", r"PHP"),
    ("Express", "Framework", None, "x-powered-by", r"Express"),
    ("ASP.NET", "Framework", r"__VIEWSTATE", "x-powered-by", r"ASP\.NET"),
]

SECURITY_HEADERS = [
    ("strict-transport-security", "HSTS", "Forces HTTPS on return visits."),
    ("content-security-policy", "Content-Security-Policy", "Limits where scripts and other resources can load from."),
    ("x-content-type-options", "X-Content-Type-Options", "Stops browsers guessing file types."),
    ("x-frame-options", "X-Frame-Options", "Prevents the page being framed (clickjacking)."),
    ("referrer-policy", "Referrer-Policy", "Controls what the browser leaks in the Referer header."),
    ("permissions-policy", "Permissions-Policy", "Restricts powerful browser features such as the camera."),
]


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def parse_page(page: Fetched) -> dict:
    soup = BeautifulSoup(page.html, "html.parser")
    for c in soup.find_all(string=lambda t: isinstance(t, Comment)):
        c.extract()
    head_title = clean_text(soup.title.get_text()) if soup.title else ""
    meta = {}
    for m in soup.find_all("meta"):
        k = (m.get("name") or m.get("property") or "").lower()
        if k and m.get("content"):
            meta[k] = clean_text(m["content"])[:400]
    html_tag = soup.find("html")
    lang = html_tag.get("lang", "") if html_tag else ""
    canonical = soup.find("link", rel=lambda v: v and "canonical" in v)
    icon = soup.find("link", rel=lambda v: v and "icon" in " ".join(v if isinstance(v, list) else [v]).lower())

    images = soup.find_all("img")
    imgs_missing_alt = sum(1 for i in images if not (i.get("alt") or "").strip() and i.get("alt") != "")
    scripts = soup.find_all("script")
    ext_scripts = [s.get("src") for s in scripts if s.get("src")]
    styles = soup.find_all("link", rel=lambda v: v and "stylesheet" in v)

    key = site_key(page.url)
    internal, external = [], []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")) or not href:
            continue
        absu = urljoin(page.url, href)
        if urlsplit(absu).scheme not in ("http", "https"):
            continue
        (internal if site_key(absu) == key else external).append({"url": absu, "text": clean_text(a.get_text())[:80]})

    headings = [{"level": int(h.name[1]), "text": clean_text(h.get_text())[:160]}
                for h in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]) if clean_text(h.get_text())]

    # main text: drop noise, prefer <main>/<article>, fall back to body minus chrome
    for t in soup(NOISE_TAGS):
        t.decompose()
    main = soup.find("main") or soup.find("article") or soup.find(attrs={"role": "main"})
    body = main or soup.body or soup
    if not main:
        for t in body.find_all(CHROME_TAGS):
            t.decompose()
    blocks, section = [], head_title
    for el in body.find_all(["h1", "h2", "h3", "h4", "p", "li", "td", "blockquote", "pre", "dd", "figcaption"]):
        txt = clean_text(el.get_text(" "))
        if not txt:
            continue
        if el.name in ("h1", "h2", "h3", "h4"):
            section = txt[:120]
            continue
        if el.find(["p", "li"]):  # container; children will be visited
            continue
        if len(txt) < 25 and el.name != "td":
            continue
        blocks.append({"section": section, "text": txt})
    full_text = clean_text(body.get_text(" "))
    words = len(re.findall(r"\b\w+\b", full_text))

    return {
        "url": page.url, "status": page.status, "ms": page.elapsed_ms, "bytes": page.size,
        "title": head_title or (headings[0]["text"] if headings else urlsplit(page.url).path or "/"),
        "description": meta.get("description") or meta.get("og:description", ""),
        "meta": meta, "lang": lang, "canonical": canonical.get("href") if canonical else "",
        "icon": urljoin(page.url, icon["href"]) if icon and icon.get("href") else "",
        "headings": headings, "internal": internal, "external": external,
        "images": len(images), "images_missing_alt": imgs_missing_alt,
        "scripts": len(scripts), "external_scripts": ext_scripts[:60], "stylesheets": len(styles),
        "words": words, "blocks": blocks, "text": full_text[:20000],
        "viewport": "viewport" in meta, "generator": meta.get("generator", ""),
    }


def detect_tech(pages: list[Fetched]) -> list[dict]:
    found = {}
    blob = "\n".join(p.html[:400_000] for p in pages[:5])
    headers = pages[0].headers if pages else {}
    for name, cat, rx, hname, hrx in TECH_SIGNATURES:
        hit = None
        if rx and re.search(rx, blob, re.I):
            hit = "page source"
        if hname and hrx and re.search(hrx, headers.get(hname, ""), re.I):
            hit = f"{hname} header"
        if hit:
            found[name] = {"name": name, "category": cat, "evidence": hit}
    gen = re.search(r'<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)', blob, re.I)
    if gen:
        g = gen.group(1)[:60]
        found.setdefault(g, {"name": g, "category": "Generator", "evidence": "meta generator"})
    return list(found.values())


def seo_checks(p: dict) -> list[dict]:
    t, d = p["title"], p["description"]
    h1 = [h for h in p["headings"] if h["level"] == 1]
    checks = [
        ("Title tag", "pass" if 10 <= len(t) <= 65 else "warn" if t else "fail",
         f"{len(t)} characters" + ("" if 10 <= len(t) <= 65 else " (aim for 10–65)")),
        ("Meta description", "pass" if 50 <= len(d) <= 165 else "warn" if d else "fail",
         f"{len(d)} characters" if d else "missing"),
        ("One H1 heading", "pass" if len(h1) == 1 else "warn", f"{len(h1)} found"),
        ("Language attribute", "pass" if p["lang"] else "warn", p["lang"] or "missing <html lang>"),
        ("Mobile viewport", "pass" if p["viewport"] else "fail", "present" if p["viewport"] else "missing"),
        ("Canonical URL", "pass" if p["canonical"] else "warn", "present" if p["canonical"] else "missing"),
        ("Image alt text", "pass" if p["images_missing_alt"] == 0 else "warn",
         f"{p['images'] - p['images_missing_alt']}/{p['images']} images described" if p["images"] else "no images"),
        ("Open Graph tags", "pass" if "og:title" in p["meta"] else "warn", "present" if "og:title" in p["meta"] else "missing (link previews will be plain)"),
        ("Heading outline", "pass" if len(p["headings"]) >= 3 else "warn", f"{len(p['headings'])} headings"),
    ]
    return [{"name": n, "status": s, "detail": det} for n, s, det in checks]


def security_checks(page: Fetched) -> list[dict]:
    out = [{"name": "HTTPS", "status": "pass" if page.url.startswith("https://") else "fail",
            "detail": "served over TLS" if page.url.startswith("https://") else "served over plain HTTP"}]
    for h, label, why in SECURITY_HEADERS:
        v = page.headers.get(h, "")
        out.append({"name": label, "status": "pass" if v else "warn", "detail": (v[:90] + "…" if len(v) > 90 else v) if v else why})
    return out


def score(checks: list[dict]) -> int:
    pts = {"pass": 1.0, "warn": 0.5, "fail": 0.0}
    return round(100 * sum(pts[c["status"]] for c in checks) / max(1, len(checks)))


def build_report(pages: list[Fetched], parsed: list[dict], stats: dict) -> dict:
    home = parsed[0]
    ext_domains = Counter(site_key(l["url"]) for p in parsed for l in p["external"])
    tech = detect_tech(pages)
    seo = seo_checks(home)
    sec = security_checks(pages[0])
    a11y = [
        {"name": "Language set", "status": "pass" if home["lang"] else "fail", "detail": home["lang"] or "missing"},
        {"name": "Image alt text", "status": "pass" if home["images_missing_alt"] == 0 else "warn",
         "detail": f"{home['images_missing_alt']} without alt" if home["images_missing_alt"] else "all described"},
        {"name": "Heading structure", "status": "pass" if any(h["level"] == 1 for h in home["headings"]) else "warn",
         "detail": "has an H1" if any(h["level"] == 1 for h in home["headings"]) else "no H1"},
        {"name": "Zoomable viewport", "status": "fail" if "user-scalable=no" in home["meta"].get("viewport", "").replace(" ", "") else "pass",
         "detail": home["meta"].get("viewport", "")[:60] or "default"},
    ]
    category = guess_category(" ".join(p["text"] for p in parsed)[:60000])
    total_words = sum(p["words"] for p in parsed)
    return {
        "url": home["url"], "host": urlsplit(home["url"]).hostname, "title": home["title"], "description": home["description"],
        "icon": home["icon"], "lang": home["lang"], "status": home["status"],
        "load_ms": home["ms"], "kb": round(home["bytes"] / 1024, 1),
        "pages": [{"url": p["url"], "title": p["title"], "words": p["words"], "headings": len(p["headings"]), "ms": p["ms"]} for p in parsed],
        "totals": {"pages": len(parsed), "words": total_words, "reading_min": max(1, round(total_words / 230)),
                   "internal_links": len({l["url"] for p in parsed for l in p["internal"]}),
                   "external_links": len({l["url"] for p in parsed for l in p["external"]}),
                   "images": sum(p["images"] for p in parsed), "scripts": home["scripts"], "stylesheets": home["stylesheets"]},
        "outline": home["headings"][:60],
        "top_domains": [{"domain": d, "count": c} for d, c in ext_domains.most_common(8)],
        "tech": tech, "seo": seo, "security": sec, "a11y": a11y,
        "scores": {"seo": score(seo), "security": score(sec), "accessibility": score(a11y)},
        "keyword_category": category,
        "crawl": stats,
    }
