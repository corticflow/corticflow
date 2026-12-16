import base64
from datetime import datetime, timezone
import json
import os
import random
import re
import time
import urllib.parse
import feedparser
import google.generativeai as genai
import requests

RSS_FEEDS = {
    "Google DeepMind": "https://blog.google/technology/ai/rss/",
    "Nvidia Newsroom": "https://nvidianews.nvidia.com/releases.xml",
    "OpenAI Blog": "https://openai.com/blog/rss.xml",
    "Anthropic Research": "https://www.anthropic.com/news.rss",
    "DeepSeek Updates": "https://blog.deepseek.com/rss/",
    "MIT Tech Review": "https://www.technologyreview.com/feed/",
    "Ars Technica": "https://feeds.arstechnica.com/arstechnica/index",
    "The Verge": "https://www.theverge.com/rss/index.xml",
    "Engadget": "https://www.engadget.com/rss.xml",
    "9to5Mac": "https://9to5mac.com/feed/",
    "TechCrunch": "https://techcrunch.com/feed/",
    "Wired": "https://www.wired.com/feed/rss",
    "IEEE Spectrum": "https://spectrum.ieee.org/feeds/feed.rss",
    "Hacker News": "https://hnrss.org/frontpage",
    "Krebs on Security": "https://krebsonsecurity.com/feed/",
    "ArXiv IA": "https://rss.arxiv.org/rss/cs.AI",
}

# Games & Tecnologia (16/12/2026): fontes validadas por HTTP/parse.
# Ângulo editorial tecnológico (IA, hardware, plataformas, indústria,
# patches, segurança, nuvem, PC) — nunca review/detonado/spoiler.
# Limite: no máximo MAX_GAMES_PER_RUN matéria de games por execução,
# para não diluir a identidade principal (IA/semicondutores/infra).
GAME_RSS_FEEDS = {
    "Eurogamer": "https://www.eurogamer.net/feed",
    "PC Gamer": "https://www.pcgamer.com/rss/",
    "GamesIndustry.biz": "https://www.gamesindustry.biz/feed",
    "IGN": "https://feeds.feedburner.com/ign/all",
    "Game Developer": "https://www.gamedeveloper.com/rss.xml",
}
MAX_GAMES_PER_RUN = 1
GAME_TECH_KEYWORDS = (
    "ai", "artificial intelligence", "npc", "hardware", "gpu", "cpu",
    "ps5", "playstation", "xbox", "pc", "steam", "cloud", "engine",
    "patch", "update", "performance", "fps", "ray tracing", "dlss",
    "sales", "revenue", "studio", "layoff", "acquisition", "security",
    "ban", "cheat", "mod", "server", "online", "platform", "chip",
    "nvidia", "amd", "intel", "rockstar", "take-two", "gta",
)

# REGRA DO RAPHAEL (14/12/2026): matéria só sobe com capa fotorealista
# contextual de qualidade, sem marca d'água. NUNCA usar gerador gratuito
# fraco (Pollinations) nem placeholder/logo. Se a geração boa (Imagen)
# falhar, a matéria é SEGURADA (não publica) e tenta-se outra pauta.
POSTS_PER_RUN = 6  # GitHub pula/atrasa schedules: 6 por execução compensa e mantém o feed fresco
MAX_ARCHIVE = 150


def slugify(text):
  text = re.sub(r"[^\w\s-]", "", text).strip().lower()
  return re.sub(r"[-\s]+", "-", text)[:45] or "post"


def load_existing_posts():
  if os.path.exists("posts.json"):
    try:
      with open("posts.json", "r", encoding="utf-8") as f:
        data = json.load(f)
        if isinstance(data, list):
          return data
    except Exception as e:
      print(f"Aviso ao ler posts.json existente: {e}")
  return []


def generate_ai_cover(api_key, image_prompt, output_path):
  os.makedirs(os.path.dirname(output_path), exist_ok=True)

  for attempt in range(3):
    if not api_key:
      break
    try:
      url = f"https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict?key={api_key}"
      payload = {
          "instances": [{
              "prompt": (
                  f"{image_prompt}, 16:9 panoramic view, cinematic editorial"
                  " photography, 8k resolution, photorealistic technology,"
                  " dark slate aesthetic, no text, no logos, no watermark"
              )
          }],
          "parameters": {
              "sampleCount": 1,
              "aspectRatio": "16:9",
              "outputOptions": {"mimeType": "image/jpeg"},
          },
      }
      res = requests.post(
          url,
          headers={"Content-Type": "application/json"},
          json=payload,
          timeout=30,
      )
      if res.status_code == 200:
        data = res.json()
        if (
            "predictions" in data
            and data["predictions"]
            and "bytesBase64Encoded" in data["predictions"][0]
        ):
          raw = base64.b64decode(
              data["predictions"][0]["bytesBase64Encoded"]
          )
          if len(raw) > 15000 and raw[:3] == b"\xff\xd8\xff":
            with open(output_path, "wb") as f:
              f.write(raw)
            print(f"[Imagen] Capa gerada: {output_path} ({len(raw)} bytes)")
            return True
          print(f"[Imagen] Resposta sem imagem válida ({len(raw)} bytes)")
    except Exception as e:
      print(f"[Imagen] Falha tentativa {attempt + 1}/3: {e}")
    if attempt < 2:
      time.sleep(10 * (attempt + 1))

  # Sem fallback gratuito: Pollinations/placeholder estão proibidos
  # (regra 14/12/2026). Sem capa boa, retorna False e a matéria é segurada.
  print("[Capa] Imagen indisponível/falhou — matéria segurada, sem publicar.")
  return False


def generate_bilingual_post(
    model, source_name, original_title, original_summary, is_quick_note=False
):
  style_instruction = (
      "Formato NOTA RÁPIDA (estilo Storystream): 1 a 2 parágrafos diretos e"
      " analíticos."
      if is_quick_note
      else (
          "Formato MATÉRIA ANALÍTICA COMPLETA: 3 a 5 parágrafos aprofundados"
          " sobre arquitetura, impacto de mercado e engenharia."
      )
  )

  prompt = f"""
Atue como Editor-Chefe Sênior da publicação internacional CorticFlow (especializada em IA, semicondutores, infraestrutura e tecnologia).
Se a pauta for de games, a categoria é "games" e o ângulo é tecnológico (IA de NPCs, motor gráfico, hardware, plataformas, indústria, patches, segurança): nada de review, detonado ou spoiler, e a imagem é ilustrativa, nunca parecendo screenshot oficial nem usando logos/personagens de franquias.
Reescreva esta pauta 100% DO ZERO com voz editorial própria e autoral, sem copiar frases ou estruturas dos portais originais.
{style_instruction}

Produza versões independentes em Português do Brasil (PT-BR) e Inglês Americano (EN-US), além de um prompt visual cinematográfico em inglês.

Pauta original:
Fonte: {source_name}
Título: {original_title}
Resumo: {original_summary}

Retorne ESTRITAMENTE um objeto JSON válido (sem markdown):
{{
  "category": "semiconductors | ai-models | infrastructure | security | physical-ai | games",
  "tag_pt": "Nome da Categoria em Português",
  "tag_en": "Category Name in English",
  "title_pt": "Título jornalístico autoral de impacto em Português",
  "title_en": "High-impact original journalistic headline in English",
  "excerpt_pt": "Resumo analítico de 2 frases em Português.",
  "excerpt_en": "Analytical 2-sentence summary in English.",
  "content_pt": "Texto completo em HTML simples (<p>...</p>) em Português.",
  "content_en": "Full text in simple HTML (<p>...</p>) in English.",
  "image_concept_prompt": "Cinematic editorial photograph of [visual concept of the core technology], 8k resolution, photorealistic, dramatic atmospheric lighting, no text"
}}
"""
  try:
    response = model.generate_content(
        prompt,
        generation_config={
            "response_mime_type": "application/json",
            "temperature": 0.35,
        },
    )
    raw = response.text.strip()
    if raw.startswith("```"):
      raw = re.sub(r"^```(?:json)?\s*", "", raw)
      raw = re.sub(r"\s*```$", "", raw)
    return json.loads(raw)
  except Exception as e:
    print(f"Erro Gemini ({source_name}): {e}")
    return None


def main():
  api_key = os.getenv("GEMINI_API_KEY")
  if not api_key:
    print("GEMINI_API_KEY não encontrada.")
    return

  os.makedirs("covers", exist_ok=True)
  genai.configure(api_key=api_key)
  model = genai.GenerativeModel("gemini-3.8-flash")

  existing_posts = load_existing_posts()
  existing_links = {p.get("link") for p in existing_posts if p.get("link")}

  candidates = []
  for source_name, url in RSS_FEEDS.items():
    try:
      feed = feedparser.parse(url)
      for entry in feed.entries[:4]:
        link = entry.get("link", "")
        if link and link not in existing_links:
          candidates.append((source_name, entry, False))
    except Exception as e:
      print(f"Feed {source_name}: {e}")

  game_candidates = []
  for source_name, url in GAME_RSS_FEEDS.items():
    try:
      feed = feedparser.parse(url)
      for entry in feed.entries[:6]:
        link = entry.get("link", "")
        text = (entry.get("title", "") + " " +
                entry.get("summary", entry.get("description", ""))).lower()
        if (link and link not in existing_links
                and any(k in text for k in GAME_TECH_KEYWORDS)):
          game_candidates.append((source_name, entry, True))
    except Exception as e:
      print(f"Feed games {source_name}: {e}")

  if not candidates:
    print("Nenhuma pauta inédita encontrada nesta rodada.")
    return

  random.shuffle(candidates)
  random.shuffle(game_candidates)
  selected = candidates[:POSTS_PER_RUN * 3]  # margem: pautas seguradas sem capa boa são puladas
  # Games entra com teto: até MAX_GAMES_PER_RUN pauta(s) na fila da rodada
  selected = game_candidates[:MAX_GAMES_PER_RUN] + selected

  now_utc = datetime.now(timezone.utc)
  date_pt_str = now_utc.strftime("%d/%m/%Y • %H:%M UTC")
  date_en_str = now_utc.strftime("%b %d, %Y • %H:%M UTC")
  timestamp_id = int(now_utc.timestamp())

  new_posts = []
  games_published = 0
  for i, (source, entry, is_game) in enumerate(selected):
    if is_game and games_published >= MAX_GAMES_PER_RUN:
      continue
    if len(new_posts) >= POSTS_PER_RUN:
      break
    title = entry.get("title", "Tecnologia de Fronteira")
    summary = entry.get("summary", entry.get("description", ""))
    link = entry.get("link", "")
    is_quick_note = len(new_posts) == POSTS_PER_RUN - 1  # última da rodada: nota rápida

    print(f"[{i+1}/{len(selected)}] Reescrevendo: {title[:45]}...")
    post_data = generate_bilingual_post(
        model, source, title, summary, is_quick_note=is_quick_note
    )
    if not post_data:
      continue

    slug = slugify(post_data.get("title_en", title))
    cover_file = f"covers/{timestamp_id}-{slug}.jpg"
    img_prompt = post_data.get(
        "image_concept_prompt", f"Advanced technology representing {title}"
    )

    has_img = generate_ai_cover(api_key, img_prompt, cover_file)
    if not has_img:
      # REGRA 14/12/2026: sem capa boa, NÃO publica (nem Pollinations,
      # nem placeholder). A pauta fica para uma próxima rodada.
      print(f"[Segurada] Sem capa de qualidade, não publicada: {title[:60]}")
      continue
    final_img = cover_file
    if is_game:
      games_published += 1
      post_data["category"] = "games"

    new_posts.append({
        "id": timestamp_id + len(new_posts),
        "type": "note" if is_quick_note else "article",
        "source": source,
        "link": link,
        "image": final_img,
        "category": post_data.get("category", "ai-models"),
        "date_pt": date_pt_str,
        "date_en": date_en_str,
        "tag_pt": post_data.get("tag_pt", "Inovação"),
        "tag_en": post_data.get("tag_en", "Innovation"),
        "title_pt": post_data.get("title_pt", title),
        "title_en": post_data.get("title_en", title),
        "excerpt_pt": post_data.get("excerpt_pt", summary[:160]),
        "excerpt_en": post_data.get("excerpt_en", summary[:160]),
        "content_pt": post_data.get("content_pt", summary),
        "content_en": post_data.get("content_en", summary),
    })
    time.sleep(2)

  if new_posts:
    updated_posts = (new_posts + existing_posts)[:MAX_ARCHIVE]
    with open("posts.json", "w", encoding="utf-8") as f:
      json.dump(updated_posts, f, ensure_ascii=False, indent=4)
    print(f"Sucesso: {len(new_posts)} novas publicações adicionadas ao topo!")
    write_sitemap(updated_posts)


def write_sitemap(posts):
  base = os.environ.get("SITE_URL", "https://corticflow.github.io/corticflow").rstrip("/")
  today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
  urls = [("/", "daily", "1.0"), ("/gta-vi.html", "daily", "0.9"),
          ("/ranking.html", "weekly", "0.8"), ("/about.html", "monthly", "0.6"),
          ("/contact.html", "monthly", "0.6"), ("/privacy.html", "monthly", "0.5"),
          ("/terms.html", "monthly", "0.5")]
  lines = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
  for path, freq, prio in urls:
    lines += ["  <url>", f"    <loc>{base}{path}</loc>",
              f"    <lastmod>{today}</lastmod>",
              f"    <changefreq>{freq}</changefreq>",
              f"    <priority>{prio}</priority>", "  </url>"]
  lines.append("</urlset>")
  with open("sitemap.xml", "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")
  with open("robots.txt", "w", encoding="utf-8") as f:
    f.write(f"User-agent: *\nAllow: /\n\nSitemap: {base}/sitemap.xml\n")


if __name__ == "__main__":
  main()
