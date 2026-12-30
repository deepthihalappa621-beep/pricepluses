"""Real-time event processing pipeline with pluggable Kafka integration interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from queue import Queue
import threading
from typing import Any, Callable, Optional

from sqlalchemy.orm import Session

from database.db import SessionLocal
from database.models import Alert, CompetitorPrice, CustomerEvent, Product, Sale
from services.alert_service import AlertService
from services.inventory_service import InventoryService
from services.pricing_service import PricingService
from utils.helpers import round_price, utc_now
from utils.logger import get_logger
from utils.validators import VALID_EVENT_TYPES, ValidationError

logger = get_logger("pricepulse.events")


class EventStreamBroker(ABC):
    """Abstract streaming interface designed for future Kafka integration."""

    @abstractmethod
    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        """Publish a validated business event to an event stream."""


class KafkaEventBrokerStub(EventStreamBroker):
    """Drop-in Kafka integration blueprint (does not require Kafka at runtime)."""

    def __init__(self, bootstrap_servers: str = "localhost:9092"):
        self.bootstrap_servers = bootstrap_servers

    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        logger.info(
            "Kafka stub publish -> servers=%s topic=%s event=%s",
            self.bootstrap_servers,
            topic,
            payload.get("event_type"),
        )


class RealTimeEventProcessor:
    """Processes business events synchronously or via a lightweight background queue."""

    def __init__(self, session_factory: Callable[[], Session] = SessionLocal):
        self._session_factory = session_factory
        self._queue: Queue[dict[str, Any]] = Queue()
        self._worker_thread: Optional[threading.Thread] = None
        self._running = False

    def start_background_worker(self) -> None:
        """Start daemon worker thread to drain queued events asynchronously."""
        if self._running:
            return
        self._running = True
        self._worker_thread = threading.Thread(target=self._run_loop, daemon=True)
        self._worker_thread.start()
        logger.info("Started background real-time event worker.")

    def stop_background_worker(self) -> None:
        self._running = False

    def enqueue_event(self, event: dict[str, Any]) -> None:
        """Validate basic event shape and enqueue for asynchronous processing."""
        self.validate_event(event)
        if not self._running:
            self.start_background_worker()
        self._queue.put(event)

    def _run_loop(self) -> None:
        while self._running:
            try:
                event = self._queue.get(timeout=0.5)
            except Exception:
                continue
            db = self._session_factory()
            try:
                self.process_event(db, event)
            except Exception as exc:
                logger.error("Background event processing failed: %s", exc)
            finally:
                db.close()
                self._queue.task_done()

    @staticmethod
    def validate_event(event: dict[str, Any]) -> None:
        """Step 1: Validate incoming event fields and supported event types."""
        etype = event.get("event_type")
        if etype not in VALID_EVENT_TYPES:
            raise ValidationError(f"Unsupported event_type '{etype}'.")
        if not event.get("product_id"):
            raise ValidationError("product_id is required in event payload.")
        if not event.get("customer_id") and etype in {"Product Viewed", "Product Purchased", "view", "purchase"}:
            event["customer_id"] = "CUST-ANON"

    @staticmethod
    def process_event(db: Session, event: dict[str, Any]) -> dict[str, Any]:
        """Execute the 7-step real-time event reaction pipeline."""
        # 1. Validate event
        RealTimeEventProcessor.validate_event(event)
        pid = str(event["product_id"])
        etype = str(event["event_type"])
        cid = str(event.get("customer_id", "SYSTEM"))
        now = utc_now()

        product = db.get(Product, pid)
        if product is None:
            raise LookupError(f"Product '{pid}' not found.")

        # 2. Save event
        db.add(
            CustomerEvent(
                customer_id=cid,
                product_id=pid,
                event_type=etype,
                event_timestamp=now,
            )
        )

        # 3. Update relevant product / inventory / competitor state
        trigger_pricing = False
        alerts_generated = 0

        if etype in {"Product Purchased", "purchase"}:
            qty = max(1, int(event.get("quantity", 1)))
            if product.stock_quantity < qty:
                raise ValidationError(
                    f"Insufficient stock for purchase of {qty} units (available: {product.stock_quantity})."
                )
            db.add(
                Sale(
                    product_id=pid,
                    quantity=qty,
                    selling_price=float(product.selling_price),
                    sale_date=now,
                    customer_id=cid,
                )
            )
            InventoryService.update_stock(db, pid, int(product.stock_quantity) - qty)
            if product.stock_quantity <= product.reorder_level:
                trigger_pricing = True

        elif etype == "Inventory Updated":
            new_stock = int(event.get("stock_quantity", product.stock_quantity))
            InventoryService.update_stock(db, pid, new_stock)
            trigger_pricing = True

        elif etype == "Competitor Price Changed":
            comp_name = str(event.get("competitor_name", "Amazonia"))
            comp_price = round_price(float(event.get("competitor_price", product.selling_price)))
            if comp_price <= 0:
                raise ValidationError("competitor_price must be positive.")
            db.add(
                CompetitorPrice(
                    product_id=pid,
                    competitor_name=comp_name,
                    competitor_price=comp_price,
                    recorded_at=now,
                )
            )
            drop_pct = (float(product.selling_price) - comp_price) / max(
                float(product.selling_price), 0.01
            )
            if drop_pct >= 0.15:
                db.add(
                    Alert(
                        product_id=pid,
                        alert_type="COMPETITOR_PRICE_DROP",
                        message=(
                            f"Real-time feed: {comp_name} priced {product.product_name} "
                            f"at ${comp_price:.2f} ({drop_pct*100:.1f}% lower)."
                        ),
                        severity="high",
                        created_at=now,
                        status="open",
                    )
                )
                alerts_generated += 1
                trigger_pricing = True

        elif etype == "Flash Sale Detected":
            db.add(
                Alert(
                    product_id=pid,
                    alert_type="FLASH_SALE_DETECTED",
                    message=f"Flash sale event detected on {product.product_name}.",
                    severity="critical",
                    created_at=now,
                    status="open",
                )
            )
            alerts_generated += 1
            trigger_pricing = True

        db.commit()

        # 4-7. Recalculate demand indicators, optimize pricing if triggered, and record recommendation
        recommendation = None
        if trigger_pricing:
            is_flash = etype == "Flash Sale Detected"
            surge = float(event.get("surge_ratio", 2.0 if is_flash else 1.0))
            recommendation = PricingService.calculate_recommendation(
                db,
                product_id=pid,
                flash_sale_surge_ratio=surge,
                is_flash_sale=is_flash,
                actor="realtime_event_processor",
            )
        elif etype in {"Product Viewed", "view"}:
            # Periodically check for demand spikes when views arrive
            spike_res = AlertService.detect_flash_sales_and_spikes(
                db, candidate_product_ids=[pid]
            )
            alerts_generated += int(spike_res.get("alerts_created", 0))

        return {
            "status": "processed",
            "event_type": etype,
            "product_id": pid,
            "alerts_generated": alerts_generated,
            "recommendation_id": recommendation["recommendation_id"] if recommendation else None,
            "recommended_price": recommendation["recommended_price"] if recommendation else None,
        }


event_processor = RealTimeEventProcessor()
