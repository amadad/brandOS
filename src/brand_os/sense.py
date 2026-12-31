"""Listen: news, talk, reviews, ads, search demand and prices."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import partial
from statistics import mean

from brand_os import treg
from brand_os.models import Brand, Signal, now

TEXT_LIMIT = 4000
WORKERS = 8  # The news provider allows 30 searches a minute
SHORTEST_COMMENT = 80  # Characters; shorter ones say too little to judge
DEMAND_CHANGE = 0.3
DEMAND_FLOOR = 10  # Of 100. Below this, tiny numbers make huge percentages
PRICE_CHANGE = 0.05

Found = tuple[list[Signal], int]


def _id(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:10]


def _date(raw: str | None) -> datetime | None:
    for read in (datetime.fromisoformat, lambda text: datetime.strptime(text, "%b %d, %Y")):
        try:
            parsed = read(raw or "")
        except ValueError:
            continue
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def news_signals(response: dict, cutoff: datetime) -> list[Signal]:
    """Keep results that are not provably old.

    The index often dates a page by when it was crawled, so its date is ignored in favour of
    the one on the page. Pages with no date are kept and marked unconfirmed.
    """
    signals = []
    for row in response["results"]:
        page = row.get("fetch") or {}
        published = _date(page.get("published_date"))
        if published and published < cutoff:
            continue
        body = page.get("text") or ""
        signals.append(
            Signal(
                id=_id(row["url"]),
                title=row["title"],
                text=(body or row.get("snippet") or "")[:TEXT_LIMIT],
                url=row["url"],
                source=row.get("site_name") or "",
                published=published,
                full_text=bool(body),
            )
        )
    return signals


def comment_signals(rows: list[dict], channel, cutoff: datetime) -> list[Signal]:
    """Posts, reviews and ads as (key, title, text, url, source, date). Names are never kept."""
    return [
        Signal(
            id=_id(row["key"]),
            channel=channel,
            title=row["title"],
            text=row["text"][:TEXT_LIMIT],
            url=row["url"],
            source=row["source"],
            published=row["date"],
            full_text=True,
        )
        for row in rows
        if row["date"] and row["date"] >= cutoff and len(row["text"]) >= SHORTEST_COMMENT
    ]


def change_signal(name: str, channel, before: float, after: float, about: str, url: str):
    """A measured change big enough to matter, or nothing."""
    floor = DEMAND_CHANGE if channel == "demand" else PRICE_CHANGE
    if before <= 0 or abs(change := after / before - 1) < floor:
        return []
    way = "rose" if change > 0 else "fell"
    title = f"{name} {way} {abs(change):.0%}"
    return [
        Signal(
            id=_id(f"{channel}:{name}:{now():%G-%V}"),  # Once a week at most
            channel=channel,
            title=title,
            text=f"{title}: {about.format(before=before, after=after)}",
            url=url,
            source="Google Trends" if channel == "demand" else "Market prices",
            published=now(),
            full_text=True,
        )
    ]


def _news(query: str, brand: Brand, cutoff: datetime) -> Found:
    params = {
        "query": query,
        "domain_type": "news",
        "after_date": cutoff.date().isoformat(),
        "language": brand.language,
        "location": brand.country,
        "fetch": "{}",
    }
    response, micro = treg.call("tinyfish.web.search.news", query=params)
    return news_signals(response, cutoff), micro


def talk_rows(response: dict) -> list[dict]:
    return [
        {
            "key": row["url"],
            "title": row["title"],
            "text": f"{row['title']}\n{row.get('text') or ''}",
            "url": row["url"],
            "source": f"r/{row['subreddit']}",
            "date": _date(row["created"]),
        }
        for row in response["rows"]
    ]


def _talk(subreddit: str, query: str, brand: Brand, cutoff: datetime) -> Found:
    body = {"query": query, "subreddit": subreddit, "sort": "new"}
    response, micro = treg.call("crawl4ai.reddit.search.posts", data=body)
    return comment_signals(talk_rows(response), "talk", cutoff), micro


def ad_rows(response: dict) -> list[dict]:
    return [
        {
            "key": row["ad_url"],
            "title": f"{row['page_name']} ad: {row.get('title') or 'untitled'}",
            "text": row.get("body") or "",
            "url": row["ad_url"],
            "source": row["page_name"],
            "date": _date(row.get("start_date")),
        }
        for row in response["rows"]
    ]


def _ads(query: str, brand: Brand, cutoff: datetime) -> Found:
    body = {"query": query, "country": brand.country, "limit": 30}
    response, micro = treg.call("crawl4ai.meta-ads.library.search", data=body)
    return comment_signals(ad_rows(response), "ads", cutoff), micro


def review_rows(name: str, page: str, response: dict) -> list[dict]:
    """Trustpilot calls its list rows; the App Store reader calls it reviews."""
    return [
        {
            "key": f"{page}#{row.get('review_id') or row['id']}",
            "title": f"{name} review, {row['rating']} of 5: {row.get('title') or ''}",
            "text": row.get("text") or "",
            "url": row.get("url") or page,
            "source": f"{name} reviews",
            "date": _date(row.get("date") or row.get("review_date")),
        }
        for row in response.get("rows") or response.get("reviews") or []
    ]


def _reviews(name: str, where: str, brand: Brand, cutoff: datetime) -> Found:
    site, _, key = where.partition(":")
    if site == "trustpilot":
        page = f"https://www.trustpilot.com/review/{key}"
        response, micro = treg.call("crawl4ai.trustpilot.business.reviews", data={"domain": key})
    elif site == "appstore":
        page = f"https://apps.apple.com/app/id{key}"
        params = {"product_id": key, "country": brand.country.lower()}
        response, micro = treg.call("litescrape.app_store.reviews", query=params)
    else:
        raise treg.TregError(f"reviews must start with trustpilot: or appstore:, not {where!r}")
    return comment_signals(review_rows(name, page, response), "reviews", cutoff), micro


def demand_change(term: str, response: dict) -> list[Signal]:
    """Compare the last four weeks with the twelve before."""
    weeks = [point["values"][0] or 0 for point in response["output"]["series"][0]["data"]]
    if len(weeks) < 16:
        return []
    about = (
        "average weekly search interest went from {before:.0f} to {after:.0f}. "
        "100 is the peak, and anything under 10 counts as 10"
    )
    url = f"https://trends.google.com/trends/explore?q={term.replace(' ', '%20')}"
    name = f"Search demand for '{term}'"
    before, after = max(mean(weeks[-16:-4]), DEMAND_FLOOR), max(mean(weeks[-4:]), DEMAND_FLOOR)
    return change_signal(name, "demand", before, after, about, url)


def _demand(term: str, brand: Brand, cutoff: datetime) -> Found:
    body = {"keywords": [term], "country": brand.country.lower()}
    response, micro = treg.call("treg.google.keywords.trends", data=body)
    return demand_change(term, response), micro


def price_change(name: str, symbol: str, response: dict) -> list[Signal]:
    bars = sorted(response["output"]["bars"], key=lambda bar: bar["date"])
    if len(bars) < 2:
        return []
    about = f"{symbol} closed at {{after:.2f}}, from {{before:.2f}} on {bars[0]['date'][:10]}"
    url = f"https://finance.yahoo.com/quote/{symbol}"
    return change_signal(name, "prices", bars[0]["close"], bars[-1]["close"], about, url)


def _prices(name: str, symbol: str, brand: Brand, cutoff: datetime) -> Found:
    body = {"symbol": symbol, "from": cutoff.date().isoformat(), "limit": brand.lookback_days}
    response, micro = treg.call("treg.stocks.eod.history", data=body)
    return price_change(name, symbol, response), micro


def _jobs(brand: Brand) -> list[tuple[str, Callable[..., Found]]]:
    watch = brand.watch
    return [
        *((f"news: {q}", partial(_news, q)) for q in watch.news),
        *((f"talk: r/{s}", partial(_talk, s, q)) for s, q in watch.talk.items()),
        *((f"ads: {q}", partial(_ads, q)) for q in watch.ads),
        *((f"reviews: {n}", partial(_reviews, n, w)) for n, w in watch.reviews.items()),
        *((f"demand: {q}", partial(_demand, q)) for q in watch.demand),
        *((f"prices: {n}", partial(_prices, n, s)) for n, s in watch.prices.items()),
    ]


def collect(brand: Brand) -> tuple[list[Signal], list[str], int]:
    """Listen everywhere. Return signals, failures and the cost in micro-dollars.

    Raise when nothing could be heard, so a failure is never mistaken for a quiet day.
    """
    cutoff = now() - timedelta(days=brand.lookback_days)
    signals: dict[str, Signal] = {}
    errors, micro = [], 0
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = [(label, pool.submit(job, brand, cutoff)) for label, job in _jobs(brand)]
    for label, job in jobs:
        try:
            found, price = job.result()
        except treg.TregError as error:
            errors.append(f"{label}: {error}")
        except (KeyError, TypeError, IndexError) as error:
            errors.append(f"{label}: unexpected result ({error!r})")
        else:
            micro += price
            for signal in found:
                signals.setdefault(signal.id, signal)
    if len(errors) == len(jobs):
        raise treg.TregError(f"Every search failed, so this is not a quiet day. {errors[0]}")
    return list(signals.values()), errors, micro
