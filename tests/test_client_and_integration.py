import socket
import time
import threading

from src.client import EmergencyClient
from src.server import NotificationServer


def free_udp_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_client_suppresses_duplicate_but_acknowledges_again(monkeypatch, capsys):
    client = EmergencyClient.__new__(EmergencyClient)
    client.lock = threading.RLock()
    client.seen_messages = set()
    acknowledgements = []
    monkeypatch.setattr(client, "send_ack", acknowledgements.append)

    client._process_notification("EMERGENCY|42|Test alert")
    client._process_notification("EMERGENCY|42|Test alert")

    output = capsys.readouterr().out
    assert output.count("EMERGENCY NOTIFICATION") == 1
    assert acknowledgements == [42, 42]


def test_real_loopback_registration_notification_and_ack():
    server_port = free_udp_port()
    emergency_port = free_udp_port()
    normal_port = free_udp_port()
    server = NotificationServer(host="127.0.0.1", udp_port=server_port,
                                ack_timeout=0.2, retry_limit=1)
    client = EmergencyClient("LoopbackClient", "127.0.0.1", server_port,
                             emergency_port, normal_port)
    try:
        server.start()
        client.register()
        client.start()

        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and "LoopbackClient" not in server.clients:
            time.sleep(0.01)
        assert "LoopbackClient" in server.clients

        message_id = server.send_notification("EMERGENCY", "loopback integration")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            status = server.get_delivery_status(message_id)
            if status["status"] == "acknowledged":
                break
            time.sleep(0.01)
        assert server.get_delivery_status(message_id)["status"] == "acknowledged"
    finally:
        client.stop()
        server.stop()
