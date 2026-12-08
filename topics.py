"""정치·과학·경제 수집기. fetch_news 의 기능을 주제별 폴더(politics/ science/ economy/)에 적용한다."""
import json, os, random, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import fetch_news as f

BASE = Path(__file__).parent
DAYS, CAP = 3, 700  # 화면에 두는 기간·개수 (보관소에는 전부 남음)

# (이름, 주소, 언어) - 한국 매체를 더 많이, 정치는 성향이 다른 매체를 함께 넣음
TOPICS = {
    "politics": [
        ("연합뉴스", "https://www.yna.co.kr/rss/politics.xml", "ko"),
        ("SBS", "https://news.sbs.co.kr/news/SectionRssFeed.do?sectionId=01", "ko"),
        ("조선일보", "https://www.chosun.com/arc/outboundfeeds/rss/category/politics/?outputType=xml", "ko"),
        ("동아일보", "https://rss.donga.com/politics.xml", "ko"),
        ("한겨레", "https://www.hani.co.kr/rss/politics/", "ko"),
        ("경향신문", "https://www.khan.co.kr/rss/rssdata/politic_news.xml", "ko"),
        ("BBC", "https://feeds.bbci.co.uk/news/politics/rss.xml", "en"),
        ("BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml", "en"),
        ("NPR", "https://feeds.npr.org/1014/rss.xml", "en"),
        ("The Guardian", "https://www.theguardian.com/politics/rss", "en"),
    ],
    "science": [
        ("대덕넷", "https://www.hellodd.com/rss/allArticle.xml", "ko"),
        ("전자신문 과학", "https://rss.etnews.com/20.xml", "ko"),
        ("동아일보 과학", "https://rss.donga.com/science.xml", "ko"),
        ("한겨레 과학", "https://www.hani.co.kr/rss/science/", "ko"),
        ("경향신문 과학", "https://www.khan.co.kr/rss/rssdata/science_news.xml", "ko"),
        ("ScienceDaily", "https://www.sciencedaily.com/rss/top/science.xml", "en"),
        ("BBC Science", "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "en"),
        ("NASA", "https://www.nasa.gov/feed/", "en"),
    ],
    "economy": [
        ("연합뉴스", "https://www.yna.co.kr/rss/economy.xml", "ko"),
        ("매일경제", "https://www.mk.co.kr/rss/30100041/", "ko"),
        ("한국경제", "https://www.hankyung.com/feed/economy", "ko"),
        ("동아일보", "https://rss.donga.com/economy.xml", "ko"),
        ("조선일보", "https://www.chosun.com/arc/outboundfeeds/rss/category/economy/?outputType=xml", "ko"),
        ("SBS", "https://news.sbs.co.kr/news/SectionRssFeed.do?sectionId=02", "ko"),
        ("한겨레", "https://www.hani.co.kr/rss/economy/", "ko"),
        ("경향신문", "https://www.khan.co.kr/rss/rssdata/economy_news.xml", "ko"),
        ("BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml", "en"),
        ("NPR", "https://feeds.npr.org/1006/rss.xml", "en"),
        ("CNBC", "https://www.cnbc.com/id/20910258/device/rss/rss.html", "en"),
    ],
}


def run_topic(topic, feeds):
    f.OUT = BASE / topic
    f.OUT.mkdir(exist_ok=True)
    f.ARCH, f.BODY_FILE = f.OUT / "archive.json", f.OUT / "content_full.json"
    public = bool(os.environ.get("NO_BODY"))
    status, items = {}, []

    def run(feed):
        name, url, lang = feed
        try:
            return name, f.fetch_rss(name, url, lang, 50), None
        except Exception as e:
            return name, [], str(e)[:100]

    with ThreadPoolExecutor(12) as ex:
        for name, res, err in ex.map(run, feeds):
            status[name] = err or f"ok({len(res)})"
            items += res
    for i in items:
        i["cat"] = "kr" if i["lang"] == "ko" else "world"
        if public:  # 공개판은 언론사 글을 아주 짧게만
            i["summary"] = f.clean(i["summary"], 140)

    uniq = f.dedupe(items)
    cutoff = time.time() - DAYS * 86400
    recent = [i for i in uniq if f.parse_date(i["date"]).timestamp() > cutoff]
    # 이전 주기에 받았지만 피드에서 밀려난 글도 기간 안이면 화면에 유지
    old = json.loads(f.ARCH.read_text(encoding="utf-8")) if f.ARCH.exists() else []
    have = {i["url"] for i in recent}
    recent += [i for i in old if i["url"] not in have and f.parse_date(i["date"]).timestamp() > cutoff]
    recent = f.dedupe(recent)[:CAP]
    if not public:
        f.add_bodies(recent)
    allitems = f.merge_archive(uniq + recent)
    todo, done = f.build_langs(recent, bodies=False)
    data = {"updated": datetime.now(timezone.utc).isoformat(), "cats": ["kr", "world"], "items": recent,
            "archive": len(allitems), "status": status}
    (f.OUT / "data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    kr = sum(i["cat"] == "kr" for i in recent)
    print(f"[{topic}] {len(recent)}건 (국내 {kr}), 보관 {len(allitems)}, 번역 {done}/{todo}")
    for k, v in status.items():
        if v.startswith("ok(0") or not v.startswith("ok"):
            print("  실패:", k, v)


def main():
    saved = f.OUT, f.ARCH, f.BODY_FILE, f.BUDGET
    f.BUDGET = 90
    try:
        for topic, feeds in random.sample(list(TOPICS.items()), len(TOPICS)):  # 번역 차례가 고루 가게
            try:
                run_topic(topic, feeds)
            except Exception as e:
                print(f"[{topic}] 갱신 실패:", e)
    finally:
        f.OUT, f.ARCH, f.BODY_FILE, f.BUDGET = saved


if __name__ == "__main__":
    main()
