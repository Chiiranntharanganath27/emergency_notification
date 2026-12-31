#!/usr/bin/env python3
"""Send a deliberately unauthorized EMERGENCY datagram for the SDN security demo.

Run inside Mininet from h4: h4 python3 scripts/unauthorized_test.py
The controller should drop this packet because h4 is not the trusted server.
"""
import socket
import time

DESTINATION = ("10.0.0.2", 5001)
payload = b"EMERGENCY|999999|UNAUTHORIZED TEST - must be dropped"
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    sock.sendto(payload, DESTINATION)
    print(f"Sent spoof-attempt datagram from h4 to {DESTINATION}.")
    print("Expected: controller logs UNAUTHORIZED_EMERGENCY_SOURCE; h2 must not display it.")
finally:
    sock.close()
