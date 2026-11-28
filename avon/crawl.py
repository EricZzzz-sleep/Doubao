"""Snapshot the company website into data/website/ so its claims can be checked like any other document.

  python -m avon.crawl  [https://avonbrook.fabieworks.com/]

Stays on the same host, saves raw HTML, max 50 pages. Then rebuild: python -m avon.pipeline
"""
import re
import sys
import urllib.parse
import urllib.request

from .config import WEBSITE_DIR


def crawl(start="https://avonbrook.fabieworks.com/", limit=50):
    host = urllib.parse.urlparse(start).netloc
    seen, queue = set(), [start]
    WEBSITE_DIR.mkdir(parents=True, exist_ok=True)
    while queue and len(seen) < limit:
        url = queue.pop(0).split("#")[0]
        if url in seen:
            continue
        seen.add(url)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "avon-crawler"}),
                                        timeout=15) as r:
                if "html" not in r.headers.get("Content-Type", ""):
                    continue
                html = r.read().decode("utf-8", "ignore")
        except Exception as e:  # keep going
            print("skip", url, e)
            continue
        name = urllib.parse.urlparse(url).path.strip("/").replace("/", "_") or "index.html"
        if not name.endswith(".html"):
            name += ".html"
        (WEBSITE_DIR / name).write_text(html)
        print("saved", name)
        for href in re.findall(r'href="([^"]+)"', html):
            nxt = urllib.parse.urljoin(url, href)
            if urllib.parse.urlparse(nxt).netloc == host and nxt not in seen:
                queue.append(nxt)


if __name__ == "__main__":
    crawl(*sys.argv[1:2])
