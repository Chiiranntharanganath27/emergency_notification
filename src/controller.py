"""Dynamic OpenFlow 1.3 controller for Emergency Notification Network."""
import eventlet
eventlet.monkey_patch()

import json
import os
import time

from os_ken.base import app_manager
from os_ken.controller import ofp_event
from os_ken.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER, set_ev_cls
from os_ken.lib import hub
from os_ken.lib.packet import packet, ethernet, ipv4, udp
from os_ken.ofproto import ofproto_v1_3

from src.config import (
    SERVER_IP, EMERGENCY_PORT, NORMAL_PORT, BACKGROUND_PORT, SERVER_PORT,
    CONGESTION_CHECK_INTERVAL, SDN_SIGNAL_PORT, FLOOD_RATE_THRESHOLD_MBPS,
    CONGESTION_RECOVERY_MBPS, EMERGENCY_HOLD_SECONDS,
)

EVENT_LOG = os.environ.get("SDN_EVENT_LOG", "logs/controller_events.jsonl")
ETH_TYPE_IP = 0x0800
IP_PROTO_UDP = 17


class EmergencyController(app_manager.OSKenApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mac_to_port = {}
        self.datapaths = {}
        self.port_samples = {}          # (dpid, port) -> (tx_bytes, timestamp)
        self.congested_ports = set()    # egress ports with high measured utilization
        self.blocked_ports = {}
        self.active_emergencies = set()
        self.emergency_deadline = 0.0
        self.monitor_thread = hub.spawn(self._monitor_loop)

    @property
    def emergency_active(self):
        return bool(self.active_emergencies) or time.monotonic() < self.emergency_deadline

    def log_event(self, event, **fields):
        record = {"time": round(time.time(), 3), "event": event, **fields}
        self.logger.info("EVENT %s", record)
        try:
            os.makedirs(os.path.dirname(EVENT_LOG) or ".", exist_ok=True)
            with open(EVENT_LOG, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record) + "\n")
        except OSError:
            self.logger.exception("Could not write SDN event log")

    def add_flow(self, dp, priority, match, actions, idle_timeout=60, hard_timeout=0):
        parser, ofp = dp.ofproto_parser, dp.ofproto
        instructions = [parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, actions)]
        dp.send_msg(parser.OFPFlowMod(
            datapath=dp, priority=priority, match=match, instructions=instructions,
            idle_timeout=idle_timeout, hard_timeout=hard_timeout,
        ))

    def delete_udp_flows(self, dp, ports):
        parser, ofp = dp.ofproto_parser, dp.ofproto
        for udp_port in ports:
            dp.send_msg(parser.OFPFlowMod(
                datapath=dp, command=ofp.OFPFC_DELETE,
                out_port=ofp.OFPP_ANY, out_group=ofp.OFPG_ANY,
                match=parser.OFPMatch(eth_type=ETH_TYPE_IP, ip_proto=IP_PROTO_UDP,
                                      udp_dst=udp_port),
            ))

    def _apply_state_change(self, reason):
        # Existing learned UDP flows otherwise retain stale queue actions.
        for dp in list(self.datapaths.values()):
            self.delete_udp_flows(dp, (NORMAL_PORT, BACKGROUND_PORT))
        self.log_event("POLICY_REFRESH", emergency=self.emergency_active,
                       congested=[{"dpid": d, "port": p} for d, p in sorted(self.congested_ports)],
                       reason=reason)

    def handle_app_signal(self, payload):
        try:
            message = json.loads(payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self.log_event("INVALID_APP_SIGNAL")
            return
        event = message.get("event")
        message_id = str(message.get("id", "unknown"))
        if event == "EMERGENCY_START":
            was_active = self.emergency_active
            self.active_emergencies.add(message_id)
            self.emergency_deadline = time.monotonic() + EMERGENCY_HOLD_SECONDS
            if not was_active:
                self._apply_state_change("application emergency start")
            self.log_event("EMERGENCY_MODE_ON", message_id=message_id,
                           active_count=len(self.active_emergencies))
        elif event == "EMERGENCY_END":
            self.active_emergencies.discard(message_id)
            if not self.emergency_active:
                self._apply_state_change("all emergency notifications acknowledged")
                self.log_event("EMERGENCY_MODE_OFF", message_id=message_id)

    def _request_port_stats(self, dp):
        dp.send_msg(dp.ofproto_parser.OFPPortStatsRequest(
            dp, 0, dp.ofproto.OFPP_ANY
        ))

    def _monitor_loop(self):
        while True:
            if self.emergency_deadline and time.monotonic() >= self.emergency_deadline:
                if self.active_emergencies:
                    self.log_event("EMERGENCY_SIGNAL_TIMEOUT",
                                   expired_ids=sorted(self.active_emergencies))
                    self.active_emergencies.clear()
                self.emergency_deadline = 0.0
                self._apply_state_change("emergency safety timeout")
                self.log_event("EMERGENCY_MODE_OFF", reason="safety timeout")
            for dp in list(self.datapaths.values()):
                try:
                    self._request_port_stats(dp)
                except Exception:
                    self.logger.exception("Port stats request failed")
            hub.sleep(CONGESTION_CHECK_INTERVAL)

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features_handler(self, ev):
        dp = ev.msg.datapath
        self.datapaths[dp.id] = dp
        p, o = dp.ofproto_parser, dp.ofproto
        self.add_flow(dp, 0, p.OFPMatch(),
                      [p.OFPActionOutput(o.OFPP_CONTROLLER, o.OFPCML_NO_BUFFER)],
                      idle_timeout=0)
        self._request_port_stats(dp)
        self.logger.info("Switch connected: %s", dp.id)

    @set_ev_cls(ofp_event.EventOFPPortStatsReply, MAIN_DISPATCHER)
    def port_stats_reply_handler(self, ev):
        dp = ev.msg.datapath
        now = time.monotonic()
        changed = False
        for stat in ev.msg.body:
            port = stat.port_no
            if port >= 0xffffff00:
                continue
            key = (dp.id, port)
            previous = self.port_samples.get(key)
            self.port_samples[key] = (stat.tx_bytes, now)
            if not previous:
                continue
            elapsed = now - previous[1]
            if elapsed <= 0:
                continue
            delta = max(0, stat.tx_bytes - previous[0])
            rate_mbps = delta * 8 / elapsed / 1_000_000
            was_congested = key in self.congested_ports
            congested = (rate_mbps >= CONGESTION_RECOVERY_MBPS if was_congested
                         else rate_mbps >= FLOOD_RATE_THRESHOLD_MBPS)
            if congested != was_congested:
                if congested:
                    self.congested_ports.add(key)
                    self.log_event("CONGESTION_ON", dpid=dp.id, port=port,
                                   tx_mbps=round(rate_mbps, 2))
                else:
                    self.congested_ports.discard(key)
                    self.log_event("CONGESTION_OFF", dpid=dp.id, port=port,
                                   tx_mbps=round(rate_mbps, 2))
                changed = True
        if changed:
            self._apply_state_change("egress utilization threshold crossed")

    def _install_flood_guard(self, dp, in_port, rate):
        p = dp.ofproto_parser
        # Only suppress background datagrams from the offending ingress port.
        match = p.OFPMatch(in_port=in_port, eth_type=ETH_TYPE_IP,
                          ip_proto=IP_PROTO_UDP, udp_dst=BACKGROUND_PORT)
        dp.send_msg(p.OFPFlowMod(
            datapath=dp, priority=220, match=match, instructions=[],
            hard_timeout=FLOOD_BLOCK_SECONDS,
        ))
        self.log_event("BACKGROUND_FLOOD_GUARDED", dpid=dp.id, in_port=in_port,
                       measured_mbps=round(rate, 2), duration=FLOOD_BLOCK_SECONDS)

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in_handler(self, ev):
        msg, dp = ev.msg, ev.msg.datapath
        p, o = dp.ofproto_parser, dp.ofproto
        in_port = msg.match["in_port"]
        pkt = packet.Packet(msg.data)
        eth = pkt.get_protocol(ethernet.ethernet)
        if eth is None:
            return
        ip_pkt = pkt.get_protocol(ipv4.ipv4)
        udp_pkt = pkt.get_protocol(udp.udp)

        # Learn source MAC and determine output.
        table = self.mac_to_port.setdefault(dp.id, {})
        table[eth.src] = in_port
        out_port = table.get(eth.dst, o.OFPP_FLOOD)

        # App events are broadcast by h1 and consumed here (never sent to clients).
        if ip_pkt and udp_pkt and udp_pkt.dst_port == SDN_SIGNAL_PORT:
            if ip_pkt.src == SERVER_IP:
                payload = pkt.protocols[-1]
                if isinstance(payload, (bytes, bytearray)):
                    self.handle_app_signal(bytes(payload))
            else:
                self.log_event("REJECTED_APP_SIGNAL", source=ip_pkt.src)
            return

        # Enforce the trusted emergency source before destination learning.
        # Otherwise the first packet to an unknown/broadcast destination could
        # be flooded before the ordinary classification branch is reached.
        if ip_pkt and udp_pkt and udp_pkt.dst_port == EMERGENCY_PORT and ip_pkt.src != SERVER_IP:
            self.log_event("UNAUTHORIZED_EMERGENCY_SOURCE", source=ip_pkt.src,
                           destination=ip_pkt.dst, in_port=in_port)
            drop_match = p.OFPMatch(
                in_port=in_port, eth_type=ETH_TYPE_IP, ip_proto=IP_PROTO_UDP,
                udp_dst=EMERGENCY_PORT, ipv4_src=ip_pkt.src,
            )
            self.add_flow(dp, 400, drop_match, [], idle_timeout=0, hard_timeout=30)
            dp.send_msg(p.OFPPacketOut(
                datapath=dp, buffer_id=msg.buffer_id, in_port=in_port, actions=[],
                data=msg.data if msg.buffer_id == o.OFP_NO_BUFFER else None))
            return

        if ip_pkt and udp_pkt and out_port != o.OFPP_FLOOD:
            queue_id = None
            priority = 10
            src_is_server = ip_pkt.src == SERVER_IP
            if udp_pkt.dst_port == EMERGENCY_PORT and src_is_server:
                traffic = "EMERGENCY"
                queue_id, priority = 1, 300
            elif udp_pkt.dst_port == NORMAL_PORT and src_is_server:
                traffic, queue_id, priority = "NORMAL", 2, 200
            elif udp_pkt.dst_port == SERVER_PORT:
                traffic, queue_id, priority = "CONTROL", 1, 250
            elif udp_pkt.dst_port == BACKGROUND_PORT:
                traffic, queue_id, priority = "BACKGROUND", 0, 50
            else:
                traffic = "OTHER"

            if traffic == "UNAUTHORIZED":
                actions = []  # explicit drop
            else:
                if traffic in ("NORMAL", "BACKGROUND") and (
                    self.emergency_active or (dp.id, out_port) in self.congested_ports
                ):
                    queue_id = 0
                actions = []
                if queue_id is not None:
                    actions.append(p.OFPActionSetQueue(queue_id))
                actions.append(p.OFPActionOutput(out_port))

            match_fields = dict(in_port=in_port, eth_dst=eth.dst,
                                eth_type=ETH_TYPE_IP, ip_proto=IP_PROTO_UDP,
                                udp_dst=udp_pkt.dst_port, ipv4_src=ip_pkt.src)
            self.add_flow(dp, priority, p.OFPMatch(**match_fields), actions)
            self.logger.info("%s src=%s dst_port=%s out=%s queue=%s priority=%s",
                             traffic, ip_pkt.src, udp_pkt.dst_port, out_port,
                             queue_id, priority)
            self.log_event("CLASSIFIED", traffic=traffic, source=ip_pkt.src,
                           destination=ip_pkt.dst, udp_dst=udp_pkt.dst_port,
                           out_port=out_port, queue=queue_id, priority=priority)
            # Packet-in packet must follow the same actions as future packets.
            dp.send_msg(p.OFPPacketOut(
                datapath=dp, buffer_id=msg.buffer_id, in_port=in_port,
                actions=actions,
                data=msg.data if msg.buffer_id == o.OFP_NO_BUFFER else None))
            return

        actions = [p.OFPActionOutput(out_port)]
        dp.send_msg(p.OFPPacketOut(
            datapath=dp, buffer_id=msg.buffer_id, in_port=in_port, actions=actions,
            data=msg.data if msg.buffer_id == o.OFP_NO_BUFFER else None))
