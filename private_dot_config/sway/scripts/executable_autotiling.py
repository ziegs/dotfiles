#!/usr/bin/env python3
"""Lightweight Hyprland-style dwindle autotiling daemon for Sway.

Zero external dependencies: speaks Sway's native binary IPC protocol over
$SWAYSOCK using separate sockets for event subscription and commands.
"""

import json
import os
import signal
import socket
import struct
import sys

IPC_MAGIC = b"i3-ipc"
IPC_HEADER_FMT = "<6sII"
IPC_HEADER_SIZE = struct.calcsize(IPC_HEADER_FMT)

IPC_RUN_COMMAND = 0
IPC_SUBSCRIBE = 2
IPC_GET_TREE = 4
EVENT_WINDOW = 0x80000003


def recv_exact(sock: socket.socket, size: int) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        chunk = sock.recv(size - len(buf))
        if not chunk:
            raise ConnectionError("Sway IPC socket closed")
        buf.extend(chunk)
    return bytes(buf)


def ipc_send(sock: socket.socket, msg_type: int, payload: str = "") -> None:
    data = payload.encode("utf-8")
    sock.sendall(struct.pack(IPC_HEADER_FMT, IPC_MAGIC, len(data), msg_type) + data)


def ipc_recv(sock: socket.socket) -> tuple[int, dict]:
    header = recv_exact(sock, IPC_HEADER_SIZE)
    magic, length, msg_type = struct.unpack(IPC_HEADER_FMT, header)
    if magic != IPC_MAGIC:
        raise ValueError(f"Invalid Sway IPC magic: {magic!r}")
    payload = recv_exact(sock, length)
    return msg_type, json.loads(payload.decode("utf-8"))


def find_focused_with_parent(node: dict, parent: dict | None = None):
    if node.get("focused"):
        return node, parent
    for key in ("nodes", "floating_nodes"):
        for child in node.get(key, ()):
            found = find_focused_with_parent(child, node)
            if found is not None:
                return found
    return None


def update_split(cmd_sock: socket.socket) -> None:
    ipc_send(cmd_sock, IPC_GET_TREE)
    _, tree = ipc_recv(cmd_sock)

    found = find_focused_with_parent(tree)
    if found is None:
        return

    focused, parent = found
    if parent is None:
        return

    # Skip floating windows, fullscreen windows, and intentional tabbed/stacked groups.
    if focused.get("type") == "floating_con" or parent.get("type") == "floating_con":
        return
    if focused.get("fullscreen_mode", 0) != 0:
        return
    if parent.get("layout") in ("tabbed", "stacked"):
        return

    rect = focused.get("rect") or {}
    width = rect.get("width", 0)
    height = rect.get("height", 0)
    if width <= 0 or height <= 0:
        return

    desired = "splith" if width > height else "splitv"
    if parent.get("layout") != desired:
        ipc_send(cmd_sock, IPC_RUN_COMMAND, desired)
        ipc_recv(cmd_sock)


def connect_ipc(sock_path: str) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(sock_path)
    return sock


def main() -> int:
    sock_path = os.environ.get("SWAYSOCK")
    if not sock_path:
        print("autotiling: SWAYSOCK is not set", file=sys.stderr)
        return 1

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    signal.signal(signal.SIGINT, lambda *_: sys.exit(0))

    event_sock = connect_ipc(sock_path)
    cmd_sock = connect_ipc(sock_path)

    try:
        ipc_send(event_sock, IPC_SUBSCRIBE, json.dumps(["window"]))
        _, resp = ipc_recv(event_sock)
        if not resp.get("success"):
            print("autotiling: failed to subscribe to window events", file=sys.stderr)
            return 1

        while True:
            msg_type, event = ipc_recv(event_sock)
            if msg_type == EVENT_WINDOW and event.get("change") in ("focus", "new", "move"):
                update_split(cmd_sock)
    except (ConnectionError, BrokenPipeError, OSError):
        return 0
    finally:
        event_sock.close()
        cmd_sock.close()


if __name__ == "__main__":
    raise SystemExit(main())
