import socket
import time

import pytest

from src.server import NotificationServer


def free_udp_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture
def server():
    instance = NotificationServer(
        host="127.0.0.1",
        udp_port=free_udp_port(),
        ack_timeout=0.05,
        retry_limit=1,
    )
    yield instance
    instance.stop()


def test_register_send_and_ack_tracking(server):
    client_address = ("127.0.0.1", 40001)
    server.register_client("Client1", client_address)
    message_id = server.send_notification("NORMAL", "hello")

    assert message_id == 1
    status = server.get_delivery_status(message_id)
    assert status["status"] == "pending"
    assert status["expected"] == 1

    assert server.process_ack("Client1", message_id, client_address)
    status = server.get_delivery_status(message_id)
    assert status["acknowledged"] == 1
    assert status["status"] == "acknowledged"


def test_ack_from_unregistered_or_wrong_address_is_rejected(server):
    client_address = ("127.0.0.1", 40002)
    server.register_client("Client1", client_address)
    message_id = server.send_notification("EMERGENCY", "fire alarm")

    assert not server.process_ack("Imposter", message_id, client_address)
    assert not server.process_ack("Client1", message_id, ("127.0.0.1", 49999))
    assert server.get_delivery_status(message_id)["acknowledged"] == 0


def test_missing_ack_causes_retry_then_failure(server):
    server.register_client("Client2", ("127.0.0.1", 40003))
    message_id = server.send_notification("EMERGENCY", "fire alarm")

    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        server.retry_pending_notifications()
        if server.get_delivery_status(message_id)["status"] == "failed":
            break
        time.sleep(0.02)

    status = server.get_delivery_status(message_id)
    assert status["status"] == "failed"
    assert status["retries"] == 1


def test_send_without_clients_fails(server):
    with pytest.raises(RuntimeError, match="No registered clients"):
        server.send_notification("NORMAL", "hello")



def test_retry_targets_only_clients_without_ack(server, monkeypatch):
    a = ("127.0.0.1", 40011)
    b = ("127.0.0.1", 40012)
    server.register_client("ClientA", a)
    server.register_client("ClientB", b)
    message_id = server.send_notification("NORMAL", "retry only missing")
    assert server.process_ack("ClientA", message_id, a)

    calls = []
    monkeypatch.setattr(
        server, "_broadcast_to_clients",
        lambda mid, kind, message, names: calls.append((mid, kind, message, set(names)))
    )
    server.notifications[message_id]["sent_at"] = time.monotonic() - 1
    server.retry_pending_notifications()

    assert calls == [(message_id, "NORMAL", "retry only missing", {"ClientB"})]


def test_ack_status_includes_per_client_latency(server):
    address = ("127.0.0.1", 40021)
    server.register_client("ClientLatency", address)
    message_id = server.send_notification("NORMAL", "timed message")
    assert server.process_ack("ClientLatency", message_id, address)
    status = server.get_delivery_status(message_id)
    assert "ClientLatency" in status["ack_latencies_s"]
    assert status["ack_latencies_s"]["ClientLatency"] >= 0



def test_emergency_failure_releases_sdn_policy(server, monkeypatch):
    address = ("127.0.0.1", 40031)
    server.register_client("ClientFail", address)
    events = []
    monkeypatch.setattr(server, "_signal_sdn", lambda event, mid: events.append((event, mid)))
    message_id = server.send_notification("EMERGENCY", "cannot deliver")
    # Simulate expiry of the retry interval and exhaust the configured retry budget.
    server.notifications[message_id]["sent_at"] = time.monotonic() - 1
    server.retry_pending_notifications()  # first retry
    server.notifications[message_id]["sent_at"] = time.monotonic() - 1
    server.retry_pending_notifications()  # mark failed and send END
    assert server.get_delivery_status(message_id)["status"] == "failed"
    assert ("EMERGENCY_END", message_id) in events


def test_ack_latency_uses_original_send_time(server):
    address = ("127.0.0.1", 40041)
    server.register_client("ClientSlow", address)
    message_id = server.send_notification("NORMAL", "latency origin")
    original = server.notifications[message_id]["created_at"]
    server.notifications[message_id]["sent_at"] = time.monotonic() - 0.2
    assert server.process_ack("ClientSlow", message_id, address)
    measured = server.get_delivery_status(message_id)["ack_latencies_s"]["ClientSlow"]
    assert measured >= time.monotonic() - original - 0.02
