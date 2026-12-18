#!/usr/bin/env python3
"""Gera headlines.json: leads ao vivo do ticker do CorticFlow.

Busca os RSS ja usados pelo automate.py, extrai manchete curta + fonte +
horario + link + tema + title_pt (manchete traduzida p/ o ticker em PT), deduplica e mantem ~20 itens recentes.
Os leads ficam em campo claro ("leads") para a rotina diaria das 06:30
usa-los como pauta: lead forte vira materia nossa, e o ticker passa a
linkar para a nossa noticia (match por link/titulo no index.html).

Somente biblioteca padrao: roda em qualquer Python 3.9+, sem dependencias.
Se todas as fontes falharem, mantem o headlines.json existente intacto.
"""
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

# (fonte, url, tema) — mesmas fontes confiaveis do automate.py
FEEDS = [
    ("Google DeepMind", "https://blog.google/technology/ai/rss/", "ai-models"),
    ("Nvidia Newsroom", "https://nvidianews.nvidia.com/releases.xml", "semiconductors"),
    ("OpenAI Blog", "https://openai.com/blog/rss.xml", "ai-models"),
    ("Anthropic Research", "https://www.anthropic.com/news.rss", "ai-models"),
    ("DeepSeek Updates", "https://blog.deepseek.com/rss/", "ai-models"),
    ("MIT Tech Review", "https://www.technologyreview.com/feed/", "ai-models"),
    ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/index", "infrastructure"),
    ("The Verge", "https://www.theverge.com/rss/index.xml", "infrastructure"),
    ("Engadget", "https://www.engadget.com/rss.xml", "infrastructure"),
    ("TechCrunch", "https://techcrunch.com/feed/", "ai-models"),
    ("Wired", "https://www.wired.com/feed/rss", "infrastructure"),
    ("IEEE Spectrum", "https://spectrum.ieee.org/feeds/feed.rss", "physical-ai"),
    ("Krebs on Security", "https://krebsonsecurity.com/feed/", "security"),
    ("9to5Mac", "https://9to5mac.com/feed/", "apple"),
    ("MacRumors", "https://feeds.macrumors.com/MacRumors-All", "apple"),
    ("Apple Newsroom", "https://www.apple.com/newsroom/rss-feed.rss", "apple"),
    ("Windows Central", "https://www.windowscentral.com/feed", "pc-windows"),
    ("Tom's Hardware", "https://www.tomshardware.com/feeds/all", "pc-windows"),
    ("PCWorld", "https://www.pcworld.com/feed", "pc-windows"),
    ("Eurogamer", "https://www.eurogamer.net/feed", "games"),
    ("PC Gamer", "https://www.pcgamer.com/rss/", "games"),
    ("GamesIndustry.biz", "https://www.gamesindustry.biz/feed", "games"),
    ("Game Developer", "https://www.gamedeveloper.com/rss.xml", "games"),
]

# Games so entra com angulo tecnologico/industrial (mesma regra do site).
GAME_TECH_KEYWORDS = (
    "ai", "artificial intelligence", "npc", "hardware", "gpu", "cpu",
    "ps5", "playstation", "xbox", "pc", "steam", "cloud", "engine",
    "patch", "update", "performance", "fps", "ray tracing", "dlss",
    "sales", "revenue", "studio", "layoff", "acquisition", "security",
    "ban", "cheat", "mod", "server", "online", "platform", "chip",
    "nvidia", "amd", "intel", "rockstar", "take-two", "gta",
)
# Fora do ticker: oferta, review, rumor fraco, lista de compras.
EXCLUDE = re.compile(
    r"\b(deals?|discount|coupon|on sale|% off|best .{0,30}to buy|"
    r"review|hands-on|rumou?r(ed|s)?|speculation|how to watch|"
    r"trailer|gameplay|walkthrough|spoiler|tips|lowest price|how to|"
    r"we want|gift guide|buying guide)\b",
    re.IGNORECASE,
)

MAX_LEADS = 20
MAX_PER_SOURCE = 3
MAX_AGE = timedelta(hours=48)
OUTPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "headlines.json")


def clean(text):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def norm_link(link):
    parts = urllib.parse.urlsplit(link.strip())
    query = urllib.parse.parse_qsl(parts.query)
    query = [(k, v) for k, v in query if not k.lower().startswith(("utm_", "fbclid", "gclid"))]
    return urllib.parse.urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"),
         urllib.parse.urlencode(query), "")
    )


def title_key(title):
    words = re.findall(r"[a-z0-9]+", title.lower())
    return " ".join(words[:10])


def parse_date(value):
    if not value:
        return None
    value = value.strip()
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def local(tag):
    return tag.rsplit("}", 1)[-1].lower()


def child_text(elem, names):
    for child in elem:
        if local(child.tag) in names:
            if local(child.tag) == "link" and child.get("href"):
                return child.get("href")
            if child.text and child.text.strip():
                return child.text
    return ""


def fetch_feed(source, url, tema):
    req = urllib.request.Request(
        url, headers={"User-Agent": "CorticFlowTicker/1.0 (+https://corticflow.github.io/corticflow/)"}
    )
    with urllib.request.urlopen(req, timeout=20) as res:
        raw = res.read()
    root = ET.fromstring(raw)
    items = []
    for elem in root.iter():
        if local(elem.tag) not in ("item", "entry"):
            continue
        title = clean(child_text(elem, ("title",)))
        link = clean(child_text(elem, ("link", "guid")))
        published = parse_date(child_text(elem, ("pubdate", "published", "updated", "date")))
        if title and link.startswith("http"):
            items.append({
                "title": title[:180],
                "source": source,
                "link": link,
                "published_at": published.isoformat() if published else None,
                "tema": tema,
                "_dt": published,
            })
    return items


# --- Traducao PT das manchetes (ticker em portugues) ---
# Cache: reaproveita title_pt do headlines.json anterior (so traduz lead novo).
# Rota principal sem custo: Gemini texto em lote (GEMINI_API_KEY no ambiente;
# o workflow do ticker precisa expor o secret ja existente no repo).
# Fallbacks publicos com pausa e parada em 429. Se tudo falhar, title_pt
# fica ausente e o site mostra o titulo original (nunca quebra o ticker).
import time


def _http_json(url, data=None, headers=None, timeout=20):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8", "replace"))


def _valid_pt(text):
    text = clean(text)
    if not text or len(text) > 220:
        return None
    if "MYMEMORY WARNING" in text.upper() or "QUERY LENGTH LIMIT" in text.upper():
        return None
    return text


def _gemini_batch(titles):
    key = os.getenv("GEMINI_API_KEY")
    if not key or not titles:
        return {}
    prompt = (
        "Traduza cada manchete de tecnologia abaixo para portugues brasileiro, "
        "mantendo nomes proprios e marcas. Responda SOMENTE um array JSON de "
        "strings, na mesma ordem e quantidade.\n" + json.dumps(titles, ensure_ascii=False)
    )
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    data = _http_json(
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-3.8-flash:generateContent",
        data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
    )
    text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    arr = json.loads(text)
    if not isinstance(arr, list) or len(arr) != len(titles):
        return {}
    return {t: _valid_pt(v) for t, v in zip(titles, arr) if _valid_pt(v)}


def _public_one(title):
    q = urllib.parse.quote(title)
    data = _http_json(
        "https://translate.googleapis.com/translate_a/single"
        f"?client=gtx&sl=en&tl=pt&dt=t&q={q}",
        headers={"User-Agent": "Mozilla/5.0 (CorticFlowTicker)"},
    )
    return _valid_pt("".join(seg[0] for seg in data[0] if seg and seg[0]))


def add_title_pt(leads):
    cache = {}
    try:
        with open(OUTPUT, encoding="utf-8") as fh:
            for old in json.load(fh).get("leads", []):
                if old.get("title_pt"):
                    cache[norm_link(old.get("link", ""))] = old["title_pt"]
                    cache[old.get("title", "")] = old["title_pt"]
    except Exception:
        pass
    missing = []
    for lead in leads:
        cached = cache.get(norm_link(lead["link"])) or cache.get(lead["title"])
        if cached:
            lead["title_pt"] = cached
        else:
            missing.append(lead)
    if not missing:
        return
    translated = {}
    try:
        translated = _gemini_batch([l["title"] for l in missing])
    except Exception as exc:
        print(f"traducao Gemini falhou: {exc}", file=sys.stderr)
    for lead in missing:
        pt = translated.get(lead["title"])
        if not pt:
            try:
                time.sleep(1.2)
                pt = _public_one(lead["title"])
            except Exception:
                break  # 429/bloqueio: para, mantem original nos demais
        if pt:
            lead["title_pt"] = pt


def main():
    now = datetime.now(timezone.utc)
    collected, failures = [], []
    for source, url, tema in FEEDS:
        try:
            collected.extend(fetch_feed(source, url, tema))
        except Exception as exc:  # fonte fora do ar nao derruba o ticker
            failures.append(f"{source}: {exc}")

    leads, seen_links, seen_titles, seen_word_sets, per_source = [], set(), set(), [], {}
    collected.sort(key=lambda x: x["_dt"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    for item in collected:
        title, link = item["title"], norm_link(item["link"])
        if item["_dt"] is None or now - item["_dt"] > MAX_AGE or item["_dt"] > now + timedelta(hours=2):
            continue
        if EXCLUDE.search(title):
            continue
        if item["tema"] == "games" and not any(
            re.search(rf"\b{re.escape(k)}\b", title.lower()) for k in GAME_TECH_KEYWORDS
        ):
            continue
        words = {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 3}
        if link in seen_links or title_key(title) in seen_titles:
            continue
        if any(words and len(words & prev) / min(len(words), len(prev)) >= 0.7
               for prev in seen_word_sets):
            continue
        if per_source.get(item["source"], 0) >= MAX_PER_SOURCE:
            continue
        seen_links.add(link)
        seen_titles.add(title_key(title))
        seen_word_sets.append(words)
        per_source[item["source"]] = per_source.get(item["source"], 0) + 1
        item["link"] = link
        del item["_dt"]
        leads.append(item)
        if len(leads) >= MAX_LEADS:
            break

    if not leads:
        print("Nenhum lead novo; headlines.json existente mantido.", file=sys.stderr)
        for failure in failures:
            print("  falha:", failure, file=sys.stderr)
        return 0

    add_title_pt(leads)
    payload = {
        "generated_at": now.isoformat(),
        "note": "Leads ao vivo do ticker. A rotina das 06:30 usa os fortes como pauta; "
                "quando a materia nossa sai, o clique do ticker abre a nossa noticia.",
        "leads": leads,
    }
    with open(OUTPUT, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print(f"headlines.json: {len(leads)} leads de {len(per_source)} fontes "
          f"({len(failures)} fontes falharam).")
    for failure in failures:
        print("  falha:", failure)
    return 0


if __name__ == "__main__":
    sys.exit(main())
