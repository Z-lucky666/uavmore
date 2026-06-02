from __future__ import annotations

import argparse
import socket
import time
from typing import Callable

from pymavlink.dialects.v20 import common as mavlink2

from security_uav_auth import (
    AUTH_CHALLENGE_TYPE,
    AUTH_RESULT_TYPE,
    AUTH_RESPONSE_TYPE,
    build_data64,
    build_response_payload,
    extract_auth_payload,
    parse_challenge_payload,
    parse_result_payload,
)

COMPANION_COMPONENT_ID = getattr(mavlink2, "MAV_COMP_ID_ONBOARD_COMPUTER", 191)


def create_parser() -> mavlink2.MAVLink:
    parser = mavlink2.MAVLink(None)
    parser.robust_parsing = True
    return parser


def parse_messages(parser: mavlink2.MAVLink, data: bytes) -> list:
    messages = []
    for value in data:
        try:
            msg = parser.parse_char(bytes([value]))
        except Exception:
            continue
        if msg is not None and msg.get_type() != "BAD_DATA":
            messages.append(msg)
    return messages


def build_heartbeat(mav: mavlink2.MAVLink) -> bytes:
    msg = mavlink2.MAVLink_heartbeat_message(
        mavlink2.MAV_TYPE_ONBOARD_CONTROLLER,
        mavlink2.MAV_AUTOPILOT_INVALID,
        0,
        0,
        0,
        3,
    )
    return msg.pack(mav)


def handle_proxy_bytes(data: bytes, parser: mavlink2.MAVLink, mav: mavlink2.MAVLink, password: str, send_reply: Callable[[bytes], None]) -> bool:
    handled = False
    for msg in parse_messages(parser, data):
        matched, payload = extract_auth_payload(msg, AUTH_CHALLENGE_TYPE)
        if matched:
            handled = True
            challenge = parse_challenge_payload(payload, password)
            if challenge is None:
                print("[uav-more companion] invalid challenge payload")
                continue
            encrypted_response = build_response_payload(challenge.nonce, password, challenge.session_id)
            send_reply(build_data64(mav, AUTH_RESPONSE_TYPE, encrypted_response))
            protocol = "UAV-Lock v1.0" if not challenge.legacy else "legacy"
            print(f"[uav-more companion] challenge answered by companion {protocol} SM4+SM3")
            continue
        result_matched, result_payload = extract_auth_payload(msg, AUTH_RESULT_TYPE)
        if result_matched:
            handled = True
            result = parse_result_payload(result_payload, password)
            if result is not None:
                status = "accepted" if result.accepted else "rejected"
                print(f"[uav-more companion] auth result received status={status}")
    return handled


def run_udp(args: argparse.Namespace) -> None:
    bind_addr = (args.host, args.local_port)
    proxy_addr = (args.proxy_host, args.proxy_port)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(bind_addr)
    sock.settimeout(0.2)

    mav = mavlink2.MAVLink(None, srcSystem=args.system_id, srcComponent=args.component_id)
    parser = create_parser()
    last_heartbeat = 0.0

    print(f"[uav-more companion] sysid={args.system_id} compid={args.component_id}")
    print(f"[uav-more companion] bind={args.host}:{args.local_port} proxy={args.proxy_host}:{args.proxy_port}")
    print("[uav-more companion] waiting for UAV-Lock v1.0 challenge...")

    while True:
        now = time.time()
        if args.heartbeat and now - last_heartbeat >= args.heartbeat_interval:
            sock.sendto(build_heartbeat(mav), proxy_addr)
            last_heartbeat = now
        try:
            data, addr = sock.recvfrom(4096)
        except socket.timeout:
            continue
        handle_proxy_bytes(data, parser, mav, args.password, lambda packet: sock.sendto(packet, proxy_addr))


def run_serial(args: argparse.Namespace) -> None:
    try:
        import serial
    except ImportError as exc:
        raise RuntimeError("serial transport requires pyserial: pip install pyserial") from exc
    if not args.serial_port:
        raise RuntimeError("--serial-port is required when --transport serial")

    p900 = serial.Serial(args.serial_port, args.baudrate, timeout=0)
    fc = serial.Serial(args.fc_serial_port, args.fc_baudrate, timeout=0) if args.fc_serial_port else None
    mav = mavlink2.MAVLink(None, srcSystem=args.system_id, srcComponent=args.component_id)
    proxy_parser = create_parser()
    last_heartbeat = 0.0

    print(f"[uav-more companion] sysid={args.system_id} compid={args.component_id}")
    print(f"[uav-more companion] P900 serial={args.serial_port}:{args.baudrate}")
    if fc:
        print(f"[uav-more companion] FC serial={args.fc_serial_port}:{args.fc_baudrate}")
    else:
        print("[uav-more companion] FC serial disabled; auth-only mode")
    print("[uav-more companion] waiting for UAV-Lock v1.0 challenge...")

    def write_p900(packet: bytes) -> None:
        p900.write(packet)

    try:
        while True:
            now = time.time()
            if args.heartbeat and now - last_heartbeat >= args.heartbeat_interval:
                p900.write(build_heartbeat(mav))
                last_heartbeat = now

            proxy_data = p900.read(4096)
            if proxy_data:
                handled = handle_proxy_bytes(proxy_data, proxy_parser, mav, args.password, write_p900)
                if fc and not handled:
                    fc.write(proxy_data)

            if fc:
                fc_data = fc.read(4096)
                if fc_data:
                    p900.write(fc_data)

            time.sleep(0.002)
    finally:
        p900.close()
        if fc:
            fc.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="uav-more UAV-Lock companion auth node")
    parser.add_argument("--system-id", type=int, default=1)
    parser.add_argument("--component-id", type=int, default=COMPANION_COMPONENT_ID)
    parser.add_argument("--password", default="px4pass123")
    parser.add_argument("--transport", choices=("udp", "serial"), default="udp")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--local-port", type=int, default=14610)
    parser.add_argument("--proxy-host", default="127.0.0.1")
    parser.add_argument("--proxy-port", type=int, default=14500)
    parser.add_argument("--serial-port", default="")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--fc-serial-port", default="")
    parser.add_argument("--fc-baudrate", type=int, default=921600)
    parser.add_argument("--heartbeat", action="store_true")
    parser.add_argument("--heartbeat-interval", type=float, default=1.0)
    args = parser.parse_args()
    if args.transport == "serial":
        run_serial(args)
    else:
        run_udp(args)


if __name__ == "__main__":
    main()
