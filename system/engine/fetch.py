#!/usr/bin/env python3
"""Collects headlines, summaries, the economic calendar and four market indexes, and writes ../data/*.json for index.html.

Every source is fetched at the same time. If one fails, its last good copy
from cache.json is used and the page says which source was not refreshed.
Summaries are the outlet's own words: from its feed, or from the article page
when the feed has none. Nothing here is written by AI.
"""
import gzip, html, json, os, re, time
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, '..', 'data')
CACHE = os.path.join(HERE, 'cache.json')
NOW = int(time.time())
TIMEOUT = 8
PER_OUTLET = 30
SUMMARY = 480  # characters


def gnews(q, edition='&hl=en-US&gl=US&ceid=US:en'):
    return 'https://news.google.com/rss/search?q=' + quote(q) + edition


# outlet (same names as LOGO in index.html), feed or news sitemap, oldest headline to keep in hours
FEEDS = [
    ('THE STANDARD', 'https://thestandard.co/feed/', 36),
    # Its own feed refuses requests from GitHub.
    ('ไทยรัฐ', gnews('site:thairath.co.th/news when:1d', '&hl=th&gl=TH&ceid=TH:th'), 36),
    ('มติชน', 'https://www.matichon.co.th/feed', 36),
    ('ข่าวสด', 'https://www.khaosod.co.th/feed', 36),
    ('Thai PBS', 'https://www.thaipbs.or.th/sitemap/sitemap_news.xml', 36),
    ('BBC ไทย', 'https://feeds.bbci.co.uk/thai/rss.xml', 96),
    ('กรุงเทพธุรกิจ', 'https://www.bangkokbiznews.com/sitemap/latest', 36),
    ('ฐานเศรษฐกิจ', 'https://www.thansettakij.com/sitemap/latest', 36),
    ('ประชาชาติธุรกิจ', 'https://www.prachachat.net/feed', 96),
    ('ประชาชาติธุรกิจ', 'https://www.prachachat.net/politics/feed', 96),
    ('ข่าวหุ้น', 'https://www.kaohoon.com/feed', 72),
    ('The Nation', 'https://www.nationthailand.com/sitemap/latest', 36),
    ('Reuters', gnews('site:reuters.com/world when:1d'), 36),
    ('Reuters', gnews('site:reuters.com/business OR site:reuters.com/markets when:1d'), 36),
    ('BBC', 'https://feeds.bbci.co.uk/news/world/rss.xml', 36),
    ('New York Times', 'https://rss.nytimes.com/services/xml/rss/nyt/World.xml', 36),
    ('Guardian', 'https://www.theguardian.com/world/rss', 36),
    ('Al Jazeera', 'https://www.aljazeera.com/xml/rss/all.xml', 36),
    ('Nikkei Asia', 'https://asia.nikkei.com/rss/feed/nar', 48),
    ('Bloomberg', 'https://feeds.bloomberg.com/markets/news.rss', 48),
    ('Bloomberg', 'https://feeds.bloomberg.com/economics/news.rss', 48),
    ('FT', 'https://www.ft.com/news-feed?format=rss', 48),
    ('FT', 'https://www.ft.com/markets?format=rss', 48),
    ('WSJ', 'https://feeds.content.dowjones.io/public/rss/RSSWorldNews', 48),
    ('WSJ', 'https://feeds.content.dowjones.io/public/rss/RSSMarketsMain', 48),
    ('CNBC', 'https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114', 48),
    ('TechCrunch', gnews('site:techcrunch.com when:3d'), 72),
    ('Politico', 'https://rss.politico.com/politics-news.xml', 24 * 7),
    ('Politico', 'https://rss.politico.com/congress.xml', 24 * 7),
    ('Politico', 'https://rss.politico.com/defense.xml', 24 * 7),
    ('Economist', 'https://www.economist.com/latest/rss.xml', 24 * 7),
]

QUOTES = [('.SETI', 'SET'), ('.SPX', 'S&P 500'), ('.N225', 'Nikkei 225'), ('.HSI', 'Hang Seng')]
QUOTE_URL = ('https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?symbols='
             + quote('|'.join(s for s, _ in QUOTES), safe='')
             + '&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json')


class Redirect(HTTPRedirectHandler):
    """The Python that comes with macOS does not follow 308 redirects by itself."""
    http_error_308 = HTTPRedirectHandler.http_error_301

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, 301 if code == 308 else code, msg, headers, newurl)


OPENER = build_opener(Redirect)


def get(url, seen=None):
    """The compressed page. With seen, a feed that has not changed since last time returns None."""
    headers = {'User-Agent': 'Mozilla/5.0', 'Accept-Encoding': 'gzip'}
    if seen:
        headers.update({k: v for k, v in seen.items() if v})
    try:
        with OPENER.open(Request(url, headers=headers), timeout=TIMEOUT) as r:
            body = r.read()
            if seen is not None:
                seen.clear()
                seen.update({'If-None-Match': r.headers.get('ETag'), 'If-Modified-Since': r.headers.get('Last-Modified')})
    except HTTPError as e:
        if e.code == 304 and seen:
            return None
        raise
    return gzip.decompress(body) if body[:2] == b'\x1f\x8b' else body


def clean(s):
    """Plain text on one line. Feeds escape their HTML once or twice."""
    s = re.sub(r'<(script|style|figcaption)\b.*?</\1>', ' ', html.unescape(s or ''), flags=re.S)
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', s)).split())


def shorten(s):
    if len(s) <= SUMMARY:
        return s
    cut = s[:SUMMARY]
    # Thai has no full stops, so end at the last space.
    end = max(cut.rfind('. ') + 1, cut.rfind('? ') + 1)
    return cut[:end] if end > SUMMARY // 2 else cut.rsplit(' ', 1)[0].rstrip(' ,;:') + ' …'


def summary(desc, body, title):
    """The feed's description, or the article's opening when the description is only a stub."""
    d = re.sub(r'\s*The post .{0,400} (appeared )?first (appeared )?on .*$', '', clean(desc))
    stub = d.endswith(('[…]', '[...]', '[&#8230;]'))
    d = re.sub(r'\s*\[(…|\.\.\.)\]$', ' …', d)
    if body and (stub or len(d) < 60):
        paras = [clean(p) for p in re.findall(r'<p\b[^>]*>(.*?)</p>', body, re.S)]
        paras = [p for p in paras if len(p) > 60 and p != title]
        if paras:
            d = ' '.join(paras[:4])
    d = re.sub(r'\s*(อ่านข่าวต้นฉบับ|Get our breaking news email).*$', '', d)
    if d.startswith(title):
        d = d[len(title):].strip(' -–:|')
    return shorten(d) if len(d.strip(' …')) > 20 else ''


def read_feed(source, url, seen, last):
    body = get(url, seen)
    if body is None:
        return last
    out = []
    for item in ET.fromstring(body).iter():
        kind = item.tag.split('}')[-1]
        if kind not in ('item', 'url'):
            continue
        f = {}
        for c in item.iter():  # sitemaps nest the title and date
            f.setdefault(c.tag.split('}')[-1], (c.text or '').strip())
        title = clean(f.get('title'))
        if url.startswith('https://news.google.com/'):
            title = title.rsplit(' - ', 1)[0]
            # Thai is written without spaces, so its words cannot be counted.
            if '|' in title or (len(title.split()) < 4 and not THAI.search(title)):
                continue  # archive and author pages, not stories
            f['description'] = ''  # only repeats the headline
        link = f.get('link') or f.get('loc') or ''
        if not title or not re.match(r'https?://', link):
            continue
        n = {'s': source, 'h': title, 'u': link, 'd': summary(f.get('description'), f.get('encoded'), title)}
        # The outlet's own sections: from the link, without the article's name, then its tags.
        n['l'] = [x for x in urlparse(link).path.split('/')[1:-1] if not x.isdigit()][:2]
        n['l'] += [c.text.strip() for c in item if c.tag.split('}')[-1] == 'category' and c.text][:6]
        if re.search(r'ft\.com/markets|RSSMarketsMain|bloomberg\.com/markets', url):
            n['l'].append('feed: markets')
        if url.startswith('https://news.google.com/'):
            # Thai headlines are sorted by their words.
            n['l'] = [] if source in THAI_OUTLETS else ['tech' if source == 'TechCrunch' else 'business' if 'business' in url else 'world']
        try:
            if kind == 'url':
                # %z in this Python needs +0700, not +07:00
                when = datetime.strptime(re.sub(r':(\d\d)$', r'\1', f['publication_date']), '%Y-%m-%dT%H:%M:%S%z')
            else:
                when = parsedate_to_datetime(f['pubDate'])
            n['t'] = min(int(when.timestamp()), NOW)
        except (KeyError, TypeError, ValueError):
            pass  # this outlet gives no time, so the page shows none
        out.append(n)
    if not out:
        raise ValueError('empty feed')
    return out


def read_description(url):
    """Reads an article page only as far as its description, which sits near the top."""
    page = b''
    with OPENER.open(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=TIMEOUT) as r:
        while len(page) < 400_000:
            chunk = r.read(16384)
            page += chunk
            text = page.decode('utf-8', 'replace')
            for tag in re.findall(r'<meta\b[^>]*>', text):
                if re.search(r'''(property|name)=["']og:description["']''', tag):
                    m = re.search(r'''content=(["'])(.*?)\1''', tag, re.S)
                    if m and m.group(2).strip():
                        return shorten(clean(m.group(2)))
            if not chunk or '</head>' in text:
                break
    return ''


def read_quotes():
    rows = json.loads(get(QUOTE_URL))['FormattedQuoteResult']['FormattedQuote']
    rows = {r['symbol']: r for r in rows if r.get('last')}
    out = []
    for sym, name in QUOTES:
        if sym in rows:
            pct = float(re.sub(r'[^0-9.\-]', '', str(rows[sym].get('change_pct') or '')) or 0)
            out.append({'sym': sym, 'n': name, 'last': rows[sym]['last'], 'pct': pct,
                        'asof': str(rows[sym].get('last_time', ''))[:10]})
    if not out:
        raise ValueError('no prices')
    return out


# ---- categories: politics, economy, markets, world, thailand (society), tech, life ----
# Recognised so they can be left out of the page. Empty this set to bring them back.
HIDDEN = {'sport', 'culture'}
THAI_OUTLETS = {'THE STANDARD', 'ไทยรัฐ', 'มติชน', 'ข่าวสด', 'Thai PBS', 'BBC ไทย', 'กรุงเทพธุรกิจ', 'ฐานเศรษฐกิจ',
                'ประชาชาติธุรกิจ', 'ข่าวหุ้น', 'The Nation'}
MONEY_OUTLETS = {'Bloomberg', 'FT', 'CNBC', 'กรุงเทพธุรกิจ', 'ฐานเศรษฐกิจ', 'ประชาชาติธุรกิจ', 'ข่าวหุ้น'}
SECTIONS = [(k, re.compile(p, re.I)) for k, p in [
    ('sport', r'^sports?\b|กีฬา|ฟุตบอล|^football'),
    ('tech', r'^tech|^ai$|^computing$|^artificial intelligence|เทคโนโลยี'),
    ('culture', r'entertainment|^pop$|^music$|^film|^culture|^arts?$|tv-guide|บันเทิง'),
    ('life', r'^life|^health|^food|^fashion|horoscope|ไลฟ์สไตล์|สุขภาพ|^travel'),
    ('politics', r'^politic|^การเมือง$'),
    ('world', r'^world|foreign|around-the-world|^ต่างประเทศ$|รอบโลก|-news$'),
    ('economy', r'^econom|^business|^financ|^corporate|^markets$|^เศรษฐกิจ|^biz-'),
    ('thailand', r'^local$|^region$|^society$|^general$|^thailand$|around-thailand|^tourism$|lottery|ภูมิภาค|ทุกทิศทั่วไทย'),
]]
WORDS = [(k, re.compile(p)) for k, p in [
    ('sport', r'พรีเมียร์ลีก|ฟุตบอล|บอลโลก|นักเตะ|ซีเกมส์|โอลิมปิก|วอลเลย์บอล|มวย|Premier League|World Cup|Olympic'),
    ('politics', r'นายกฯ|รัฐบาล|ส\.?ส\.|ส\.?ว\.|รัฐมนตรี|รมว|รมต|ครม\.|เลือกตั้ง|กกต|ฝ่ายค้าน|สภาผู้แทน|ประชุมสภา|เพื่อไทย|ภูมิใจไทย|พรรค|อนุทิน|Anutin|Pheu Thai|Bhumjaithai|\bMPs?\b|[Cc]abinet|\bPM\b|\bGovt\b|[Gg]overnment|\b[Mm]inister'),
    ('tech', r'\bAI\b|A\.I\.|เอไอ|ปัญญาประดิษฐ์|ชิป|ไซเบอร์|[Cc]hip(s|maker)|OpenAI|Nvidia|[Ss]martphone|[Cc]yber'),
    ('world', r'สหรัฐ|จีน|รัสเซีย|ยูเครน|อิสราเอล|อิหร่าน|ทรัมป์|กัมพูชา|เมียนมา|ญี่ปุ่น|เกาหลี|บราซิล|ฮ่องกง|อังกฤษ|ยุโรป|เลบานอน|'
              r'\b[Ww]ar\b|[Mm]issile|[Dd]rone|[Mm]ilitary|[Cc]easefire|Ukraine|Russia|Kyiv|Israel|Iran|Hezbollah|Gaza|Houthi|warship'),
    ('economy', r'หุ้น|ราคาทอง|ราคาน้ำมัน|ส่งออก|ดอกเบี้ย|เงินบาท|ลงทุน|เศรษฐกิจ|ธนาคาร|[Ee]conom|[Ii]nflation|[Bb]aht|[Ee]xports|[Ss]tocks'),
    ('thailand', r'อากาศ|หนาว|ฝนตก|น้ำท่วม|PM ?2\.5|ตำรวจ|อุบัติเหตุ|รถชน|เสียชีวิต|จับกุม|ผู้ต้องหา|ศาล|โรงพยาบาล|กทม\.'),
    ('culture', r'[Mm]usic|[Mm]useum|[Ll]ibrary —|[Gg]allery|[Nn]ovel\b|[Aa]lbum|[Ff]ilm\b|[Aa]rtist|ดารา|นักร้อง|ภาพยนตร์'),
    ('life', r'[Rr]ecipe|[Ww]ellness|[Rr]estaurant|ร้านอาหาร|สุขภาพ|ท่องเที่ยว|ดูดวง'),
]]


MARKETS = re.compile(r'^markets?$|stock|^finance$|investment|^gold$|หุ้น|ตลาดทุน|ราคาทอง', re.I)
MARKET_WORDS = re.compile(
    r'หุ้น|ราคาทอง|ทองคำ|บิตคอยน์|คริปโต|ตลาดหลักทรัพย์|กองทุน|ดัชนี|เงินบาท|พันธบัตร|\bSET\b|\b[Ss]tocks?\b|\b[Ss]hares\b|\b[Bb]onds?\b|'
    r'\b[Yy]ields?\b|Treasur(y|ies)\b|S&P|Nasdaq|Dow Jones|Wall Street|\b[Ii]nvestors?\b|\bIPOs?\b|[Hh]edge [Ff]und|\b[Gg]old\b|'
    r'[Bb]itcoin|\b[Cc]rypto(s|currency|currencies)?\b|\b[Oo]il (price|rises|falls|jumps|slides)|\b[Bb]aht\b|\b[Mm]arkets\b')
CONFLICT = re.compile(r'\b[Ww]ar\b|[Mm]issile|[Dd]rone|[Aa]ir ?strike|\b[Ss]trikes?\b|[Cc]easefire|\b[Kk]ill(s|ed)?\b|\b[Aa]ttack|[Tt]roops|warship|\b[Dd]ead\b|\b[Dd]ies\b|[Ll]andslide|[Ee]arthquake|[Ff]lood|[Aa]valanche|[Ss]torm\b|\b[Ff]ire\b')
POLITICS = re.compile(
    r'\b[Ee]lect(ion|ions|oral|ed)\b|\b[Vv]ot(e|es|ers?|ing)\b|[Pp]arliament|\bSenat(e|ors?)\b|\bCongress|Republican|Democrat|\bGOP\b|'
    r'[Pp]rime [Mm]inister|\bPM\b|\b[Pp]resident(s|ial)?\b|[Cc]oalition|\b[Oo]pposition\b|[Cc]abinet|[Ll]awmaker|[Ii]mpeach|[Rr]eferendum|'
    r'\b[Cc]andidates?\b|[Gg]overnment|White House|Supreme Court|\b[Mm]inisters?\b|\bTrump\b|\bVance\b|Rubio|Netanyahu|Putin|Xi Jinping|'
    r'[Ss]anctions|[Dd]iplomat|[Ss]ummit|[Ff]ar.[Rr]ight|[Rr]ight-[Ww]ing|[Ll]eft-[Ww]ing|\b[Pp]olic(y|ies)\b')
# On a tie the first one wins.
ORDER = ['politics', 'markets', 'economy', 'world', 'tech', 'thailand', 'life', 'culture', 'sport']


def category(n):
    home, labels, h = n['s'] in THAI_OUTLETS, n.get('l', []), n['h']
    found = next((k for x in labels for k, rx in SECTIONS if rx.search(x)), None)
    if found in HIDDEN or found == 'life':
        return found
    if found == 'thailand' and not home:
        found = None
    if found == 'tech' and not home:
        return found
    if found == 'world' and home and re.search(r'อนุทิน|Anutin', h):
        return 'politics'
    if not home and CONFLICT.search(h) and not MARKET_WORDS.search(h):
        return 'world'
    # Every story at this outlet carries a stock-market tag, so only its headlines count.
    tagged = n['s'] != 'ข่าวหุ้น' and any(MARKETS.search(x) for x in labels)
    if found not in ('politics', 'world') and MARKET_WORDS.search(h):
        return 'markets'
    if home and re.search(r'หยุดยิง|สงคราม|โจมตี|ถล่ม|ขีปนาวุธ', h):
        return 'politics' if found == 'politics' else 'world'
    if found not in ('politics', 'world') and tagged:
        return 'markets'
    if not home:
        if found in (None, 'politics', 'world'):
            if found == 'politics' or POLITICS.search(h):
                return 'politics'
        if found:
            return found
    elif found and found != 'thailand':
        return 'economy' if found == 'tech' else found  # too little Thai tech news for its own tab
    hits = {k: len(rx.findall(h)) for k, rx in WORDS}
    if not home:
        hits['politics'] = hits['thailand'] = 0
    best = max(hits, key=lambda k: hits[k])  # a tie goes to the one listed first
    if found == 'thailand':
        # "Local news" is often about the government, so the headline can still move it there.
        return 'politics' if hits['politics'] else found
    if hits[best]:
        return 'economy' if home and best == 'tech' else best
    if 'feed: markets' in labels:
        return 'markets'
    return 'economy' if n['s'] in MONEY_OUTLETS else 'thailand' if home else 'world'


CALENDAR_URL = 'https://nfs.faireconomy.media/ff_calendar_thisweek.json'
# High impact for all of these; medium impact only for the dollar and the yen.
CURRENCIES = {'USD', 'JPY', 'EUR', 'GBP', 'CNY'}


def read_calendar():
    out = []
    for e in json.loads(get(CALENDAR_URL)):
        hi = e['impact'] == 'High'
        if e['country'] in CURRENCIES and (hi or (e['impact'] == 'Medium' and e['country'] in ('USD', 'JPY'))):
            t = datetime.strptime(re.sub(r':(\d\d)$', r'\1', e['date']), '%Y-%m-%dT%H:%M:%S%z')
            out.append({'t': int(t.timestamp()), 'c': e['country'], 'h': e['title'], 'hi': hi,
                        'f': e.get('forecast', ''), 'p': e.get('previous', '')})
    return out


STOP = set('a an the of to in on at for and or as is are was with by from after over its it his her their that this '
           'be has have will new says say said how why what who more than up out into amid not no'.split())
THAI = re.compile(r'[\u0e00-\u0e7f]+')


def terms(h):
    """English: words. Thai is written without spaces, so runs of five letters stand in for words."""
    t = {w for w in re.findall(r'[a-z0-9]+', h.lower()) if w not in STOP and len(w) > 2}
    for run in THAI.findall(h):
        t |= {run[i:i + 5] for i in range(len(run) - 4)}
    return t


def group(items):
    """Give the same story from several outlets the same number, in 'g'.
    'c' says how much a headline shares with the others, so the page can lead with the most typical one."""
    sets = [terms(n['h']) for n in items]
    seen = Counter(w for s in sets for w in s)
    groups = []
    for i, n in enumerate(items):
        n['c'], w, thai = 0, sets[i], bool(THAI.search(n['h']))
        best = None
        for gi, members in enumerate(groups):
            for j in members:
                m, v = items[j], sets[j]
                if bool(THAI.search(m['h'])) != thai or abs(m['o'] - n['o']) > 36 * 3600:
                    continue
                both = w & v
                small = min(len(w), len(v)) or 1
                # Common terms, such as a prime minister's name, are not enough on their own.
                rare = sum(1 for x in both if seen[x] <= 12)
                same = (len(both) >= 9 and len(both) >= .3 * small and rare >= 5) if thai else \
                       (len(both) >= 3 and len(both) >= .5 * small)
                if (same or n['h'] == m['h']) and (best is None or len(both) > best[0]):
                    best = (len(both), gi)
        if best:
            groups[best[1]].append(i)
        else:
            groups.append([i])
    for gi, members in enumerate(groups):
        # One story, one category, decided separately for Thai and international outlets.
        votes = {True: Counter(), False: Counter()}
        for i in members:
            votes[items[i]['s'] in THAI_OUTLETS][category(items[i])] += 1
        for i in members:
            items[i]['g'] = gi
            items[i]['k'] = max(votes[items[i]['s'] in THAI_OUTLETS].items(), key=lambda v: (v[1], -ORDER.index(v[0])))[0]
            items[i]['c'] = sum(len(sets[i] & sets[j]) for j in members if j != i)


def main():
    try:
        with open(CACHE, encoding='utf-8') as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    stale = []

    # What each feed said about its version last time, kept only while its headlines are kept too.
    old_seen = cache.get('seen', {})
    seen = {url: dict(old_seen.get(url, {})) if cache.get(url) else {} for _, url, _ in FEEDS}
    jobs = [(url, source, lambda s=source, u=url: read_feed(s, u, seen[u], cache.get(u))) for source, url, _ in FEEDS]
    jobs += [('quotes', 'Indexes', read_quotes)]
    # The calendar site refuses frequent requests, so ask at most once an hour.
    if NOW - cache.get('calendar_tried', 0) > 3600:
        cache['calendar_tried'] = NOW
        jobs += [('calendar', None, read_calendar)]
    with ThreadPoolExecutor(len(jobs)) as pool:
        futures = [(key, name, pool.submit(fn)) for key, name, fn in jobs]
    ok = 0
    for key, name, fut in futures:
        try:
            cache[key] = fut.result()
            if key == 'calendar':
                cache['calendar_at'] = NOW
            ok += 1
        except Exception as e:
            seen.pop(key, None)  # ask for the whole feed next time
            print(f'{name or key}: {type(e).__name__}: {e}')
            if name and name not in stale:
                stale.append(name)
    if NOW - cache.get('calendar_at', 0) > 12 * 3600:
        stale.append('Calendar')
    cache['seen'] = seen
    if not ok:
        raise SystemExit('Nothing could be fetched. Is this computer online?')

    # The newest from each outlet, once per link and headline.
    by_outlet, links = {}, set()
    for source, url, hours in FEEDS:
        for i, n in enumerate(cache.get(url, [])):
            o = n.get('t', NOW - 3600 * (i + 1))  # no time given: keep the feed's order
            n['k'] = category(n)
            if n['k'] in HIDDEN:
                continue
            if NOW - o < (max(hours, 96) if n['k'] == 'markets' else hours) * 3600 and n['u'] not in links and (source, n['h']) not in links:
                links |= {n['u'], (source, n['h'])}
                by_outlet.setdefault(source, []).append({**n, 'o': o})
    items = []
    for rows in by_outlet.values():
        rows.sort(key=lambda n: -n['o'])
        # Markets go quiet at weekends, so keep some of the last trading days' news as well.
        items += rows[:PER_OUTLET] + [n for n in rows[PER_OUTLET:] if n['k'] == 'markets'][:10]
    items.sort(key=lambda n: -n['o'])

    # Ask the article page for a summary when the feed had none. Each page is asked once.
    old = cache.get('pages', {})
    want = [n['u'] for n in items if not n['d'] and not n['u'].startswith('https://news.google.com/')]
    pages = {u: old[u] for u in want if u in old}
    todo = [u for u in want if u not in pages]

    def describe(u):
        if time.time() > NOW + 25:
            return None  # keep Refresh quick; the rest are asked next time
        try:
            return read_description(u)
        except Exception:
            return None  # try again next time
    with ThreadPoolExecutor(20) as pool:
        pages.update({u: d for u, d in zip(todo, pool.map(describe, todo)) if d is not None})
    cache['pages'] = pages
    for n in items:
        n['d'] = n['d'] or pages.get(n['u'], '')

    group(items)
    for n in items:
        n.pop('l', None)
    # The page loads now.json first, then one side's headlines. Summaries wait in <side>-text.json until
    # one is opened or searched, except for stories in several outlets, which the top of the page shows.
    size = Counter(n['g'] for n in items)
    files = {'now': {'at': NOW, 'stale': stale, 'quotes': cache.get('quotes', []), 'calendar': cache.get('calendar', [])}}
    for side, home in (('th', True), ('int', False)):
        rows, text = [], {}
        for n in items:
            if (n['s'] in THAI_OUTLETS) != home:
                continue
            n = dict(n)
            if not n['d']:
                del n['d']
            elif size[n['g']] == 1:
                text[n['u']] = n.pop('d')
                n['x'] = 1  # has a summary in the other file
            rows.append(n)
        files[side], files[side + '-text'] = {'items': rows}, text
    os.makedirs(OUT, exist_ok=True)
    # now.json goes last, so the page never hears of headlines that are not written yet.
    for path, value in [(CACHE, cache)] + [(os.path.join(OUT, k + '.json'), files[k]) for k in ('th', 'th-text', 'int', 'int-text', 'now')]:
        with open(path + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, separators=(',', ':'))
        os.replace(path + '.tmp', path)


if __name__ == '__main__':
    main()
