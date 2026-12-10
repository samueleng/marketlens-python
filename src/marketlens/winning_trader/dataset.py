"""Pinned, bounded and resumable download of public academic Parquet files."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

REPO = "vgregoire/polymarket-users"
REVISION = "91ddb961b090de18fd79e79edd8fa15f36ca11b9"
DATASET_VERSION = "v1.2"
START = dt.date(2023, 1, 1)
END = dt.date(2026, 3, 29)
STATIC = ("markets.parquet", "events.parquet", "pnl_change_monthly.parquet",
          "user_pnl_summary.parquet")
SAMPLE_SALT = "marketlens-winning-trader-dna-v1"


def selected_day(day: dt.date) -> bool:
    """One prespecified hash-selected calendar day in seven, across weekdays."""
    digest = hashlib.sha256(f"{SAMPLE_SALT}:{day.isoformat()}".encode()).digest()
    return int.from_bytes(digest[:4], "big") % 7 == 0


def selected_paths(years: tuple[int, ...] = (2023, 2024, 2025, 2026)) -> list[str]:
    if not years or any(y not in (2023, 2024, 2025, 2026) for y in years):
        raise ValueError("years must be 2023-2026")
    paths = list(STATIC)
    day = START
    while day <= END:
        if day.year in years and selected_day(day):
            paths.append(f"trades/year={day.year}/month={day.month:02d}/day={day.day:02d}/data.parquet")
        day += dt.timedelta(days=1)
    return paths


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(4*1024*1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(root: Path, relative: str, max_file_bytes: int) -> dict:
    url = f"https://huggingface.co/datasets/{REPO}/resolve/{REVISION}/{relative}"
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        size = target.stat().st_size
        if size > max_file_bytes:
            raise ValueError(f"existing file exceeds per-file cap: {relative}")
        return {"path": relative, "url": url, "bytes": size,
                "sha256": _hash_file(target), "reused": True}
    part = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    size = 0
    try:
        with httpx.Client(timeout=httpx.Timeout(120, connect=30), follow_redirects=True) as client:
            with client.stream("GET", url) as response:
                response.raise_for_status()
                length = int(response.headers.get("content-length", "0"))
                if length > max_file_bytes:
                    raise ValueError(f"source file exceeds per-file cap: {relative}: {length}")
                with part.open("wb") as file:
                    for chunk in response.iter_bytes(4*1024*1024):
                        size += len(chunk)
                        if size > max_file_bytes:
                            raise ValueError(f"source file exceeds per-file cap while streaming: {relative}")
                        file.write(chunk)
                        digest.update(chunk)
                if length and size != length:
                    raise ValueError(f"truncated source file: {relative}: {size} != {length}")
        os.replace(part, target)
        return {"path": relative, "url": url, "bytes": size,
                "sha256": digest.hexdigest(), "reused": False}
    finally:
        if part.exists():
            part.unlink()


def collect(root: str | Path, *, years: tuple[int, ...] = (2023, 2024, 2025, 2026),
            max_total_bytes: int = 6_000_000_000, max_file_bytes: int = 500_000_000,
            workers: int = 3) -> dict:
    """Fail closed on missing/oversized files; never silently alter sample dates."""
    if workers < 1 or workers > 4 or max_total_bytes < 1 or max_file_bytes < 1:
        raise ValueError("invalid download bounds")
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    paths = selected_paths(years)
    manifest_path = root / "manifest.json"
    completed: dict[str, dict] = {}
    if manifest_path.exists():
        old = json.loads(manifest_path.read_text(encoding="utf-8"))
        if old.get("revision") != REVISION or old.get("sample_salt") != SAMPLE_SALT:
            raise ValueError("source revision or selection policy changed")
        completed = {r["path"]: r for r in old.get("files", [])}
    def write_manifest() -> None:
        payload = {"repository": REPO, "revision": REVISION,
                   "dataset_version": DATASET_VERSION, "license": "CC-BY-4.0",
                   "sample_salt": SAMPLE_SALT, "sample_rule": "sha256(salt:ISO-date) first 4 bytes mod 7 == 0",
                   "sample_start": START.isoformat(), "sample_end": END.isoformat(),
                   "requested_years": list(years), "planned_paths": paths,
                   "files": sorted(completed.values(), key=lambda r: r["path"]),
                   "complete": all(p in completed for p in paths),
                   "full_sample_user_features_used": False}
        temp = manifest_path.with_suffix(".json.part")
        temp.write_text(json.dumps(payload, indent=2)+"\n", encoding="utf-8")
        os.replace(temp, manifest_path)
    pending = []
    for relative in paths:
        old = completed.get(relative)
        target = root / relative
        if old and target.exists() and target.stat().st_size == old["bytes"] and _hash_file(target) == old["sha256"]:
            continue
        pending.append(relative)
    if sum(r["bytes"] for r in completed.values()) > max_total_bytes:
        raise ValueError("existing downloaded bytes exceed total cap")
    errors = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_download, root, relative, max_file_bytes): relative for relative in pending}
        for i, future in enumerate(as_completed(futures), 1):
            relative = futures[future]
            try:
                result = future.result()
                completed[relative] = result
                if sum(r["bytes"] for r in completed.values()) > max_total_bytes:
                    errors.append("total byte cap exceeded")
                write_manifest()
            except Exception as exc:
                errors.append(f"{relative}: {exc}")
            if i % 10 == 0 or i == len(pending):
                print(f"academic source: {i}/{len(pending)} files; {len(errors)} errors", flush=True)
    write_manifest()
    if errors:
        raise RuntimeError("; ".join(errors[:10]))
    return {"manifest": str(manifest_path), "planned_files": len(paths),
            "downloaded_bytes": sum(completed[p]["bytes"] for p in paths),
            "sampled_trade_days": len(paths)-len(STATIC),
            "revision": REVISION, "complete": True}
