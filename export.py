"""
数据导出 - CSV, JSON, Parquet
"""
import csv
import json
import logging
from datetime import datetime
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)


def _flatten_dict(d: dict, prefix: str = "") -> dict:
    """递归展平嵌套字典"""
    flat = {}
    for k, v in d.items():
        key = f"{prefix}{k}" if prefix else k
        if isinstance(v, dict):
            flat.update(_flatten_dict(v, f"{key}_"))
        elif isinstance(v, list):
            if v and isinstance(v[0], dict):
                flat[key] = json.dumps(v, ensure_ascii=False)
            else:
                flat[key] = json.dumps(v, ensure_ascii=False)
        else:
            flat[key] = v
    return flat


def save_to_json(records: list[dict], filepath: str):
    Path(filepath).parent.mkdir(parents=True, exist_ok=True)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)
    logger.info(f"JSON saved: {filepath} ({len(records)} records)")


def save_to_csv(records: list[dict], filepath: str):
    Path(filepath).parent.mkdir(parents=True, exist_ok=True)
    flat_records = [_flatten_dict(r) for r in records]
    if flat_records:
        with open(filepath, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=flat_records[0].keys())
            writer.writeheader()
            writer.writerows(flat_records)
    logger.info(f"CSV saved: {filepath}")


def save_to_parquet(records: list[dict], filepath: str):
    Path(filepath).parent.mkdir(parents=True, exist_ok=True)
    flat_records = [_flatten_dict(r) for r in records]
    df = pd.DataFrame(flat_records)
    df.to_parquet(filepath, index=False)
    logger.info(f"Parquet saved: {filepath}")


def load_data(filepath: str) -> pd.DataFrame:
    path = Path(filepath)
    if path.suffix == ".json":
        with open(path, "r", encoding="utf-8") as f:
            records = json.load(f)
        return pd.DataFrame([_flatten_dict(r) for r in records])
    elif path.suffix == ".csv":
        return pd.read_csv(path)
    elif path.suffix == ".parquet":
        return pd.read_parquet(path)
    else:
        raise ValueError(f"Unsupported format: {path.suffix}")


def export_all(records: list[dict], output_dir: str, prefix: str = "scraped"):
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    tag = f"{prefix}_{ts}"
    base = Path(output_dir)

    save_to_json(records, str(base / f"{tag}.json"))
    save_to_csv(records, str(base / f"{tag}.csv"))

    try:
        save_to_parquet(records, str(base / f"{tag}.parquet"))
    except ImportError:
        logger.warning("pyarrow not installed, skipping Parquet")
