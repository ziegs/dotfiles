#!/usr/bin/env python3
"""Fallback click handler for non-actionable Mako notifications.

Looks up the notification's desktop-entry / app-name via `makoctl list -j`,
switches to and focuses the matching Sway window (if any), and dismisses the
notification. Actionable notifications use Mako's native `invoke-default-action`
so apps keep a real xdg-activation-v1 token and can open the exact thread/tab.
"""

from __future__ import annotations

import json
import subprocess
import sys


def unwrap(val):
    if isinstance(val, dict) and "data" in val and len(val) <= 2:
        return val["data"]
    return val


def load_notifications() -> list[dict]:
    proc = subprocess.run(
        ["makoctl", "list", "-j"],
        capture_output=True,
        text=True,
        check=False,
        timeout=3,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    raw = json.loads(proc.stdout)
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        data = raw.get("data", [])
        if data and isinstance(data[0], list):
            return data[0]
        if isinstance(data, list):
            return data
    return []


def iter_windows(node: dict):
    is_leaf = not node.get("nodes") and not node.get("floating_nodes")
    if is_leaf and (node.get("app_id") or node.get("window_properties") or node.get("pid")):
        yield node
    for key in ("nodes", "floating_nodes"):
        for child in node.get(key, ()):
            yield from iter_windows(child)


def find_best_con_id(tree: dict, needles: list[str]) -> int | None:
    cleaned = [n.strip().lower() for n in needles if n and n.strip()]
    if not cleaned:
        return None

    best: tuple[int, int] | None = None
    for win in iter_windows(tree):
        con_id = win.get("id")
        if con_id is None:
            continue
        props = win.get("window_properties") or {}
        identifiers = [
            (win.get("app_id") or "").lower(),
            (props.get("class") or "").lower(),
            (props.get("instance") or "").lower(),
        ]
        title = (win.get("name") or "").lower()

        score = 0
        for needle in cleaned:
            if any(ident == needle for ident in identifiers if ident):
                score = max(score, 3)
            elif any(needle in ident or ident in needle for ident in identifiers if ident):
                score = max(score, 2)
            elif title and needle in title:
                score = max(score, 1)

        if score > 0 and (best is None or score > best[0]):
            best = (score, con_id)
            if score == 3:
                break

    return best[1] if best is not None else None


def main() -> int:
    if len(sys.argv) < 2:
        return 1
    notif_id = sys.argv[1]

    needles: list[str] = []
    try:
        for item in load_notifications():
            if str(unwrap(item.get("id", ""))) == str(notif_id):
                needles.append(str(unwrap(item.get("desktop-entry", "")) or ""))
                needles.append(str(unwrap(item.get("app-name", "")) or ""))
                break

        if any(n.strip() for n in needles):
            proc = subprocess.run(
                ["swaymsg", "-t", "get_tree"],
                capture_output=True,
                text=True,
                check=False,
                timeout=3,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                con_id = find_best_con_id(json.loads(proc.stdout), needles)
                if con_id is not None:
                    subprocess.run(
                        ["swaymsg", f"[con_id={con_id}] focus"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                        timeout=3,
                    )
    finally:
        subprocess.run(
            ["makoctl", "dismiss", "-n", str(notif_id)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=3,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
