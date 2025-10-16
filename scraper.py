import os
import csv
import time
import random
import hashlib
import asyncio
from datetime import datetime
from urllib.parse import quote_plus, urlparse, urlunparse, parse_qs, urlencode
import re
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from crawl4ai import AsyncWebCrawler

# ---------------- Utility Functions ----------------

def normalize_url(url):
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    sorted_query = urlencode(sorted(query.items()))
    return urlunparse((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        parsed.path.rstrip('/'),
        '',  # params
        sorted_query,
        ''   # fragment
    ))

def generate_unique_id(url):
    return hashlib.md5(url.encode()).hexdigest()

def sanitize_folder_name(query):
    return re.sub(r'[^a-zA-Z0-9_-]', '_', query).lower()

def save_to_csv(results, filename=None):
    if not filename:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"google_results_{ts}.csv"

    os.makedirs("exports", exist_ok=True)
    path = os.path.join("exports", filename)
    seen = set()

    with open(path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(["Query", "Title", "URL", "Snippet", "Unique ID"])
        for query, item in results:
            norm_url = normalize_url(item['url'])
            if norm_url not in seen:
                seen.add(norm_url)
                writer.writerow([query, item['title'], item['url'], item['snippet'], item['unique_id']])
    print(f"✅ CSV saved: {path}")

def is_captcha_page(html_text):
    lower = html_text.lower()
    signatures = [
        "our systems have detected unusual traffic",
        "please show you're not a robot",
        "recaptcha",
        "i'm not a robot",
        "please verify you're a human",
        "/sorry/index"
    ]
    return any(s in lower for s in signatures)

# ---------------- Rate limiter & concurrency ----------------

import time as _time
from urllib.parse import urlparse as _urlparse

class DomainRateLimiter:
    def __init__(self, min_interval=1.5):
        self.min_interval = min_interval
        self._last_access = {} 

    async def wait(self, url):
        domain = _urlparse(url).netloc
        now = _time.monotonic()
        last = self._last_access.get(domain, 0)
        elapsed = now - last
        wait_for = self.min_interval - elapsed
        if wait_for > 0:
            jitter = random.uniform(0, 0.5)
            await asyncio.sleep(wait_for + jitter)
        self._last_access[domain] = _time.monotonic()

MAX_CONCURRENT_REQUESTS = 5
semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
domain_limiter = DomainRateLimiter(min_interval=1.5)

# ---------------- Selenium driver creation ----------------

def create_selenium_driver(headless=True):
    opts = Options()
    if headless:
        opts.add_argument("--headless=new")  
    opts.add_argument("--disable-gpu")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--window-size=1920,1080")
    opts.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36")
    driver = webdriver.Chrome(options=opts)
    return driver

def parse_search_results_from_driver(driver, seen_urls):

    items = []
    containers = driver.find_elements(By.CSS_SELECTOR, "div.tF2Cxc, div.g")
    if not containers:
        containers = driver.find_elements(By.CSS_SELECTOR, "div.g")

    for c in containers:
        try:
            h3 = c.find_elements(By.TAG_NAME, "h3")
            if not h3:
                continue
            title = h3[0].text.strip()
            a = c.find_elements(By.CSS_SELECTOR, "a")
            link = a[0].get_attribute("href") if a else ""
            snippet = ""
            snippet_el = None
            for cls in (".VwiC3b", ".IsZvec", ".lyLwlc"):
                els = c.find_elements(By.CSS_SELECTOR, cls)
                if els:
                    snippet_el = els[0]
                    break
            if snippet_el:
                snippet = snippet_el.text.strip()
            if not snippet:
                p = c.find_elements(By.TAG_NAME, "p")
                if p:
                    snippet = p[0].text.strip()

            if not link or not title:
                continue

            norm = normalize_url(link)
            if norm in seen_urls:
                continue
            seen_urls.add(norm)

            items.append((title, link, snippet))
        except Exception:
            continue

    return items

def scrape_search_results_with_selenium(query, page_number=1, seen_urls=None, headless=True):
   
    if seen_urls is None:
        seen_urls = set()

    start = (page_number - 1) * 10
    url = f"https://www.google.com/search?q={quote_plus(query)}&start={start}"
   
    driver = create_selenium_driver(headless=headless)
    try:
        driver.get(url)
        time.sleep(random.uniform(2.0, 4.0))

        page_source = driver.page_source
        if is_captcha_page(page_source):
            print("⚠️ CAPTCHA or block detected on search page.")
            #if headless:
            print("Opening visible browser for manual solve. Please solve the CAPTCHA in the opened window.")
            driver.quit()
            driver = create_selenium_driver(headless=False)
            driver.get(url)                
            #input("After you've solved the CAPTCHA in the browser, press Enter here to continue...")
            time.sleep(30)
            page_source = driver.page_source
            if is_captcha_page(page_source):
                print("Still appears blocked after manual solve. Aborting this page.")
                return []
           # else:
                #input("Please solve the CAPTCHA in the opened browser window, then press Enter here to continue...")
               ## page_source = driver.page_source
                #if is_captcha_page(page_source):
                 #   print("Still appears blocked after manual solve. Aborting this page.")
                #    return []      
        parsed = parse_search_results_from_driver(driver, seen_urls)
        out = []
        for title, link, snippet in parsed:
            uid = generate_unique_id(normalize_url(link))
            out.append((query, {"title": title, "url": link, "snippet": snippet, "unique_id": uid}))
        return out

    except Exception as e:
        print(f"❌ Selenium scraping error: {e}")
        return []

    finally:
        try:
            driver.quit()
        except Exception:
            pass

# orchestrator 

async def scrape_search_results(query, page_number=1, seen_urls=None, headless=True):
    return await asyncio.to_thread(scrape_search_results_with_selenium, query, page_number, seen_urls or set(), headless)

async def scrape_full_page(url, unique_id, query, max_retries=1):
    crawler = AsyncWebCrawler()
    for attempt in range(1,max_retries+1):
        try:
            async with semaphore:
                await domain_limiter.wait(url)
                await asyncio.sleep(random.uniform(0.8, 1.8))

                print(f"🌍 Crawling full page: {url} (Try {attempt})")
                response = await crawler.arun(url, wait_until="domcontentloaded", timeout=60000)
                html = getattr(response, "markdown", None) or getattr(response, "text", None) or ""
                
                query_folder = sanitize_folder_name(query)
                os.makedirs(f"scraped_pages/{query_folder}", exist_ok=True)
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                filename = f"{unique_id}_{timestamp}.md"
                path = os.path.join("scraped_pages", query_folder, filename)
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(html)
                print(f"✅ Full page saved: {path}")
                return
        except Exception as e:
            print(f"❌ Error crawling {url}: {e}")
            await asyncio.sleep(5 * attempt)
    print(f"⚠️ Failed to fetch full page after {max_retries} attempts: {url}")

async def scrape_multiple_queries(queries, pages_per_query=10, headless=True):
    all_results = []
    for query in queries:
        seen_urls = set()
        for page in range(1, pages_per_query + 1):
            await domain_limiter.wait("https://www.google.com")  
            await asyncio.sleep(random.uniform(1.5, 3.0))      
            print(f"➤ Query '{query}', page {page}")

            results = await scrape_search_results(query, page, seen_urls=seen_urls, headless=headless)
            if not results:
                print("No results found or blocked on this page. Stopping page loop for this query.")
                break
            all_results.extend(results)
            await asyncio.sleep(random.uniform(1.5, 2.5)) 

        await asyncio.sleep(random.uniform(3.0, 5.0))  

    print(f"📊 Total search results collected: {len(all_results)}")
    save_to_csv(all_results)

    tasks = []
    for query, item in all_results:
        tasks.append(scrape_full_page(item["url"], item["unique_id"], query))

    if tasks:
        await asyncio.gather(*tasks)

#if __name__ == "__main__":
#    queries = [
#        "schools in bangalore"
 #   ]
    # Run the asyncio main loop
  #  asyncio.run(scrape_multiple_queries(queries, pages_per_query=1, headless=True))