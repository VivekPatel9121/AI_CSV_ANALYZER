"""Demo dataset generation.

The demo dataset is created server-side, stored as a real CSV file, and
analyzed by the normal pipeline. It is clearly labeled with is_demo=True and
never mixed with user-uploaded datasets.
"""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta

from sqlalchemy.orm import Session

from backend.api.datasets import run_analysis_pipeline
from backend.config import settings
from backend.database import repositories as repo
from backend.utils.logging import get_logger
from backend.utils.security import generate_storage_filename, resolve_safe_path

logger = get_logger("demo_data")

_CUSTOMERS = [
    "Acme Corp", "Globex", "Initech", "Umbrella LLC", "Stark Industries",
    "Wayne Enterprises", "Hooli", "Pied Piper", "Soylent Co", "Vandelay",
]
_PRODUCTS = [
    ("Wireless Mouse", 24.99, "Electronics"),
    ("Mechanical Keyboard", 89.99, "Electronics"),
    ("USB-C Hub", 39.99, "Accessories"),
    ("4K Monitor", 299.99, "Electronics"),
    ("Laptop Stand", 49.99, "Accessories"),
    ("Noise-Cancelling Headset", 129.99, "Audio"),
    ("Webcam HD", 69.99, "Electronics"),
    ("Desk Mat", 19.99, "Accessories"),
    ("Portable SSD 1TB", 119.99, "Storage"),
    ("Wireless Charger", 34.99, "Accessories"),
    ("Bluetooth Speaker", 79.99, "Audio"),
    ("Ergonomic Chair", 249.99, "Furniture"),
]
_REGIONS = ["North America", "Europe", "Asia Pacific", "Latin America"]


def _build_demo_csv(rows: int = 1500) -> str:
    """Generate a deterministic retail-sales demo CSV string."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["OrderDate", "Customer", "Product", "Category", "Region", "Quantity", "UnitPrice", "TotalRevenue"])
    rng = __import__("random").Random(42)
    start = date(2024, 1, 1)
    for i in range(rows):
        day = start + timedelta(days=i % 365)
        product, price, category = _PRODUCTS[rng.randrange(len(_PRODUCTS))]
        qty = rng.choice([1, 1, 1, 2, 2, 3, 4, 5])
        region = _REGIONS[rng.randrange(len(_REGIONS))]
        customer = _CUSTOMERS[rng.randrange(len(_CUSTOMERS))]
        revenue = round(qty * price * rng.uniform(0.9, 1.15), 2)
        writer.writerow([
            day.isoformat(), customer, product, category, region,
            qty, price, revenue,
        ])
    return buffer.getvalue()


def create_demo_analysis(db: Session) -> dict:
    """Create and analyze the demo dataset; return its metadata."""
    content = _build_demo_csv().encode("utf-8")
    storage_name = generate_storage_filename("demo_sales.csv")
    path = resolve_safe_path(settings.upload_dir, storage_name)
    path.write_bytes(content)

    dataset = repo.create_dataset(
        db,
        filename=storage_name,
        original_filename="demo_sales.csv (Demo Dataset)",
        file_path=str(path),
        file_size=len(content),
        is_demo=True,
    )
    try:
        run_analysis_pipeline(db, dataset)
    except Exception:
        repo.delete_dataset(db, dataset.id)
        path.unlink(missing_ok=True)
        raise
    logger.info("Demo dataset created (dataset id=%s)", dataset.id)
    return {"dataset": dataset, "path": path}
