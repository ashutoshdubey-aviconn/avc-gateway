"""
MQTT topic parsing.

Topic layout (same as the legacy ``wareApp/tasks.py`` on ``main``)::

    /<prefix>/<app>/<location_id>/<gateway_id>/<direction>/<message_for>/<subtype>
      [1]      [2]     [3]           [4]          [5]          [6]          [7]

Indexes above are for ``topic.split("/")`` with the leading empty element.
``msg_type`` is always ``message_for.split("_")``, e.g.
``METER_1_2_3_4_1_0`` -> ``["METER", "1", "2", "3", "4", "1", "0"]``,
``sync`` -> ``["sync"]``, ``remoteAccess`` -> ``["remoteAccess"]``.
"""

from typing import List, Optional, TypedDict


class ParsedTopic(TypedDict, total=False):
    parts: List[str]
    location_id: Optional[int]
    gateway_id: Optional[str]
    message_for: Optional[str]
    msg_subtype: Optional[str]
    msg_type: List[str]


def normalize_payload(payload: bytes | bytearray | str | object) -> str:
    if payload is None:
        return ""
    if isinstance(payload, (bytes, bytearray)):
        try:
            return payload.decode("utf-8", errors="replace")
        except Exception:
            return payload.decode("latin-1", errors="replace")
    try:
        if isinstance(payload, memoryview):
            return payload.tobytes().decode("utf-8", errors="replace")
    except Exception:
        pass
    return str(payload)


def parse_mqtt_topic(topic: Optional[str]) -> ParsedTopic:
    if not topic:
        return {"parts": [], "msg_type": []}

    raw = topic.strip()
    if not raw.strip("/"):
        return {"parts": [], "msg_type": []}

    # Keep legacy indexing: topics start with "/", so element 0 is empty.
    if not raw.startswith("/"):
        raw = "/" + raw
    parts = raw.split("/")
    parsed: ParsedTopic = {"parts": parts, "msg_type": []}

    loc_id: Optional[int] = None
    if len(parts) > 3 and parts[3].isdigit():
        loc_id = int(parts[3])
    parsed["location_id"] = loc_id
    parsed["gateway_id"] = parts[4] if len(parts) > 4 else None

    message_for = parts[6] if len(parts) > 6 else None
    parsed["message_for"] = message_for
    parsed["msg_subtype"] = parts[7] if len(parts) > 7 else None
    parsed["msg_type"] = message_for.split("_") if message_for else []

    return parsed
