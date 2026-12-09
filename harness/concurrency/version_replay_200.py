"""Mid-load V1->V2 publication & 200 historical V1 quote replay integration harness.

Requires a running PromoForge API + PostgreSQL 16 backend (e.g. Docker Compose).

Run from repository root:
    backend\\.venv\\Scripts\\python.exe harness\\concurrency\\version_replay_200.py
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
import threading
import time
import uuid
import httpx

DEFAULT_API_BASE_URL = os.environ.get("PROMOFORGE_API_BASE_URL", "http://127.0.0.1:8000/api/v1")
_tls = threading.local()


def _get_client() -> httpx.Client:
    c = getattr(_tls, "client", None)
    if c is None:
        c = httpx.Client(trust_env=False, timeout=20.0)
        _tls.client = c
    return c


def build_v1_rules() -> list[dict]:
    return [
        {
            "rule_id": "V1-PCT-20",
            "name": "20% off SKU-A",
            "rule_type": "percentage",
            "target_scope": "item",
            "targets": ["SKU-A"],
            "percent_bps": 2000,
            "priority": 10,
            "exclusivity_group": "a-group",
            "stackable": False,
        },
        {
            "rule_id": "V1-PCT-15",
            "name": "15% off SKU-A",
            "rule_type": "percentage",
            "target_scope": "item",
            "targets": ["SKU-A"],
            "percent_bps": 1500,
            "priority": 5,
            "exclusivity_group": "a-group",
            "stackable": False,
        },
        {
            "rule_id": "V1-ORD-300",
            "name": "$3 off order >= $20",
            "rule_type": "order_spend_threshold",
            "threshold_minor": 2000,
            "reward": {"kind": "fixed", "amount_minor": 300},
            "priority": 20,
            "stackable": True,
        },
    ]


def build_v2_rules() -> list[dict]:
    return [
        {
            "rule_id": "V2-PCT-30",
            "name": "30% off SKU-A",
            "rule_type": "percentage",
            "target_scope": "item",
            "targets": ["SKU-A"],
            "percent_bps": 3000,
            "priority": 10,
            "exclusivity_group": "a-group",
            "stackable": False,
        },
        {
            "rule_id": "V2-ORD-500",
            "name": "$5 off order >= $20",
            "rule_type": "order_spend_threshold",
            "threshold_minor": 2000,
            "reward": {"kind": "fixed", "amount_minor": 500},
            "priority": 20,
            "stackable": True,
        },
    ]


def run_version_replay_check(base_api: str, replay_count: int = 200) -> None:
    suffix = uuid.uuid4().hex[:8]
    code = f"p8-ver-{suffix}"
    client = httpx.Client(trust_env=False, timeout=20.0)

    r = client.post(
        f"{base_api}/rule-sets",
        json={
            "code": code,
            "name": f"Version Replay Verification {suffix}",
            "currency": "USD",
            "draft_rules": build_v1_rules(),
        },
    )
    assert r.status_code == 201, r.text
    rev = r.json()["draft_revision"]
    r_pub1 = client.post(f"{base_api}/rule-sets/{code}/publish", json={"published_by": "harness"})
    assert r_pub1.status_code == 200 and r_pub1.json()["version_number"] == 1, r_pub1.text

    # Stage V2 draft before load begins so cutover is an atomic publish call
    r_upd = client.put(
        f"{base_api}/rule-sets/{code}/draft",
        json={"expected_revision": rev, "draft_rules": build_v2_rules()},
    )
    assert r_upd.status_code == 200, r_upd.text

    def _create_v1_quote(idx: int) -> dict:
        c = _get_client()
        qty_a = (idx % 4) + 1
        qty_b = (idx % 3) + 1
        payload = {
            "rule_set_code": code,
            "cart": {
                "currency": "USD",
                "items": [
                    {"line_id": "L1", "sku": "SKU-A", "category": "tops", "quantity": qty_a, "unit_price_minor": 1500},
                    {"line_id": "L2", "sku": "SKU-B", "category": "misc", "quantity": qty_b, "unit_price_minor": 1000},
                ],
            },
            "customer": {"customer_id": f"hist-cust-{idx}", "monthly_visit_count": 1},
        }
        resp = c.post(f"{base_api}/pricing/quote", json=payload)
        assert resp.status_code == 200, resp.text
        return resp.json()

    with ThreadPoolExecutor(max_workers=10) as pool:
        v1_quotes = list(pool.map(_create_v1_quote, range(replay_count)))

    assert len(v1_quotes) == replay_count
    assert all(q["rule_set_version"] == 1 for q in v1_quotes)

    v1_rule_ids = {"V1-PCT-20", "V1-PCT-15", "V1-ORD-300"}
    v2_rule_ids = {"V2-PCT-30", "V2-ORD-500"}
    stop_event = threading.Event()
    results_lock = threading.Lock()
    mid_results: list[dict] = []
    publish_info: dict = {}
    v1_ready = threading.Event()

    def _quote_loop(worker_id: int) -> int:
        c = _get_client()
        n = 0
        while not stop_event.is_set():
            resp = c.post(
                f"{base_api}/pricing/quote",
                json={
                    "rule_set_code": code,
                    "cart": {
                        "currency": "USD",
                        "items": [
                            {"line_id": "L1", "sku": "SKU-A", "category": "tops", "quantity": 2, "unit_price_minor": 1500},
                            {"line_id": "L2", "sku": "SKU-B", "category": "misc", "quantity": 1, "unit_price_minor": 1000},
                        ],
                    },
                    "customer": {"customer_id": f"mid-w{worker_id}-{n}", "monthly_visit_count": 1},
                },
            )
            assert resp.status_code == 200, resp.text
            with results_lock:
                mid_results.append(resp.json())
                if len(mid_results) >= 24:
                    v1_ready.set()
            n += 1
            time.sleep(0.01)
        return n

    def _publish_after_v1_traffic() -> None:
        v1_ready.wait(timeout=15.0)
        t0 = time.perf_counter()
        rp = client.post(f"{base_api}/rule-sets/{code}/publish", json={"published_by": "harness-midload"})
        dt_ms = (time.perf_counter() - t0) * 1000
        assert rp.status_code == 200, rp.text
        publish_info["version"] = rp.json()["version_number"]
        publish_info["publish_ms"] = dt_ms

    with ThreadPoolExecutor(max_workers=9) as pool:
        workers = [pool.submit(_quote_loop, w) for w in range(8)]
        pub_fut = pool.submit(_publish_after_v1_traffic)
        pub_fut.result()
        time.sleep(1.5)
        stop_event.set()
        worker_counts = [w.result() for w in workers]

    v1_seen = 0
    v2_seen = 0
    mixed_count = 0
    for q in mid_results:
        ver = q["rule_set_version"]
        applied_ids = {a["rule"] for a in q["trace"]["applied"]}
        rejected_ids = {rj["rule"] for rj in q["trace"]["rejected"]}
        all_trace_ids = applied_ids | rejected_ids
        if ver == 1:
            v1_seen += 1
            if not all_trace_ids.issubset(v1_rule_ids) or q["final_total_minor"] != 3100:
                mixed_count += 1
        elif ver == 2:
            v2_seen += 1
            if not all_trace_ids.issubset(v2_rule_ids) or q["final_total_minor"] != 2600:
                mixed_count += 1
        else:
            mixed_count += 1

    def _replay_one(orig: dict) -> str:
        c = _get_client()
        rr = c.get(f"{base_api}/pricing/quotes/{orig['quote_id']}/replay")
        if rr.status_code != 200:
            return "error"
        rep = rr.json()
        recomp = rep["recomputed_quote"]
        if (
            rep["verification_status"] == "REPLAY_EXACT_MATCH"
            and rep["rule_set_version"] == 1
            and recomp["final_total_minor"] == orig["final_total_minor"]
            and recomp["total_discount_minor"] == orig["total_discount_minor"]
            and recomp["trace"] == orig["trace"]
        ):
            return "exact"
        return "mismatch"

    with ThreadPoolExecutor(max_workers=10) as pool:
        replay_statuses = list(pool.map(_replay_one, v1_quotes))

    replay_exact = replay_statuses.count("exact")
    replay_mismatch = replay_statuses.count("mismatch")
    replay_errors = replay_statuses.count("error")

    print(f"WORKER_COUNTS={worker_counts}")
    print(f"RULESET_CODE={code}")
    print(f"V1_QUOTES_CREATED={len(v1_quotes)}")
    print(f"PUBLISHED_V2_VERSION={publish_info.get('version')}, PUBLISH_MS={publish_info.get('publish_ms'):.2f}")
    print(f"MIDLOAD_TOTAL={len(mid_results)}, V1_SEEN={v1_seen}, V2_SEEN={v2_seen}, MIXED_VERSION_QUOTES={mixed_count}")
    print(f"REPLAY_{replay_count}_EXACT={replay_exact}, MISMATCH={replay_mismatch}, ERRORS={replay_errors}")
    assert v1_seen > 0 and v2_seen > 0
    assert mixed_count == 0
    assert replay_exact == replay_count and replay_mismatch == 0 and replay_errors == 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Mid-load version cutover & quote replay harness.")
    parser.add_argument("--base-url", default=DEFAULT_API_BASE_URL)
    parser.add_argument("--replay-count", type=int, default=200)
    args = parser.parse_args()
    run_version_replay_check(args.base_url.rstrip("/"), replay_count=args.replay_count)


if __name__ == "__main__":
    main()
