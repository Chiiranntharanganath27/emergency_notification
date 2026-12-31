# Emergency Notification Network

A UDP-based emergency notification system integrated with an OpenFlow 1.3 SDN controller and a Mininet/OVS network. The application supports multiple subscribers, registration, notification delivery, acknowledgements, retries, and an optional control-panel UI. The SDN controller learns MAC addresses, classifies application traffic, assigns OVS queues, monitors egress utilization, and reacts to emergency start/end events from the server.

> **Scope and honesty:** the supplied topology is a single-switch topology. It demonstrates dynamic QoS policy changes and traffic filtering, not alternate-path routing or link-failure rerouting. Performance numbers must be generated on the target Mininet VM; this repository intentionally does not contain fabricated results.

## 1. Architecture

```mermaid
flowchart LR
    S[UDP Notification Server<br/>h1 / 10.0.0.1] -->|UDP 5001 emergency<br/>UDP 5002 normal| SW[OVS s1<br/>OpenFlow 1.3]
    SW --> C1[Subscriber h2]
    SW --> C2[Subscriber h3]
    SW --> C3[Subscriber h4]
    C1 -->|ACK UDP 5000| S
    C2 -->|ACK UDP 5000| S
    C3 -->|ACK UDP 5000| S
    S -.->|Emergency START / END<br/>UDP broadcast 5999| SW
    SW <--> OC[OS-Ken controller]
    OC -->|Flow rules + queue actions| SW
    F[Background traffic h4] -->|UDP 6000 to h2| SW
```

### Components

| File | Responsibility |
|---|---|
| `src/server.py` | UDP server, registration, broadcast, ACK tracking, retry and delivery status |
| `src/client.py` | UDP subscriber, separate emergency/normal receive sockets, duplicate suppression and ACK |
| `src/controller.py` | Dynamic OpenFlow 1.3 controller, source validation, queue classification, utilization monitoring and app-event handling |
| `src/controller_static.py` | Plain learning-switch baseline for comparison |
| `src/config.py` | Ports, IP addresses, retry and SDN thresholds |
| `scripts/mininet_topology.py` | Four-host, one-switch topology and OVS HTB queues |
| `scripts/control_panel.py` | Browser-based control panel for controller, topology, clients and background load |
| `scripts/host_server.py`, `scripts/host_client.py` | Structured process wrappers used by the control panel |
| `scripts/probe_server.py` | Mininet end-to-end notification benchmark probe |
| `scripts/run_experiment.py` | Runs static-vs-dynamic experiments at multiple background loads |
| `scripts/plot_comparison.py` | Plots the generated comparison CSV |
| `scripts/performance_benchmark.py` | Separate local subscriber scalability benchmark |
| `scripts/flood.py` | Generates UDP background traffic |
| `scripts/auto_demo.py`, `scripts/demo_server.py`, `scripts/one_command_demo.py` | Automated three-subscriber demonstration; one-command wrapper starts/stops OS-Ken too |
| `src/web_ui.py`, `webui.py` | Standalone notification web dashboard |
| `tests/` | Automated application reliability tests |
| `docs/REPORT_AND_VIVA.md` | Report outline, design rationale, experiment table and viva notes |
| `scripts/unauthorized_test.py` | Sends a deliberately unauthorized emergency datagram for the security scenario |

## 2. Topology

| Node | Address | Role |
|---|---|---|
| h1 | `10.0.0.1/24` | Notification server |
| h2 | `10.0.0.2/24` | Subscriber 1 / congestion destination |
| h3 | `10.0.0.3/24` | Subscriber 2 / optional flood source |
| h4 | `10.0.0.4/24` | Subscriber 3 / flood source |
| s1 | OpenFlow 1.3 | OVS learning switch |

Each host has a 10 Mbps, 2 ms link to s1. The OVS HTB queues are configured on switch ports. Queue IDs are:

| Queue | Meaning | Configuration |
|---|---|---|
| 0 | Background / demoted traffic | max 10 Mbps; no guaranteed minimum |
| 1 | Emergency and control | min 8 Mbps, max 10 Mbps |
| 2 | Normal notifications | min 2 Mbps, max 10 Mbps |

HTB minimum rates are guarantees under contention, not a promise that every individual flow will reach that throughput. Validate actual queue counters and measurements before making performance claims.

## 3. UDP protocol

All application messages are UTF-8 UDP datagrams.

| Direction | Format | Purpose |
|---|---|---|
| Client → server | `REGISTER|name|emergency_port|normal_port` | Register subscriber and listening ports |
| Server → client | `REGISTERED` | Registration response |
| Server → client | `EMERGENCY|id|message` | Emergency notification |
| Server → client | `NORMAL|id|message` | Normal notification |
| Client → server | `ACK|name|id` | Acknowledge notification |
| Client → server | `UNREGISTER|name` | Remove subscriber |
| Server → client | `SERVER_SHUTDOWN` | Notify client during server shutdown |
| Server → switch/controller | JSON `{"event":"EMERGENCY_START","id":...}` or `EMERGENCY_END` on UDP 5999 | Change SDN policy |

The server captures the expected subscriber set when a notification is created. ACKs are accepted only from the registered control-socket address and only for subscribers in that captured set. Retries are sent only to subscribers that have not ACKed. Client-side duplicate suppression prevents a retransmitted notification from being displayed twice while still allowing the client to ACK it again.

## 4. Traffic policy

| Traffic | UDP destination | Source validation | Queue / action | Flow priority |
|---|---:|---|---|---:|
| Emergency | 5001 | Must originate from `10.0.0.1`; otherwise dropped | Queue 1 | 300 |
| Normal | 5002 | Server traffic receives normal classification | Queue 2, or queue 0 during emergency/congestion | 200 |
| Control / ACK | 5000 | Forwarded as control traffic | Queue 1 | 250 |
| Background | 6000 | Classified as background | Queue 0; remains queue 0 under emergency/congestion | 50 |
| Other UDP | Other | No special privilege | Default forwarding | 10 |

The controller polls OpenFlow port statistics. It uses egress transmit-byte deltas to estimate Mbps, applies a high threshold to enter congestion and a lower recovery threshold to leave it (hysteresis), and flushes affected normal/background flows so that subsequent packets receive the updated queue action. Emergency application events also flush these flows so the emergency policy takes effect immediately. A safety timeout prevents an abandoned emergency event from leaving the policy active forever.

The application signal is sent only by the server. The controller accepts UDP 5999 signalling only when its source IP is `10.0.0.1`. Emergency traffic from another source is explicitly dropped rather than granted the high-priority queue.

## 5. Setup (Ubuntu VM)

Install system packages:

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip mininet openvswitch-switch iperf3 xterm git
```

Create and activate a virtual environment, then install dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Check the environment:

```bash
python scripts/verify_environment.py
python -m pytest -q
```

The full SDN demonstration requires Linux, Mininet, OVS, and OS-Ken. Run commands from the repository root. If the `osken-manager` executable is inside the virtual environment, activate that environment before starting the controller.

## 6. Run the interactive Mininet demonstration

Terminal 1 — start the controller:

```bash
source .venv/bin/activate
PYTHONPATH=. osken-manager src/controller.py
```

Terminal 2 — start the topology:

```bash
sudo -E env "PATH=$PATH" python3 scripts/mininet_topology.py
```

At the Mininet CLI:

```text
pingall
h1 python3 -u server.py
h2 python3 -u client.py --name Client1
h3 python3 -u client.py --name Client2
h4 python3 -u client.py --name Client3
```

Send an emergency or normal notification from the server menu. Confirm that all clients receive the message and that the server records ACKs. Use `Ctrl+C` to stop the server/clients, then `exit` at the Mininet prompt.

Inspect the switch:

```text
sh ovs-ofctl -O OpenFlow13 dump-flows s1
sh ovs-ofctl -O OpenFlow13 dump-ports s1
sh ovs-ofctl -O OpenFlow13 queue-stats s1
```

## 7. Control panel

Full mode (Mininet + controller):

```bash
sudo -E env "PATH=$PATH" python3 scripts/control_panel.py
```

Open `http://localhost:8080` in the VM browser. Start the controller, start the network, start the applications, then send notifications. Use the background-load control to create traffic from h4 to h2, which shares the h2 egress path with server-to-h2 notifications. To demonstrate source validation, run `h4 python3 scripts/unauthorized_test.py`; the controller should log the rejected source and h2 should not display the forged alert.

Simulation mode (application UI only; no Mininet or SDN):

```bash
python3 scripts/control_panel.py --sim
```

Simulation mode is useful for checking the interface, but it is not evidence of SDN integration or network performance.

## 8. Automated demo

With the controller running in another terminal:

```bash
sudo -E env "PATH=$PATH" python3 scripts/auto_demo.py
```

This creates the Mininet topology, configures queues, launches three clients, sends normal and emergency notifications, prints client logs, and displays the OpenFlow flow table.

### One-command demo

For the simplest full demonstration, activate the project virtual environment and run:

```bash
sudo -E env "PATH=$PATH" python3 scripts/one_command_demo.py
```

This starts OS-Ken, waits for its OpenFlow listener, runs the three-client Mininet demo, and cleans up the controller and Mininet state afterward. It writes `logs_one_command_controller.txt` for controller diagnostics.

## 9. Test cases

| ID | Test | Expected result |
|---|---|---|
| T1 | Register multiple subscribers | Each valid subscriber receives `REGISTERED` |
| T2 | Send normal notification | All registered subscribers receive `NORMAL` and ACK |
| T3 | Send emergency notification | All subscribers receive `EMERGENCY` and ACK |
| T4 | Duplicate notification datagram | Client does not display it twice, but sends ACK again |
| T5 | ACK from unknown name/address | Server rejects the ACK |
| T6 | Subscriber does not ACK | Server retries only missing subscribers, then marks delivery failed after retry limit |
| T7 | Emergency event reaches controller | Controller refreshes normal/background flows and prioritizes emergency traffic |
| T8 | Emergency packet from non-server IP | Controller drops it and logs `UNAUTHORIZED_EMERGENCY_SOURCE` |
| T9 | Background traffic h4 → h2 | Egress utilization can trigger congestion policy; normal/background flows are refreshed |
| T10 | Congestion subsides | Lower recovery threshold clears congestion state and refreshes flows |

Run the automated application tests:

```bash
python -m pytest -q
```

## 10. Performance evaluation

### A. Static vs dynamic SDN under Mininet congestion

Run from the repository root in the Ubuntu VM with Mininet, OVS and OS-Ken available:

```bash
sudo -E env "PATH=$PATH" python3 scripts/run_experiment.py --loads 0 3 6 10 --n 20
```

The script runs a plain learning-switch baseline and the dynamic controller for each background-load level. It creates `results/sdn_vs_static.csv` and controller/flow logs under `logs/`.

Generate comparison graphs:

```bash
python3 scripts/plot_comparison.py
```

The experiment measures notification delivery percentage, per-recipient ACK latency (average and p95), and retransmissions. It also records how many recipients ACKed versus the expected recipient count; this is an **application delivery-loss proxy**, not a packet-level capture of every UDP datagram. For a strict packet-loss claim, supplement with packet capture or sequence-numbered UDP receiver counters.

Repeat the experiment at least three times if time permits. Report the actual CSV values, not assumed improvements. Compare emergency latency under idle and congested conditions for both controllers.

### B. Local subscriber scalability (not an SDN benchmark)

```bash
python3 scripts/performance_benchmark.py
```

This tests the local UDP application with increasing subscriber counts. It does not measure Mininet, OVS queues, or the SDN controller.

## 11. Evidence to include in the final report

Capture screenshots or retain output for:
1. Mininet topology and successful `pingall`.
2. OS-Ken switch connection.
3. `dump-flows` showing emergency, normal, control and background classifications.
4. `queue-stats` before/during load.
5. Three clients registered and receiving notifications.
6. ACK/delivery status from the server.
7. Controller JSONL events showing `EMERGENCY_MODE_ON/OFF`, `CONGESTION_ON/OFF`, and rejected unauthorized emergency sources.
8. Static-vs-dynamic CSV and generated comparison graph.
9. Test output from `python -m pytest -q`.

Do not insert made-up measurements. Commit the actual `results/*.csv`, graphs, and selected logs after running the experiments.

## 12. Report and viva preparation

See [`docs/REPORT_AND_VIVA.md`](docs/REPORT_AND_VIVA.md) for the report structure, design rationale, flow table, experiment methodology, fill-in results table, test checklist and module-wise viva answers.

## 13. Known limitations

- UDP itself is best-effort. Application ACKs and retries improve reliability but do not provide exactly-once delivery.
- The current topology has one switch and one path. It does not demonstrate link-failure rerouting.
- The controller's congestion decision is based on switch egress byte-rate estimates. It is a project heuristic, not a production congestion controller.
- The application event signal is a UDP broadcast intercepted by the OpenFlow controller. It is intended for the isolated Mininet lab network and should be authenticated more strongly before use outside the lab.
- The performance comparison must be run in the target VM. Loopback benchmark values must not be presented as Mininet/SDN results.

## 14. Team contribution notes (edit to match actual work)

- UDP application: server/client protocol, registration, notifications, ACK handling and retry logic.
- SDN/network control: OpenFlow controller, traffic classification, QoS queues, congestion monitoring and application-to-controller signalling.
- Testing/evaluation: Mininet scenarios, baseline comparison, metrics, graphs and reproducibility evidence.

Each team member should be able to explain the full end-to-end flow and their own implementation decisions during the individual viva.
