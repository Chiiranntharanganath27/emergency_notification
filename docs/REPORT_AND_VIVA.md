# Final Report and Viva Notes — Emergency Notification Network

> Complete the experiment-results table with measurements produced by `scripts/run_experiment.py` on the project VM. Do not substitute loopback measurements for SDN measurements.

## 1. Problem statement

The project implements a multi-subscriber emergency notification service using low-level UDP sockets and an SDN-controlled Mininet network. The server distributes normal and emergency messages, tracks acknowledgements, retries missing deliveries, and informs the SDN controller when emergency mode starts or ends. The controller classifies traffic and changes queue policy based on application events and measured network utilization.

## 2. Architecture and message flow

1. Each client opens separate UDP receive sockets for emergency and normal notifications.
2. The client registers its name and receive ports with the server over UDP control port 5000.
3. The server stores the client's control-socket address and receive ports.
4. The server sends `EMERGENCY|id|message` to port 5001 or `NORMAL|id|message` to port 5002.
5. The OpenFlow controller classifies UDP packets and applies an OVS queue action.
6. The client displays a new notification once and sends `ACK|name|id` to server port 5000.
7. The server validates the ACK against the registered client address and the expected recipient set.
8. If ACKs are missing, only the missing subscribers receive a retry.
9. On emergency start/end, the server sends a UDP application event on port 5999. The controller refreshes normal/background flows so the new policy takes effect.

## 3. Why the design choices were made

| Design choice | Reason |
|---|---|
| UDP sockets | The assigned project specifies UDP and notification datagrams are naturally message-oriented. |
| Separate client receive ports | Emergency and normal messages can be classified by destination port at the switch. |
| Application ACKs | UDP has no built-in delivery confirmation; ACKs let the application track subscriber delivery. |
| Retry only missing subscribers | Avoids retransmitting to clients that already received and acknowledged the notification. |
| Duplicate suppression | A retry must not display the same alert multiple times, but the client should ACK duplicates again. |
| OpenFlow 1.3 | Provides programmable match/action rules and queue-selection actions. |
| OVS HTB queues | Separates emergency, normal and background traffic under link contention. |
| Egress byte-rate monitoring | Provides a measurable utilization signal even when queue drops are not reflected in port drop counters. |
| Hysteresis | Uses a higher threshold to enter congestion and a lower threshold to leave it, reducing rapid policy oscillation. |
| Source validation | Prevents an ordinary host from obtaining emergency queue priority merely by sending to UDP port 5001. |
| Static baseline controller | Provides a comparison point without classification, QoS or monitoring. |

## 4. SDN flow policy

| Traffic | Match | Action |
|---|---|---|
| Emergency | IPv4/UDP, source `10.0.0.1`, destination port 5001 | Set queue 1, forward, priority 300 |
| Normal | IPv4/UDP, source `10.0.0.1`, destination port 5002 | Set queue 2 normally; queue 0 during emergency/congestion, priority 200 |
| Control/ACK | IPv4/UDP, destination port 5000 | Set queue 1, priority 250 |
| Background | IPv4/UDP, destination port 6000 | Set queue 0, priority 50 |
| Spoofed emergency | IPv4/UDP, non-server source, destination port 5001 | Drop; log rejected source |

The controller deletes affected normal/background UDP flows when emergency or congestion state changes. This is necessary because an already-installed flow can otherwise keep its old queue action.

### Queue configuration used by the topology

- Queue 0: background/demoted traffic, minimum 0 Mbps, maximum 10 Mbps.
- Queue 1: emergency and control traffic, minimum 8 Mbps, maximum 10 Mbps.
- Queue 2: normal notifications, minimum 2 Mbps, maximum 10 Mbps.

The three minimum rates sum to the 10 Mbps egress capacity. These are HTB scheduling parameters; they are not measured application throughput.

## 5. Challenging scenarios

### Scenario A — congestion on the emergency receiver path

- Run the dynamic controller and four-host Mininet topology.
- Generate background UDP traffic from h4 to h2 on port 6000.
- The traffic competes on the same switch egress port used for h1-to-h2 notifications.
- The controller observes egress transmit utilization.
- When utilization crosses the configured threshold, it refreshes normal/background flows and demotes those classes to queue 0.
- Send emergency notifications and compare their latency/delivery with the static baseline.

### Scenario B — unauthorized emergency sender

- Register the normal clients and start the controller.
- From h4, send UDP to h2 port 5001.
- The packet source is `10.0.0.4`, not the authorized server `10.0.0.1`.
- The controller should drop it and log `UNAUTHORIZED_EMERGENCY_SOURCE`.
- Confirm that no emergency notification is displayed on h2.

This scenario demonstrates that emergency priority is granted based on both service port and trusted source, not destination port alone.

## 6. Performance methodology

Run:

```bash
sudo -E env "PATH=$PATH" python3 scripts/run_experiment.py --loads 0 3 6 10 --n 20
python3 scripts/plot_comparison.py
```

The experiment compares:
- Static learning-switch baseline.
- Dynamic controller with application event signalling, classification, QoS and utilization monitoring.
- Background loads of 0, 6, 12 and 20 Mbps offered in aggregate toward h2 (two flooders at each configured per-flooder rate).
- Twenty emergency notification trials per mode/load condition.

Metrics:
- **Average latency:** average per-recipient ACK latency.
- **P95 latency:** 95th percentile per-recipient ACK latency.
- **Delivery success:** percentage of notifications acknowledged by all expected subscribers.
- **Application delivery loss:** expected subscriber deliveries that were not acknowledged, as a percentage of expected deliveries.
- **Retransmissions:** total application-level retry rounds.

Application delivery loss is not a packet-capture measurement of raw UDP datagrams. If raw packet loss is required, use sequence-numbered probes and packet capture/counters. Run each condition more than once if time permits and report actual values.

### Results table — fill from generated CSV

| Mode | Background load (Mbps) | Avg emergency ACK latency (s) | P95 (s) | Delivery success (%) | App delivery loss (%) | Retries |
|---|---:|---:|---:|---:|---:|---:|
| Static | 0 | — | — | — | — | — |
| Dynamic | 0 | — | — | — | — | — |
| Static | 6 | — | — | — | — | — |
| Dynamic | 6 | — | — | — | — | — |
| Static | 12 | — | — | — | — | — |
| Dynamic | 12 | — | — | — | — | — |
| Static | 20 | — | — | — | — | — |
| Dynamic | 20 | — | — | — | — | — |

## 7. Test-case checklist

| Test | Expected result | Evidence |
|---|---|---|
| Multiple client registration | All clients registered | Server log / panel |
| Normal notification | All clients receive and ACK | Client and server output |
| Emergency notification | All clients receive and ACK | Client and server output |
| Retry missing subscriber | Only missing subscriber retried | Server test |
| Invalid ACK source | ACK rejected | Automated test |
| Emergency event | Controller logs emergency mode on/off | Controller event log |
| Congestion | Controller logs congestion transition and refreshes flows | Controller event log / flow dump |
| Unauthorized emergency packet | Packet dropped and source logged | Controller event log |
| Static vs dynamic benchmark | CSV and graph generated | `results/` |

## 8. Individual viva prompts

### UDP application module
**Q: Why UDP instead of TCP?**  
A: The assigned application uses UDP datagrams. UDP is lightweight and message-oriented, but does not guarantee delivery, so the application adds ACKs and retries.

**Q: How does registration work?**  
A: A client sends its name and listening ports to server UDP port 5000. The server stores its address and replies `REGISTERED`.

**Q: How do you know an alert was delivered?**  
A: The client sends an ACK containing its name and notification ID. The server validates the source address and tracks ACKs for the expected recipient set.

**Q: Why duplicate suppression?**  
A: A notification may be retransmitted if an ACK is lost. The client displays the ID only once but ACKs duplicates again.

**Q: Why retry only missing clients?**  
A: It avoids adding unnecessary traffic for subscribers that have already acknowledged, especially during congestion.

### SDN/network-control module
**Q: What does the controller do?**  
A: It is an OpenFlow 1.3 learning switch. It learns MAC-to-port mappings, classifies UDP traffic, applies queue actions, and monitors port utilization.

**Q: What is the difference between flow priority and queue priority?**  
A: Flow priority decides which matching OpenFlow rule wins. Queue selection chooses the egress QoS queue used to schedule the packet.

**Q: How does the controller know an emergency has started?**  
A: The server sends a JSON UDP event on port 5999. The switch sends the broadcast packet to the controller as a packet-in, and the controller consumes it and refreshes affected flows.

**Q: Why delete normal/background flows on a state change?**  
A: Existing flows can keep their old queue action. Deleting them forces subsequent packets to be classified under the updated policy.

**Q: How is congestion detected?**  
A: The controller polls OpenFlow port statistics and calculates egress Mbps from the change in transmit bytes over time. A high threshold enters congestion and a lower threshold clears it.

**Q: How do you stop a host from spoofing emergency traffic?**  
A: Emergency classification requires source IP `10.0.0.1` as well as destination UDP port 5001. A non-server source is dropped.

### Testing/evaluation module
**Q: Why compare against a static controller?**  
A: It provides a baseline to assess whether dynamic classification and QoS change the measured behavior under the same traffic conditions.

**Q: Why send background traffic to h2?**  
A: h2 is a subscriber. Flooding h4-to-h2 makes background traffic share the egress path used by server-to-h2 notifications.

**Q: What is p95 latency?**  
A: The 95th percentile latency; 95% of measured recipient ACK latencies are at or below that value.

**Q: Is application delivery loss the same as raw packet loss?**  
A: No. It is based on expected subscriber deliveries and ACKs. Raw packet loss requires packet-level counters or packet capture.

## 9. Limitations to state honestly

- The topology contains one switch and one path; it does not implement alternate-path rerouting after a link failure.
- The controller uses a threshold-based utilization heuristic, not a production traffic-engineering algorithm.
- UDP ACK/retry improves application reliability but cannot guarantee exactly-once delivery.
- The event channel is intended for an isolated Mininet lab. A real deployment would need stronger authentication and replay protection.
- Report only performance values generated on the actual Mininet VM.
