from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict
import re
import unicodedata

from news.providers.google_news import BingNewsProvider, GoogleNewsProvider
from news.providers.industry_fallback import IndustryFallbackProvider

# Evaluate financial events as phrases. A bare noun such as "獲利" has no direction.
_EVENTS = re.compile(
    r"(?P<positive>轉虧為盈|虧轉盈|扭虧(?:為盈)?|由虧轉盈|虧損(?:大幅|持續|明顯)?(?:縮小|收斂|減少|下降)|"
    r"減虧|優於預期|超出預期|上修|創(?:歷史|同期|單月|單季|近[0-9]+年)?新?高|"
    r"年增(?:率)?(?!率?下滑)|月增|成長(?!(?:率|動能)?(?:放緩|趨緩|減速|下滑))|回升|上漲|大漲|強勁|受惠|看旺|增加|"
    r"\b(?:beats? estimates|profits? rise|returns? to profit|growth|surges?|upgrades?)\b)"
    r"|(?P<negative>轉盈為虧|盈轉虧|由盈轉虧|轉虧|虧損(?:大幅|持續)?(?:擴大|增加|上升)|"
    r"成長(?:率|動能)?(?:放緩|趨緩|減速|下滑)|不如預期|低於預期|不及預期|"
    r"毛利率下滑|下修|衰退|下滑|下跌|大跌|年減|月減|創新低|虧損|減少|裁員|降評|違約|破產|"
    r"\b(?:miss(?:es)? estimates|profits? fall|loss(?:es)?|declines?|falls?|downgrades?)\b)",
    re.IGNORECASE,
)
_UNCERTAIN = re.compile(
    r"否認|澄清|謠言|傳聞|據傳|外傳|傳出|恐怕|可能|有望|預估|預期將|預測|[?？]|\b(?:may|might|rumou?rs?|denies)\b",
    re.I,
)
_NEGATED = re.compile(
    r"(?:未能|並未|沒有|並非|不再|尚未|難以|無法|避免|未|不|無|no |not )(?:出現|持續|明顯|再|大幅)?\s*$",
    re.I,
)


def sentiment_context(text: str):
    """Return direction, rationale and a short matched span from a headline."""
    text = unicodedata.normalize("NFKC", text or "").strip()
    if _UNCERTAIN.search(text):
        return "neutral", "uncertain", ""
    evidence = {}
    negated = False
    for match in _EVENTS.finditer(text):
        prefix = text[max(0, match.start() - 12) : match.start()]
        if _NEGATED.search(prefix):
            negated = True
            continue
        # Cost increases and decreases have different implications than sales.
        direction = match.lastgroup
        if match.group() in {"增加", "減少", "年增", "年減", "成長", "下滑"}:
            if re.search(
                r"(?:營業費用|成本|支出|負債|壞帳|呆帳)(?:大幅|持續)?$", prefix
            ):
                direction = "negative" if direction == "positive" else "positive"
        evidence[direction] = match.group()
    if len(evidence) > 1 or (evidence and negated):
        return "neutral", "mixed", " / ".join(evidence.values())
    if negated:
        return "neutral", "negated", ""
    if evidence:
        direction, phrase = next(iter(evidence.items()))
        return direction, "event", phrase
    return "neutral", "no_event", ""


def classify_sentiment(text: str) -> str:
    return sentiment_context(text)[0]


def _company_context(item, stock):
    if item.is_fallback:
        return "neutral", "industry", ""
    names = [stock.get("name"), stock.get("stock_id"), *(stock.get("aliases") or [])]
    title = unicodedata.normalize("NFKC", item.title or "").casefold()
    tokens = [
        str(n).strip().casefold() for n in names if n and len(str(n).strip()) >= 2
    ]
    if not tokens or not any(
        re.search(r"(?<!\d)" + re.escape(n) + r"(?!\d)", title)
        if n.isdigit()
        else n in title
        for n in tokens
    ):
        return "neutral", "unattributed", ""
    return sentiment_context(title)


def generate_keywords(stock_info):
    name = stock_info.get("name", "")
    stock_id = stock_info.get("stock_id", "")
    aliases = [alias for alias in stock_info.get("aliases", []) if alias]
    primary = " ".join(part for part in (name, stock_id) if part)
    return [primary or name or stock_id, *aliases]


class NewsAggregator:
    def __init__(self):
        self.providers = [GoogleNewsProvider(), BingNewsProvider()]

    def collect(self, stock_info) -> Dict:
        keywords = list(
            dict.fromkeys(
                keyword.strip()
                for keyword in generate_keywords(stock_info)
                if keyword.strip()
            )
        )[:3]
        all_items = []
        provider_status = {}
        if keywords:
            for provider in self.providers:
                provider_status[provider.name] = {
                    "status": "ok",
                    "count": 0,
                    "queries": len(keywords),
                    "errors": [],
                }
            with ThreadPoolExecutor(
                max_workers=min(4, len(self.providers) * len(keywords))
            ) as executor:
                futures = {
                    executor.submit(provider.search, query, stock_info): (
                        provider,
                        query,
                    )
                    for provider in self.providers
                    for query in keywords
                }
                for future in as_completed(futures):
                    provider, query = futures[future]
                    status = provider_status[provider.name]
                    try:
                        items = future.result()
                        all_items.extend(items)
                        status["count"] += len(items)
                    except Exception as exc:
                        status["errors"].append(f"{query}: {str(exc)[:120]}")
            for status in provider_status.values():
                if status["errors"]:
                    status["status"] = "partial" if status["count"] else "error"
                    status["error"] = "; ".join(status.pop("errors"))[:320]
                else:
                    status.pop("errors")

        fallback_used = False
        if not all_items:
            fallback = IndustryFallbackProvider()
            try:
                items = fallback.search("", stock_info)
                all_items.extend(items)
                fallback_used = bool(items)
                provider_status[fallback.name] = {"status": "ok", "count": len(items)}
            except Exception as exc:
                provider_status[fallback.name] = {
                    "status": "error",
                    "count": 0,
                    "error": str(exc)[:160],
                }

        items = self._deduplicate(all_items)
        for item in items:
            item.sentiment, item.sentiment_reason, item.sentiment_evidence = (
                _company_context(item, stock_info)
            )
        items.sort(key=lambda item: item.publish_date or "", reverse=True)
        items = items[:30]
        attributed = [
            item
            for item in items
            if item.sentiment_reason not in {"industry", "unattributed"}
        ]
        counts = {
            label: sum(item.sentiment == label for item in attributed)
            for label in ("positive", "negative", "neutral")
        }
        return {
            "items": items[:30],
            "total": len(items),
            "industry_fallback_used": fallback_used,
            "analysis_summary": self._generate_analysis(attributed, stock_info, counts),
            "provider_status": provider_status,
            "provider_errors": {
                name: status["error"]
                for name, status in provider_status.items()
                if status["status"] in {"error", "partial"}
            },
            "sentiment": counts,
            "sentiment_method": "headline_context_v2",
        }

    @staticmethod
    def _deduplicate(items):
        seen = set()
        result = []
        for item in items:
            normalized_title = re.sub(
                r"\s+", "", unicodedata.normalize("NFKC", item.title or "").casefold()
            )
            key = normalized_title
            if normalized_title and key not in seen:
                seen.add(key)
                result.append(item)
        return result

    @staticmethod
    def _generate_analysis(items, stock_info, counts):
        name = stock_info.get("name", "")
        if not items:
            return (
                f"近期未取得關於{name}的可驗證公開新聞；可另查公開資訊觀測站重大訊息。"
            )
        total = len(items)
        if counts["positive"] + counts["negative"] < 3:
            tendency = "樣本不足，不判定傾向"
        elif counts["positive"] > counts["negative"] * 1.5:
            tendency = "正向事件標題較多"
        elif counts["negative"] > counts["positive"] * 1.5:
            tendency = "負向事件標題較多"
        else:
            tendency = "正負向事件標題分布接近"
        return f"共整理 {total} 則關於{name}的公開新聞；{tendency}。依標題語境規則分類，未驗證事件真偽。"
