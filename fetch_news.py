"""AI 동향 수집기 - 표준 라이브러리만 사용.
RSS(공식 블로그) + Hacker News + arXiv 에서 가져와 카테고리별로 분류해 data.json / data.js 로 저장."""
import gzip, json, os, re, ssl, subprocess, time, html, urllib.request, urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

OUT = Path(__file__).parent
UA = {"User-Agent": "ai-trends-bot/1.0"}

# 카테고리: models 신모델, agents 에이전트, math 수학, ethics 윤리/정책, research 연구
CATS = {
    "models": "신모델·출시",
    "agents": "에이전트",
    "math": "수학·추론",
    "ethics": "윤리·안전·정책",
    "research": "연구·기타",
}
KEYWORDS = {
    "math": r"\b(math|mathematic|theorem|proof|prove|olympiad|imo|erd[oö]s|conjecture|lean 4|formal verification|reasoning)\w*",
    "ethics": r"\b(ethic|safety|alignment|regulat|policy|governance|bias|fairness|responsible|copyright|privacy|risk|AI act|lawsuit|deepfake|misuse)\w*",
    "agents": r"\b(agent|agentic|mcp|computer use|tool use|autonomous|workflow|copilot|operator|assistant)\w*",
    "models": r"\b(launch|release|introduc|announc|new model|gpt|claude|gemini|llama|qwen|deepseek|mistral|grok|open[- ]source|open[- ]weight|benchmark|sota)\w*",
}
ORDER = ["math", "ethics", "agents", "models"]  # 먼저 맞는 카테고리 우선
KO_KEYWORDS = {
    "math": r"수학|난제|증명|정리 해결|추론",
    "ethics": r"윤리|안전|규제|정책|법안|저작권|개인정보|딥페이크|소송|위험|보안",
    "agents": r"에이전트|비서|자동화",
    "models": r"출시|공개|선보|발표|새 모델|오픈소스",
}
KR_RSS = [
    ("AI타임스", "https://www.aitimes.com/rss/allArticle.xml"),
    ("인공지능신문", "https://www.aitimes.kr/rss/allArticle.xml"),
    ("전자신문", "https://rss.etnews.com/04046.xml"),
    ("전자신문 과학", "https://rss.etnews.com/20.xml"),
    ("지디넷코리아", "https://feeds.feedburner.com/zdkorea"),
    ("블로터", "https://www.bloter.net/rss/allArticle.xml"),
    ("플래텀", "https://platum.kr/feed"),
    ("로봇신문", "https://www.irobotnews.com/rss/allArticle.xml"),
    ("대덕넷", "https://www.hellodd.com/rss/allArticle.xml"),
]
KST = timezone(timedelta(hours=9))

RSS = [
    ("OpenAI", "https://openai.com/news/rss.xml"),
    ("Google DeepMind", "https://deepmind.google/blog/rss.xml"),
    ("Google AI", "https://blog.google/technology/ai/rss/"),
    ("Google Research", "https://research.google/blog/rss/"),
    ("Google Developers", "https://developers.googleblog.com/feeds/posts/default"),
    ("Google Cloud AI", "https://cloudblog.withgoogle.com/products/ai-machine-learning/rss/"),
    ("OpenAI Dev", "https://developers.openai.com/rss.xml"),
    ("Hugging Face", "https://huggingface.co/blog/feed.xml"),
    ("Microsoft Research", "https://www.microsoft.com/en-us/research/feed/"),
    ("NVIDIA", "https://blogs.nvidia.com/blog/category/generative-ai/feed/"),
    ("Meta AI", "https://engineering.fb.com/category/ml-applications/feed/"),
    ("AWS ML", "https://aws.amazon.com/blogs/machine-learning/feed/"),
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("MIT Tech Review", "https://www.technologyreview.com/topic/artificial-intelligence/feed"),
]
HN_QUERIES = {
    "models": ["new AI model release", "GPT", "Claude", "Gemini", "open weights model"],
    "agents": ["AI agent", "agentic", "MCP server"],
    "math": ["AI mathematics proof", "Erdos problem AI", "IMO AI"],
    "ethics": ["AI safety", "AI regulation", "AI ethics", "AI copyright"],
}


def get(url, timeout=20):
    b = _get(url, timeout)
    return gzip.decompress(b) if b[:2] == bytes([0x1f, 0x8b]) else b


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.URLError as e:
        if not isinstance(e.reason, ssl.SSLError):
            raise  # 파이썬 인증서 목록에 없을 때: OS 인증서를 쓰는 curl로 (검증은 유지)
        return subprocess.run(["curl", "-sSL", "--max-time", str(timeout), "-A", UA["User-Agent"], url],
                              capture_output=True, check=True).stdout


def clean(s, n=300):
    s = re.sub(r"<[^>]+>", " ", html.unescape(s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[: n - 1] + "…" if len(s) > n else s


def classify(text, hint=None):
    if hint:
        return hint
    for c in ORDER:
        if re.search(KEYWORDS[c], text, re.I) or re.search(KO_KEYWORDS[c], text):
            return c
    return "research"


def parse_date(s, tz=timezone.utc):
    if not s:
        return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s)
    except Exception:
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=tz)  # 한국 매체는 시간대 없이 KST로 적는 곳이 있음
    return d.astimezone(timezone.utc)


def _child(el, *names):
    """네임스페이스를 무시하고 자식 요소를 찾음 (RSS 1.0, Atom, dc:date 대응)."""
    for n in names:
        for c in el:
            if c.tag.rsplit("}", 1)[-1] == n:
                return c
    return None


def _text(el, *names):
    c = _child(el, *names)
    return None if c is None else "".join(c.itertext())


def fetch_rss(name, url, lang="en", limit=25):
    root = ET.fromstring(get(url).lstrip())
    out = []
    entries = [e for e in root.iter() if e.tag.rsplit("}", 1)[-1] in ("item", "entry")]
    for e in entries[:limit]:
        link_el = _child(e, "link")
        link = None if link_el is None else (link_el.get("href") or link_el.text)
        title = _text(e, "title")
        d = parse_date(_text(e, "pubDate", "published", "date", "updated"), KST if lang == "ko" else timezone.utc)
        if not d:  # 한겨레 피드는 날짜가 없고 이미지 파일명에 게시 시각(유닉스 초)이 들어 있음
            m = re.search(r"/\d+_(1[6-9]\d{8})\d*_20\d{6}", _text(e, "description") or "")
            d = datetime.fromtimestamp(int(m.group(1)), timezone.utc) if m else None
        if not title or not link or not d:
            continue
        title, desc = clean(title, 200), clean(_text(e, "description", "summary"))
        out.append({"title": title, "url": link.strip(), "summary": desc, "source": name, "lang": lang,
                    "date": d.isoformat(), "cat": classify(title + " " + desc), "score": 0})
    return out


ANTHROPIC_PAGES = ["news", "research", "engineering"]


def fetch_anthropic(page):
    """Anthropic은 RSS가 없어 공식 사이트 목록 페이지를 직접 읽음."""
    b = get("https://www.anthropic.com/" + page).decode("utf8", "ignore")
    cats = {"announcements", "features", "product", "policy", "research", "societal-impacts", "interpretability",
            "alignment", "economic-research", "customers", "news", "engineering"}
    out, seen = [], set()
    for p in re.split(r"<time>", b)[1:]:
        date, rest = p.split("</time>", 1)
        rest = rest[:12000]
        head = re.search(r"<h\d[^>]*>(.*?)</h\d>", rest)
        if not head:
            continue
        links = [h for h in re.findall(r'href="(/(?:news|research|engineering)/[a-z0-9-]+)"', rest)
                 if h.rsplit("/", 1)[1] not in cats]
        href = links[0] if links else "/" + page
        title = clean(head.group(1), 200)
        try:
            d = datetime.strptime(date.strip(), "%b %d, %Y").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if title in seen:
            continue
        seen.add(title)
        out.append({"title": title, "url": "https://www.anthropic.com" + href, "summary": "Official Anthropic announcement",
                    "source": "Anthropic", "date": d.isoformat(), "cat": classify(title), "score": 0})
    return out


def fetch_hn(cat, q):
    since = int(time.time()) - 3 * 86400
    url = "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode({
        "query": q, "tags": "story", "hitsPerPage": 15,
        "numericFilters": f"created_at_i>{since},points>20"})
    out = []
    for h in json.loads(get(url)).get("hits", []):
        if not h.get("title"):
            continue
        link = h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}"
        out.append({"title": clean(h["title"], 200), "url": link, "summary": f"HN {h.get('points', 0)} points · {h.get('num_comments', 0)} comments",
                    "source": "Hacker News", "date": h["created_at"], "cat": cat,
                    "score": h.get("points", 0), "discuss": f"https://news.ycombinator.com/item?id={h['objectID']}"})
    return out


def fetch_papers():
    """Hugging Face 일간 논문 (arXiv가 이 네트워크에서 차단되어 대체)."""
    out = []
    for h in json.loads(get("https://huggingface.co/api/daily_papers?limit=40")):
        p = h.get("paper", {})
        d = parse_date(p.get("publishedAt") or h.get("publishedAt"))
        if not p.get("title") or not d:
            continue
        title, summ = clean(p["title"], 200), clean(p.get("summary"))
        out.append({"title": title, "url": "https://huggingface.co/papers/" + p["id"], "summary": summ,
                    "source": "HF Papers", "date": d.isoformat(), "cat": classify(title + " " + summ),
                    "score": p.get("upvotes", 0)})
    return out


TRUSTED = {"OpenAI", "OpenAI Dev", "Anthropic", "Google DeepMind", "Google Research", "Hugging Face", "HF Papers"}
AI_STRONG = re.compile(r"(artificial intelligence|machine learning|\bLLMs?\b|large language|language models?|\bGPT[\w-]*|ChatGPT|OpenAI|"
                       r"Anthropic|\bClaude\b|\bGemini\b|\bGemma\b|\bLlama\b|Mistral|DeepSeek|\bQwen\b|\bGrok\b|Copilot|"
                       r"neural net|deep learning|generative|agentic|AI agents?|chatbots?|reasoning model|foundation model|"
                       r"\bMCP\b|Hugging Face|diffusion model|AI model|\bAGI\b)", re.I)
AI_WORD = re.compile(r"(?<![A-Za-z])AI(?![A-Za-z])")  # "AI가" 처럼 한글이 붙어도 잡음
AI_KO = re.compile(r"인공지능|생성형|챗GPT|오픈AI|앤트로픽|제미나이|클로드|거대언어모델|딥러닝|머신러닝")


def is_ai(it):
    if it["source"] in TRUSTED:
        return True
    t = it["title"] + " " + (it["summary"] if it["source"] != "Hacker News" else "")
    return bool(AI_WORD.search(t) or AI_STRONG.search(t) or AI_KO.search(t))


LANGS = {"ko": "ko", "en": "en", "zh": "zh-CN", "ja": "ja", "fr": "fr", "hi": "hi"}  # 파일 코드 -> 구글 번역 코드
BUDGET = 300  # 한 번 수집에서 번역에 쓸 최대 초 (넘으면 다음 주기에 이어서)


NL = chr(10)


class RateLimited(Exception):
    pass


LIMITED = []  # 이번 주기에 429를 만났으면 나머지 주제도 번역 중단
STATE = Path(__file__).parent / "translate_state.json"  # 거절당한 뒤 쉬는 시간
MAX_REQ, GAP = 8, 5.0  # 분야마다 한 주기에 보낼 최대 요청 수, 요청 간격(초)


def cooldown():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {"until": 0, "fails": 0}


def set_cooldown(fails):
    """거절이 이어질수록 오래 쉼: 30분, 1시간, 2시간, 4시간, 최대 6시간."""
    wait = min(1800 * 2 ** (fails - 1), 21600) if fails else 0
    STATE.write_text(json.dumps({"until": time.time() + wait, "fails": fails}), encoding="utf-8")
    return wait


def translate_batch(texts, tl, sl="en"):
    """여러 문장을 한 요청(POST)으로 번역. 줄 수가 안 맞으면 None."""
    body = urllib.parse.urlencode({"client": "gtx", "sl": sl, "tl": tl, "dt": "t",
                                   "q": NL.join(re.sub(r"\s+", " ", t) for t in texts)}).encode()
    req = urllib.request.Request("https://translate.googleapis.com/translate_a/single", data=body, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            res = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise RateLimited()
        return None
    out = "".join(seg[0] for seg in res[0] if seg and seg[0]).split(NL)
    out = [x.strip() for x in out]
    return out if len(out) == len(texts) else None


PUBLIC_SITE = "https://ssulsdays-cyber.github.io/ai-trends-live/"


def borrow(items, caches):
    """개인용: 내 공개 사이트(GitHub에서 번역)에 이미 있는 번역을 가져와 캐시에 채움."""
    if os.environ.get("NO_BODY"):  # 공개판 빌드에서는 하지 않음
        return 0
    base = PUBLIC_SITE + ("" if OUT == Path(__file__).parent else OUT.name + "/")
    try:
        theirs = {i["url"]: i for i in json.loads(get(base + "data.json"))["items"]}
    except Exception:
        return 0
    got = 0
    for l, c in caches.items():
        need = [i for i in items if i.get("lang", "en") != l and i["url"] in theirs
                and (i["title"][:500] not in c or i["summary"][:500] not in c)]
        if not need:
            continue
        try:
            pack = json.loads(get(base + f"data.{l}.json"))
        except Exception:
            continue
        for i in need:
            t, old = pack.get(i["url"], {}), theirs[i["url"]]
            if t.get("t") and old["title"] == i["title"] and i["title"][:500] not in c:
                c[i["title"][:500]] = t["t"]; got += 1
            head = old["summary"].rstrip("…")  # 공개판 요약은 짧게 잘려 있을 수 있음
            if t.get("s") and head and i["summary"].startswith(head) and i["summary"][:500] not in c:
                c[i["summary"][:500]] = t["s"]; got += 1
    return got


def build_langs(items, bodies=True):
    """제목·요약·본문을 언어별로 번역해 data.<lang>.json 으로 저장 (캐시 재사용, 시간 예산 내에서만)."""
    t0 = time.time()
    caches = {l: (json.loads((OUT / f"tr_{l}.json").read_text(encoding="utf-8")) if (OUT / f"tr_{l}.json").exists() else {})
              for l in LANGS}

    def texts(it):
        short = [it["title"][:500]]
        if it["summary"] and not it["summary"].startswith("HN "):
            short.append(it["summary"][:500])
        long_ = [p[:900] for p in it.get("body", [])] if bodies else []
        return short, long_

    live = set()
    parts = {}  # (원문 언어, 0=제목·요약 / 1=본문) -> 문장 (새 글부터)
    for sl in ("en", "ko"):
        for part in (0, 1):
            parts[sl, part] = list(dict.fromkeys(t for it in items if it.get("lang", "en") == sl for t in texts(it)[part] if t))
            live.update(parts[sl, part])

    # 우선순위: 한국어 제목·요약 → 영어 제목·요약 → 한국어 본문 → 나머지 언어 제목·요약
    plan = [("ko", "en", 0), ("en", "ko", 0), ("ko", "en", 1)]
    plan += [(l, sl, 0) for l in LANGS if l not in ("ko", "en") for sl in ("en", "ko")]
    got = borrow(items, caches)
    if got:
        print(f"공개 사이트에서 번역 {got}건 가져옴")
    jobs = [(l, sl, t) for l, sl, part in plan for t in parts[sl, part] if t not in caches[l]]
    todo, done = len(jobs), 0

    state = cooldown()
    i = sent = 0
    while i < len(jobs) and sent < MAX_REQ and not LIMITED and time.time() >= state["until"] and time.time() - t0 < BUDGET:
        l, sl, _ = jobs[i]
        batch, size = [], 0
        while i < len(jobs) and jobs[i][:2] == (l, sl) and len(batch) < 30 and size + len(jobs[i][2]) < 3500:
            batch.append(jobs[i][2]); size += len(jobs[i][2]); i += 1
        if not batch:  # 한 문장이 너무 김
            i += 1; continue
        if sent:
            time.sleep(GAP)
        sent += 1
        try:
            res = translate_batch(batch, LANGS[l], sl)
        except RateLimited:
            LIMITED.append(l)
            wait = set_cooldown(state["fails"] + 1)
            print(f"번역 서버 제한(429) - {wait // 60}분 쉬고 이어서"); break
        except Exception:
            res = None
        if res:
            if state["fails"]:
                set_cooldown(0); state = {"until": 0, "fails": 0}
            for t, tr in zip(batch, res):
                if tr:
                    caches[l][t] = tr; done += 1

    for l in LANGS:
        c = caches[l]
        out = {}
        for it in items:
            if it.get("lang", "en") == l:
                continue
            e = {}
            if it["title"][:500] in c:
                e["t"] = c[it["title"][:500]]
            if it["summary"][:500] in c and not it["summary"].startswith("HN "):
                e["s"] = c[it["summary"][:500]]
            if bodies and any(p[:900] in c for p in it.get("body", [])):
                e["b"] = [c.get(p[:900], p) for p in it["body"]]
            if e:
                out[it["url"]] = e
        (OUT / f"data.{l}.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        (OUT / f"tr_{l}.json").write_text(json.dumps({k: v for k, v in c.items() if k in live}, ensure_ascii=False), encoding="utf-8")
    return todo, done


from html.parser import HTMLParser

BODY_FILE = OUT / "content_full.json"
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
              "Accept-Language": "en-US,en;q=0.9"}
JUNK = re.compile(r"cookie|subscribe|sign up|newsletter|all rights reserved|©|privacy policy|read more|share this|follow us|무단\s*전재|재배포\s*금지|저작권자|구독신청", re.I)
CHUNK = 900  # 번역 한 단위 길이. 본문 자체는 자르지 않음


ARCH = OUT / "archive.json"

class _Text(HTMLParser):
    SKIP = {"script", "style", "nav", "footer", "header", "aside", "form", "noscript", "svg", "button"}

    def __init__(self):
        super().__init__()
        self.skip = 0; self.art = 0; self.in_p = False; self.buf = []; self.art_p = []; self.all_p = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("article", "main"):
            self.art += 1
        elif tag == "p" and not self.skip:
            self.in_p = True; self.buf = []

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in ("article", "main") and self.art:
            self.art -= 1
        elif tag == "p" and self.in_p:
            self.in_p = False
            t = re.sub(r"\s+", " ", "".join(self.buf)).strip()
            if len(t) >= (30 if re.search("[가-힣]", t) else 60) and not JUNK.search(t):
                (self.art_p if self.art else self.all_p).append(t)

    def handle_data(self, d):
        if self.in_p:
            self.buf.append(d)


def fetch_body(url):
    req = urllib.request.Request(url, headers=BROWSER_UA)
    with urllib.request.urlopen(req, timeout=12) as r:
        raw = r.read()
        enc = r.headers.get_content_charset() or "utf-8"
    if raw[:2] == bytes([0x1f, 0x8b]):
        raw = gzip.decompress(raw)
    p = _Text()
    p.feed(raw.decode(enc, "ignore"))
    paras = p.art_p if len(p.art_p) >= 2 else p.art_p + p.all_p
    out = []
    for t in dict.fromkeys(paras):
        while len(t) > CHUNK:  # 긴 문단은 문장/단어 경계에서 나눔
            cut = t.rfind(". ", 0, CHUNK) + 1 or t.rfind(" ", 0, CHUNK) or CHUNK
            if cut <= 0:
                cut = CHUNK
            out.append(t[:cut].strip()); t = t[cut:].strip()
        if t:
            out.append(t)
    return out


META = re.compile(r"<meta\b[^>]*>", re.I)


def fetch_image(url):
    """기사의 대표 사진 주소(og:image). 없으면 빈 문자열."""
    req = urllib.request.Request(url, headers=BROWSER_UA)
    with urllib.request.urlopen(req, timeout=12) as r:
        raw = r.read(600_000)
    if raw[:2] == bytes([0x1f, 0x8b]):
        raw = gzip.decompress(raw)
    for tag in META.findall(raw.decode("utf-8", "ignore")):
        if re.search(r"""(property|name)\s*=\s*["']?(og:image|twitter:image)(:src|:url)?["'\s/>]""", tag, re.I):
            m = re.search(r"""content\s*=\s*["']([^"']+)""", tag, re.I)
            if m:
                src = urllib.parse.urljoin(url, html.unescape(m.group(1).strip()))
                if src.startswith("http") and not re.search(r"logo|default|placeholder|noimage|no_image", src, re.I):
                    return src
    return ""


def add_images(items):
    """개인용 잡지에 쓸 사진 주소를 붙임 (사진 파일은 저장하지 않음)."""
    path = BODY_FILE.with_name("images.json")
    cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    todo = [i["url"] for i in items if i["url"] not in cache and "news.ycombinator.com" not in i["url"]]

    def one(u):
        try:
            return u, fetch_image(u)
        except Exception:
            return u, ""
    with ThreadPoolExecutor(12) as ex:
        cache.update(ex.map(one, todo))
    uses = {}
    for v in cache.values():
        uses[v] = uses.get(v, 0) + 1
    for i in items:
        v = cache.get(i["url"])
        if v and uses[v] <= 3:  # 여러 기사가 같이 쓰는 사진은 매체 기본 이미지
            i["img"] = v
        else:
            i.pop("img", None)
    path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


def add_bodies(items):
    add_images(items)
    cache = json.loads(BODY_FILE.read_text(encoding="utf-8")) if BODY_FILE.exists() else {}
    todo = [i for i in items if i["source"] != "HF Papers" and i["url"] not in cache
            and "news.ycombinator.com" not in i["url"]]

    def one(i):
        try:
            return i["url"], fetch_body(i["url"])
        except Exception:
            return i["url"], []
    with ThreadPoolExecutor(12) as ex:
        for u, b in ex.map(one, todo):
            cache[u] = b
    for i in items:
        if i["source"] == "HF Papers":
            cache[i["url"]] = [i["summary"]]
    for i in items:
        b = cache.get(i["url"], [])
        if b and sum(map(len, b)) > len(i["summary"]) + 40:
            i["body"] = b
    BODY_FILE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return len(todo), sum("body" in i for i in items)




STOP = set("a an the and or but if of to in on for with at by from as is are was were be been it its this that these those we our you your they their he she his her i not no can will would could should may might more most also than then so such into about over after before up out new use used using via have has had do does".split())


def make_summary(paras, max_chars=480, n=3):
    """봇이 만드는 추출 요약: 기사에서 핵심 문장 몇 개만 골라 짧게 (AI 호출 없음)."""
    text = " ".join(paras)
    sents = [s.strip() for s in re.split(r'(?<=[.!?])\s+(?=[A-Z0-9"\u201c])', text) if 50 <= len(s.strip()) <= 320]
    if not sents:
        return ""
    freq = {}
    for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", text.lower()):
        if w not in STOP:
            freq[w] = freq.get(w, 0) + 1
    def score(i, s):
        ws = [w for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", s.lower()) if w not in STOP]
        return (sum(freq.get(w, 0) for w in ws) / (len(ws) ** 0.5 + 1)) * (1.6 if i == 0 else 1.0)
    top = sorted(range(len(sents)), key=lambda i: -score(i, sents[i]))[:n]
    out, total = [], 0
    for i in sorted(top):
        if total + len(sents[i]) > max_chars and out:
            break
        out.append(sents[i]); total += len(sents[i]) + 1
    return " ".join(out)


def add_summaries(items):
    """새 글만 본문을 읽어 요약 생성 (보관소에 저장된 요약은 재사용). 본문 자체는 게시하지 않음."""
    old = json.loads(ARCH.read_text(encoding="utf-8")) if ARCH.exists() else []
    known = {i["url"]: i["xsum"] for i in old if i.get("xsum")}
    todo = []
    for i in items:
        if i["url"] in known:
            i["xsum"] = known[i["url"]]; i["summary"] = i["xsum"]
        elif i["source"] != "HF Papers" and i.get("lang") != "ko" and "news.ycombinator.com" not in i["url"] and "xsum" not in i:
            todo.append(i)

    def one(i):
        try:
            return i, make_summary(fetch_body(i["url"]))
        except Exception:
            return i, ""
    with ThreadPoolExecutor(12) as ex:
        for i, s in ex.map(one, todo):
            if s:
                i["xsum"] = s; i["summary"] = s
    return len(todo), sum(1 for i in items if i.get("xsum"))


def merge_archive(fresh):
    """지금까지 수집한 모든 글을 영구 보관 (URL 기준 병합, 삭제 없음)."""
    old = json.loads(ARCH.read_text(encoding="utf-8")) if ARCH.exists() else []
    by = {i["url"]: i for i in old}
    for i in fresh:
        by[i["url"]] = {**by.get(i["url"], {}), **i}
    allitems = sorted(by.values(), key=lambda x: x["date"], reverse=True)
    ARCH.write_text(json.dumps(allitems, ensure_ascii=False), encoding="utf-8")
    return allitems


def dedupe(items):
    seen, uniq = set(), []
    for it in sorted(items, key=lambda x: (x["date"], x["score"]), reverse=True):
        # 한국 매체는 글 번호가 ?idxno= 같은 쿼리에 있으므로 추적용 값만 제거
        key = re.sub(r"\W+", "", re.sub(r"[?&](utm_\w+|at_\w+|ref|source|fbclid)=[^&#]*", "", it["url"])).lower()
        tkey = re.sub(r"\W+", "", it["title"]).lower()[:60]
        if key in seen or tkey in seen:
            continue
        seen.add(key); seen.add(tkey)
        uniq.append(it)
    return uniq


def main():
    LIMITED.clear()
    jobs = [("rss:" + n, fetch_rss, (n, u)) for n, u in RSS]
    jobs += [("rss:" + n, fetch_rss, (n, u, "ko", 50)) for n, u in KR_RSS]
    jobs += [(f"anthropic:{p}", fetch_anthropic, (p,)) for p in ANTHROPIC_PAGES]
    jobs += [(f"hn:{c}:{q}", fetch_hn, (c, q)) for c, qs in HN_QUERIES.items() for q in qs]
    jobs += [("papers", fetch_papers, ())]
    items, status = [], {}

    def run(j):
        name, fn, a = j
        try:
            return name, fn(*a), None
        except Exception as e:
            return name, [], str(e)[:100]

    with ThreadPoolExecutor(12) as ex:
        for name, res, err in ex.map(run, jobs):
            status[name] = err or f"ok({len(res)})"
            items += res

    before = len(items)
    items = [i for i in items if is_ai(i)]
    print(f"AI 무관 {before - len(items)}건 제외")
    uniq = dedupe(items)
    cutoff = time.time() - 14 * 86400
    fresh_all = uniq
    uniq = [i for i in uniq if parse_date(i["date"]).timestamp() > cutoff][:900]

    ns, oks = add_summaries(uniq)
    print(f"요약 신규 {ns}건 시도, 요약 있는 글 {oks}건")
    n, ok = (0, 0) if os.environ.get("NO_BODY") else add_bodies(uniq)
    print(f"본문 신규 {n}건 시도, 본문 있는 글 {ok}건")
    allitems = merge_archive(fresh_all)
    print(f"보관소 총 {len(allitems)}건")
    todo, done = build_langs(allitems)
    print(f"번역 대기 {todo}건 중 {done}건 완료 (남은 건 다음 주기에 이어서)")
    data = {"updated": datetime.now(timezone.utc).isoformat(), "cats": list(CATS), "items": uniq, "archive": len(allitems), "status": status}
    (OUT / "data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (OUT / "data.js").write_text("window.AI_DATA=" + json.dumps(data, ensure_ascii=False) + ";", encoding="utf-8")
    ok = sum(1 for v in status.values() if v.startswith("ok"))
    print(f"{len(uniq)}건 저장, 소스 {ok}/{len(status)} 성공")
    for k, v in status.items():
        if not v.startswith("ok"):
            print("  실패:", k, v)


if __name__ == "__main__":
    main()
