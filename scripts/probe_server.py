#!/usr/bin/env python3
"""Runs on h1 inside Mininet: sends N EMERGENCY notifications, prints one JSON result line."""
import argparse, json, os, statistics, sys, time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.server import NotificationServer


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clients", type=int, default=3)
    ap.add_argument("--n", type=int, default=15)
    ap.add_argument("--sdn-signal", action="store_true")
    ap.add_argument("--timeout", type=float, default=6.0)
    a = ap.parse_args()

    srv = NotificationServer(udp_port=5000, ack_timeout=1.0, retry_limit=2,
                             sdn_signal=a.sdn_signal)
    srv.start()
    try:
        end = time.monotonic() + 15
        while len(srv.clients) < a.clients and time.monotonic() < end:
            time.sleep(0.2)
        registered = len(srv.clients)
        if registered < a.clients:
            print(json.dumps({"error": "subscriber registration timeout",
                              "registered": registered, "expected": a.clients}), flush=True)
            raise SystemExit(2)
        if a.n < 1:
            raise SystemExit("--n must be at least 1")
        lat, retries, failed = [], 0, 0
        recipient_expected = 0
        recipient_acked = 0
        for i in range(a.n):
            t0 = time.perf_counter()
            mid = srv.send_notification("EMERGENCY", f"probe-{i}")
            while time.perf_counter() - t0 < a.timeout:
                st = srv.get_delivery_status(mid)
                if st["status"] == "acknowledged":
                    break
                if st["status"] == "failed":
                    break
                time.sleep(0.005)
            else:
                st = srv.get_delivery_status(mid)
            recipient_expected += st.get("expected", a.clients)
            recipient_acked += st.get("acknowledged", 0)
            lat.extend(st.get("ack_latencies_s", {}).values())
            if st["status"] != "acknowledged":
                failed += 1
            retries += st.get("retries", 0)
            time.sleep(0.5)
        lat.sort()
        p95 = lat[max(0, __import__("math").ceil(0.95 * len(lat)) - 1)] if lat else None
        print(json.dumps({
            "registered": registered, "sent": a.n, "failed": failed,
            "delivery_percent": round(100 * (a.n - failed) / a.n, 1),
            "avg_latency_s": round(statistics.mean(lat), 4) if lat else None,
            "p95_latency_s": round(p95, 4) if p95 is not None else None,
            "retransmissions": retries,
            "recipient_deliveries": recipient_acked,
            "recipient_expected": recipient_expected,
            "application_delivery_loss_percent": round(
                100 * (recipient_expected - recipient_acked) / recipient_expected, 2
            ) if recipient_expected else 100.0,
        }), flush=True)
    finally:
        srv.stop()


if __name__ == "__main__":
    main()
