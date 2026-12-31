"""Find recent news."""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from brand_os import treg
from brand_os.models import Brand, Signal, now

ENDPOINT = "tinyfish.web.search.news"
TEXT_LIMIT = 4000
WORKERS = 8  # The provider allows 30 searches a minute


def _page_date(raw: str | None) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(raw or "")
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def to_signals(response: dict, cutoff: datetime) -> list[Signal]:
    """Keep results that are not provably old.

    The index often dates a page by when it was crawled, so its date is ignored in favour of
    the one on the page. Pages with no date are kept and marked unconfirmed.
    """
    signals = []
    for row in response["results"]:
        page = row.get("fetch") or {}
        published = _page_date(page.get("published_date"))
        if published and published < cutoff:
            continue
        body = page.get("text") or ""
        signals.append(
            Signal(
                id=hashlib.sha256(row["url"].encode()).hexdigest()[:10],
                title=row["title"],
                text=(body or row.get("snippet") or "")[:TEXT_LIMIT],
                url=row["url"],
                source=row.get("site_name") or "",
                published=published,
                full_text=bool(body),
            )
        )
    return signals


def _search(query: str, brand: Brand, cutoff: datetime):
    params = {
        "query": query,
        "domain_type": "news",
        "after_date": cutoff.date().isoformat(),
        "language": brand.language,
        "location": brand.country,
        "fetch": "{}",
    }
    return treg.call(ENDPOINT, query=params)


def collect(brand: Brand) -> tuple[list[Signal], list[str], int]:
    """Run every search. Return signals, failures and the cost in micro-dollars."""
    cutoff = now() - timedelta(days=brand.lookback_days)
    signals: dict[str, Signal] = {}
    errors, micro = [], 0
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = [(q, pool.submit(_search, q, brand, cutoff)) for q in brand.searches]
    for query, job in jobs:
        try:
            response, price = job.result()
            micro += price
            found = to_signals(response, cutoff)
        except treg.TregError as error:
            errors.append(f"{query}: {error}")
        except (KeyError, TypeError) as error:
            errors.append(f"{query}: unexpected result ({error!r})")
        else:
            for signal in found:
                signals.setdefault(signal.id, signal)
    return list(signals.values()), errors, micro
