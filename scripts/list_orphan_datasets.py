"""List ownerless datasets whose source files are missing; this script is read-only."""

from pathlib import Path

from backend.database.database import SessionLocal
from backend.database.models import Dataset


def main() -> None:
    with SessionLocal() as db:
        datasets = db.query(Dataset).filter(Dataset.owner_id.is_(None)).order_by(Dataset.id).all()
        for dataset in datasets:
            if not Path(dataset.file_path).is_file():
                print(f"dataset_id={dataset.id} file_path={dataset.file_path}")


if __name__ == "__main__":
    main()
