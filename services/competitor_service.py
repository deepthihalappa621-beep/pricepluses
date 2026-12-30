"""Competitor intelligence service with pluggable external API adapter."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional

import numpy as np
import pandas as pd
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from config import get_runtime_config
from database.models import Alert, CompetitorPrice, Product
from ml.competitor_analysis import analyze_competitor_quotes
from utils.helpers import paginate_params, round_price, utc_now
from utils.logger import get_logger

logger = get_logger("pricepulse.competitors")


class CompetitorFeedAdapter(ABC):
    """Abstract interface allowing seamless replacement with a licensed external API."""

    @abstractmethod
    def fetch_quotes(self, product: Product) -> list[dict[str, Any]]:
        """Return competitor quotes [{'competitor_name': str, 'competitor_price': float}]."""


class SimulatedCompetitorAdapter(CompetitorFeedAdapter):
    """Deterministic/seeded simulated competitor price feed."""

    COMPETITORS = ["Amazonia", "MegaRetail", "FlipkartMart", "QuickShop", "BestBuyHub"]

    def __init__(self, simulate_failure: bool = False, seed: int | None = None):
        self.simulate_failure = simulate_failure
        self.rng = np.random.default_rng(seed)

    def fetch_quotes(self, product: Product) -> list[dict[str, Any]]:
        if self.simulate_failure:
            raise ConnectionError("Simulated external competitor API timeout.")

        base = float(product.selling_price)
        chosen = self.rng.choice(self.COMPETITORS, size=3, replace=False)
        quotes = []
        for comp in chosen:
            # 12% chance of an aggressive competitor promo drop
            if self.rng.random() < 0.12:
                mult = float(self.rng.uniform(0.76, 0.86))
            else:
                mult = float(self.rng.uniform(0.90, 1.14))
            quotes.append(
                {
                    "competitor_name": str(comp),
                    "competitor_price": round_price(max(0.50, base * mult)),
                }
            )
        return quotes


class CompetitorService:
    """Monitors competitor prices, positioning, and unusual market drops."""

    @staticmethod
    def get_product_competitors(db: Session, product_id: str) -> dict[str, Any]:
        """Return competitor comparison and positioning for a single product."""
        product = db.get(Product, product_id)
        if product is None:
            raise LookupError(f"Product '{product_id}' not found.")

        rows = db.execute(
            select(
                CompetitorPrice.competitor_name,
                CompetitorPrice.competitor_price,
                CompetitorPrice.recorded_at,
            )
            .where(CompetitorPrice.product_id == product_id)
            .order_by(desc(CompetitorPrice.recorded_at))
        ).all()

        df = pd.DataFrame(rows, columns=["competitor_name", "competitor_price", "recorded_at"])
        analysis = analyze_competitor_quotes(float(product.selling_price), df)
        return {
            "product_id": product.product_id,
            "product_name": product.product_name,
            "category": product.category,
            "our_price": round_price(product.selling_price),
            **analysis,
        }

    @staticmethod
    def list_market_positioning(
        db: Session,
        page: int = 1,
        page_size: int = 50,
        position_filter: str = "all",
        category: Optional[str] = None,
    ) -> dict[str, Any]:
        """List paginated products compared against their average competitor price."""
        safe_page, safe_size, offset = paginate_params(page, page_size)

        comp_subq = (
            select(
                CompetitorPrice.product_id,
                func.avg(CompetitorPrice.competitor_price).label("comp_avg"),
                func.min(CompetitorPrice.competitor_price).label("comp_min"),
                func.max(CompetitorPrice.competitor_price).label("comp_max"),
            )
            .group_by(CompetitorPrice.product_id)
            .subquery()
        )

        q = select(
            Product.product_id,
            Product.product_name,
            Product.category,
            Product.selling_price,
            comp_subq.c.comp_avg,
            comp_subq.c.comp_min,
            comp_subq.c.comp_max,
        ).join(comp_subq, Product.product_id == comp_subq.c.product_id)

        count_q = select(func.count(Product.product_id)).join(
            comp_subq, Product.product_id == comp_subq.c.product_id
        )

        filters = []
        if category and category != "All":
            filters.append(Product.category == category)
        if position_filter == "above":
            filters.append(Product.selling_price > comp_subq.c.comp_avg * 1.05)
        elif position_filter == "below":
            filters.append(Product.selling_price < comp_subq.c.comp_avg * 0.95)
        elif position_filter == "unusual_drop":
            drop_thresh = float(get_runtime_config().get("competitor_drop_alert_pct", 0.15))
            filters.append(comp_subq.c.comp_min <= Product.selling_price * (1.0 - drop_thresh))

        if filters:
            q = q.where(*filters)
            count_q = count_q.where(*filters)

        total = int(db.execute(count_q).scalar() or 0)
        rows = db.execute(q.order_by(Product.product_id.asc()).offset(offset).limit(safe_size)).all()

        items = []
        for pid, pname, cat, our_p, c_avg, c_min, c_max in rows:
            avg_val = float(c_avg or our_p)
            gap_pct = ((float(our_p) - avg_val) / max(avg_val, 0.01)) * 100.0
            if gap_pct > 5.0:
                pos = "Above Competitors"
            elif gap_pct < -5.0:
                pos = "Below Competitors"
            else:
                pos = "Market Aligned"

            items.append(
                {
                    "product_id": pid,
                    "product_name": pname,
                    "category": cat,
                    "our_price": round_price(our_p),
                    "competitor_avg_price": round_price(avg_val),
                    "competitor_min_price": round_price(c_min or avg_val),
                    "competitor_max_price": round_price(c_max or avg_val),
                    "price_diff_pct": round(gap_pct, 2),
                    "positioning": pos,
                }
            )

        return {
            "items": items,
            "total": total,
            "page": safe_page,
            "page_size": safe_size,
            "total_pages": max(1, (total + safe_size - 1) // safe_size),
        }

    @staticmethod
    def sync_competitor_feed(
        db: Session,
        product_ids: list[str],
        adapter: Optional[CompetitorFeedAdapter] = None,
    ) -> dict[str, Any]:
        """Refresh competitor prices using adapter with fallback to cached prices on error."""
        feed = adapter or SimulatedCompetitorAdapter()
        now = utc_now()
        updated = 0
        fallbacks = 0
        alerts_created = 0
        drop_thresh = float(get_runtime_config().get("competitor_drop_alert_pct", 0.15))

        for pid in product_ids:
            product = db.get(Product, pid)
            if product is None:
                continue
            try:
                quotes = feed.fetch_quotes(product)
                for q in quotes:
                    price_val = float(q["competitor_price"])
                    if price_val <= 0:
                        continue
                    db.add(
                        CompetitorPrice(
                            product_id=pid,
                            competitor_name=str(q["competitor_name"]),
                            competitor_price=price_val,
                            recorded_at=now,
                        )
                    )
                    drop_ratio = (float(product.selling_price) - price_val) / max(
                        float(product.selling_price), 0.01
                    )
                    if drop_ratio >= drop_thresh:
                        db.add(
                            Alert(
                                product_id=pid,
                                alert_type="COMPETITOR_FLASH_SALE",
                                message=(
                                    f"{q['competitor_name']} dropped price on {product.product_name} "
                                    f"to ${price_val:.2f} ({drop_ratio*100:.1f}% below ours)."
                                ),
                                severity="high",
                                created_at=now,
                                status="open",
                            )
                        )
                        alerts_created += 1
                updated += 1
            except Exception as exc:
                fallbacks += 1
                logger.warning("Competitor API fallback for %s: %s", pid, exc)

        db.commit()
        return {
            "synced_products": updated,
            "fallback_count": fallbacks,
            "alerts_created": alerts_created,
            "timestamp": now.isoformat(),
        }
