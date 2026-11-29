"""ONVIF event topics: parse a camera's TopicSet and its notifications, pick one topic per event kind, and turn the
message stream into edges (start / end / moment). Pure functions, no I/O (docs/ONVIF_EVENTS_PLAN.md §3-§4).

Rules from the lab on 38 real cameras (docs/ONVIF_EVENTS_LAB.md):
- several topics report the same motion, and a camera may list a topic it never sends (ISIN-B05M031-N lists
  RuleEngine/CellMotionDetector/Motion but, unfiltered, sends only VideoSource/MotionAlarm; shah-ho-1 2026-11-24):
  listen to every offered motion topic and merge them: motion is on while any is on. Tamper and inputs keep one
  topic per kind (D5, revised);
- the first `Initialized` message only sets the starting state (its time can be weeks old: Q6); later ones count
  like `Changed` (the Illustra Flex4K reports every motion change as `Initialized`);
- Pro3/Pro4 resend unchanged values every 8-64 s: only changes count (Q7);
- PTZ position, health and recording topics are noise: never stored (D10, Q8).

Topic paths are written with canonical prefixes ("tns1:VideoSource/MotionAlarm") whatever prefix the camera used;
matching ignores the prefix.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from lxml import etree

from app.onvif.event_analytics import (ANALYTICS_KINDS, SKIP as ANALYTICS_SKIP, TRACKED_RULE_TOPICS, analytics_topics,
                                      classify, label as analytics_label, matcher_for)

NS = {
    "tt": "http://www.onvif.org/ver10/schema",
    "tev": "http://www.onvif.org/ver10/events/wsdl",
    "wsnt": "http://docs.oasis-open.org/wsn/b-2",
    "wstop": "http://docs.oasis-open.org/wsn/t-1",
    "wsa": "http://www.w3.org/2005/08/addressing",
    "wsa04": "http://schemas.xmlsoap.org/ws/2004/08/addressing",
}
# topic namespace URI -> canonical prefix (unknown URIs keep the camera's prefix)
PREFIXES = {
    "http://www.onvif.org/ver10/topics": "tns1",
    "http://www.axis.com/2009/event/topics": "tnsaxis",
    "http://www.hikvision.com/2011/event/topics": "tnshik",
    "http://www.dahua.com/2011/event/topics": "tnsdahua",
    "http://www.hanwha.com/onvif/event/topics": "tnssamsung",
    "http://www.samsungcctv.com/2011/event/topics": "tnssamsung",
    "http://www.uniview.com/ver10/topics": "tnsuniview",
    "http://www.boschsecurity.com/2013/event/topics": "tnsbosch",
    "http://www.tyco.com/2016/event/topics": "tnstyco",
    "http://www.illustracameras.com/event/topics": "tnsillustra",
    "http://www.americandynamics.net/onvif/topics": "tnsad",
}
_WSTOP_TOPIC = f"{{{NS['wstop']}}}topic"
_MESSAGE_DESCRIPTION = f"{{{NS['tt']}}}MessageDescription"

KINDS = ("motion", "tamper", "digital_input")  # the basic kinds: what "all kinds" (null) means (analytics plan A5)
ALL_KINDS = KINDS + ANALYTICS_KINDS  # + the camera's own analytics, opt-in per kind (event_analytics.py)
# Kinds whose offered topics are all listened to and merged into one on/off state (one camera = one picture).
# Tamper keeps ONE topic: the ISIN-B05M031-N copies its motion state into VideoSource/GlobalSceneChange, so merging
# would log a fake tamper with every motion. Inputs are one topic, tracked per input token.
MERGED = ("motion",)

# Known topics per kind, best first. Every one the camera offers is listened to (kind_topics); the first is the one
# shown as "the" topic (pick_topics, lab §5.3).
PRIORITY: dict[str, tuple[str, ...]] = {
    "motion": ("tns1:RuleEngine/CellMotionDetector/Motion",
               "tnsaxis:CameraApplicationPlatform/VMD/Camera1ProfileANY",
               "tns1:VideoSource/MotionAlarm",
               "tns1:RuleEngine/MotionDetector/Motion"),
    "tamper": ("tns1:RuleEngine/TamperDetector/Tamper",
               "tns1:VideoSource/GlobalSceneChange/ImagingService",
               "tns1:VideoSource/GlobalSceneChange/AnalyticsService",
               "tns1:VideoSource/TamperDetect"),
    "digital_input": ("tns1:Device/Trigger/DigitalInput",),
}
# Cameras whose topics are not in the lists above (other vendors): the first offered topic matching the kind.
FALLBACK: dict[str, str] = {
    "motion": r"motion|vmd",
    "tamper": r"tamper|scenechange|defocus|blurry|sabotage|videoblind|occlusion",
    "digital_input": r"digitalinput|device/trigger|/io/input|alarmin|inputport|externalinput",
}
# Never stored as events, not even with "store other camera events" (D10).
NEVER = re.compile(
    r"ptz|monitoring|healthmonitor|recordingconfig|recordinghistory|recordingjob|hardwarefailure|virtualinput|"
    r"processorusage|lastreboot|backup|configurationchanged|profilechanged|networkstatus|usermanagement|"
    r"/media/|relay|digitaloutput", re.I)

TRUE = {"true", "1", "active", "on", "yes", "alarm", "detected", "open"}
FALSE = {"false", "0", "inactive", "off", "no", "normal", "idle", "closed"}
STATE_NAMES = ("IsMotion", "State", "IsTamper", "LogicalState", "active", "Active", "Value", "IsInside", "Alarm",
               "Triggered", "IsActive")


def plain(path: str) -> str:
    """'tns1:VideoSource/MotionAlarm' -> 'videosource/motionalarm' (prefixes dropped, lower case)."""
    return re.sub(r"\b[A-Za-z0-9_-]+:", "", path).lower()


def _prefix_for(uri: str | None, fallback: str | None) -> str:
    return PREFIXES.get(uri or "", fallback or "ns")


# ---------------------------------------------------------------- TopicSet (GetEventProperties)


@dataclass
class TopicInfo:
    path: str  # canonical "tns1:RuleEngine/CellMotionDetector/Motion"
    is_property: bool  # stateful (Initialized / Changed / Deleted) or a pulse
    uri: str | None = None  # namespace of the first path element (for topic filters)
    data: list[str] = field(default_factory=list)  # data item names


def parse_topic_set(body: etree._Element) -> list[TopicInfo]:
    """GetEventPropertiesResponse body -> every leaf topic."""
    topic_set = body.find(".//wstop:TopicSet", NS)
    if topic_set is None:
        return []
    out: list[TopicInfo] = []

    def walk(el: etree._Element, parts: list[str], root: tuple[str, str | None] | None):
        for child in el:
            if not isinstance(child.tag, str) or child.tag == _MESSAGE_DESCRIPTION:
                continue
            q = etree.QName(child)
            here = root or (_prefix_for(q.namespace, child.prefix), q.namespace)
            path = parts + [q.localname]
            desc = child.find(_MESSAGE_DESCRIPTION)
            if child.get(_WSTOP_TOPIC) == "true" or desc is not None:
                data = desc.find("tt:Data", NS) if desc is not None else None
                out.append(TopicInfo(
                    path=f"{here[0]}:{'/'.join(path)}", uri=here[1],
                    is_property=desc is not None and desc.get("IsProperty") == "true",
                    data=[d.get("Name") for d in (data if data is not None else []) if isinstance(d.tag, str) and d.get("Name")]))
            walk(child, path, here)

    walk(topic_set, [], None)
    return out


def pick_topics(offered: list[TopicInfo], kinds=KINDS) -> dict[str, str]:
    """{kind: canonical topic path} for the wanted kinds the camera offers (one per kind)."""
    by_plain = {plain(t.path): t.path for t in offered}
    chosen: dict[str, str] = {}
    for kind in kinds:
        for want in PRIORITY.get(kind, ()):
            if plain(want) in by_plain:
                chosen[kind] = by_plain[plain(want)]
                break
        else:
            rx = FALLBACK.get(kind)
            for t in offered:
                p = plain(t.path)
                if rx and re.search(rx, p) and not NEVER.search(p):
                    chosen[kind] = t.path
                    break
    return chosen


def kind_topics(offered: list[TopicInfo], kinds=KINDS) -> dict[str, list[str]]:
    """{kind: offered topics}: for a merged kind every offered one (known ones in priority order, else the fallback
    matches); for the others only the first, as pick_topics."""
    by_plain = {plain(t.path): t.path for t in offered}
    out: dict[str, list[str]] = {}
    analytics = analytics_topics([t.path for t in offered], [k for k in kinds if k in ANALYTICS_KINDS])
    for kind in kinds:
        if kind in ANALYTICS_KINDS:
            if kind in analytics:
                out[kind] = analytics[kind]
            continue
        paths = [by_plain[plain(w)] for w in PRIORITY.get(kind, ()) if plain(w) in by_plain]
        if not paths and (rx := FALLBACK.get(kind)):
            paths = [t.path for t in offered if re.search(rx, plain(t.path)) and not NEVER.search(plain(t.path))]
        if paths:
            out[kind] = list(dict.fromkeys(paths)) if kind in MERGED else paths[:1]
    return out


def topics_text(topics: dict[str, list[str]]) -> dict[str, str]:
    """For the status / UI: {kind: "topic a, topic b"}."""
    return {k: ", ".join(v) for k, v in topics.items()}


def _paths(chosen: dict[str, str | list[str]]) -> list[str]:
    return [p for v in chosen.values() for p in ([v] if isinstance(v, str) else v)]


def offered_kinds(offered: list[TopicInfo]) -> list[str]:
    """Basic kinds first, then the analytics kinds the camera offers."""
    return list(pick_topics(offered, KINDS)) + list(analytics_topics([t.path for t in offered]))


def topic_filter(chosen: dict[str, str | list[str]], offered: list[TopicInfo]) -> str | None:
    """A ConcreteSet TopicExpression element for the chosen topics (cameras that honour it send less; we filter on
    our side anyway: lab Q5)."""
    if not chosen:
        return None
    uris = {t.path: t.uri for t in offered}
    decl: dict[str, str] = {}
    for path in _paths(chosen):
        prefix = path.split(":", 1)[0]
        uri = uris.get(path) or next((u for u, p in PREFIXES.items() if p == prefix), None)
        if not uri:
            return None
        decl[prefix] = uri
    xmlns = " ".join(f'xmlns:{p}="{u}"' for p, u in sorted(decl.items()))
    return (f'<wsnt:TopicExpression xmlns:wsnt="{NS["wsnt"]}" {xmlns} '
            f'Dialect="http://www.onvif.org/ver10/tev/topicExpression/ConcreteSet">'
            f'{"|".join(sorted(set(_paths(chosen))))}</wsnt:TopicExpression>')


# ---------------------------------------------------------------- notifications (PullMessages)


@dataclass
class Notification:
    topic: str  # canonical path
    utc_time: datetime | None  # camera clock
    operation: str | None  # Initialized / Changed / Deleted (properties); None = pulse
    source: dict
    data: dict
    state: bool | None  # on / off when the data carries such a value


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        v = value.strip().replace("Z", "+00:00")
        if "." in v:  # some cameras send 7 fraction digits
            head, frac = v.split(".", 1)
            digits = "".join(ch for ch in frac if ch.isdigit())
            v = f"{head}.{digits[:6]}{frac[len(digits):]}"
        dt = datetime.fromisoformat(v)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def canonical_topic(el: etree._Element) -> str:
    """wsnt:Topic text -> canonical path: its prefix is resolved through the element's namespaces."""
    raw = (el.text or "").strip().split("|")[0]
    pieces = raw.split("/")
    first = pieces[0].split(":", 1)
    if len(first) == 2:
        prefix = _prefix_for(el.nsmap.get(first[0]), first[0])
        pieces[0] = first[1]
    else:
        prefix = "ns"
    return f"{prefix}:{'/'.join(p.split(':', 1)[-1] for p in pieces)}"


def _items(node: etree._Element | None) -> dict:
    out = {}
    for it in node if node is not None else []:
        if isinstance(it.tag, str) and it.get("Name") and etree.QName(it).localname == "SimpleItem":
            out[it.get("Name")] = it.get("Value")
    return out


def state_of(data: dict) -> bool | None:
    ordered = [k for k in STATE_NAMES if k in data] + [k for k in data if k not in STATE_NAMES]
    for k in ordered:
        v = str(data[k]).strip().lower()
        if v in TRUE:
            return True
        if v in FALSE:
            return False
    return None


def parse_notifications(body: etree._Element) -> list[Notification]:
    out = []
    for nm in body.iter(f"{{{NS['wsnt']}}}NotificationMessage"):
        topic_el = nm.find("wsnt:Topic", NS)
        if topic_el is None or not (topic_el.text or "").strip():
            continue
        msg = nm.find("wsnt:Message/tt:Message", NS)
        if msg is None:  # some cameras nest it differently
            wrapper = nm.find("wsnt:Message", NS)
            msg = next((e for e in (wrapper.iter() if wrapper is not None else [])
                        if e is not wrapper and isinstance(e.tag, str) and etree.QName(e).localname == "Message"), None)
        source = _items(msg.find("tt:Source", NS)) if msg is not None else {}
        data = _items(msg.find("tt:Data", NS)) if msg is not None else {}
        out.append(Notification(topic=canonical_topic(topic_el),
                                utc_time=parse_time(msg.get("UtcTime")) if msg is not None else None,
                                operation=msg.get("PropertyOperation") if msg is not None else None,
                                source=source, data=data, state=state_of(data)))
    return out


# ---------------------------------------------------------------- edges


@dataclass
class Edge:
    kind: str  # motion | tamper | digital_input | an analytics kind | onvif
    key: str  # "motion" (all its topics merged); analytics: kind + rule; else one per (topic, source): an input...
    action: str  # start | end | moment
    label: str | None
    data: dict
    camera_time: datetime | None


def _label(kind: str, topic: str, source: dict) -> str | None:
    if kind == "digital_input":
        token = next((v for k, v in source.items() if "input" in k.lower() or "token" in k.lower()), None)
        return f"Input {token}" if token else "Input"
    if kind == "onvif":
        return "/".join(topic.split(":", 1)[-1].split("/")[-2:])[:128]
    return None


_KNOWN_TOPICS = {plain(t) for topics in PRIORITY.values() for t in topics}
_KNOWN_FAMILIES = [re.compile(rx) for rx in FALLBACK.values()]


def is_known(plain_path: str) -> bool:
    """A topic of a basic kind (motion, tamper, inputs) or of an analytics kind, chosen or not."""
    if plain_path in _KNOWN_TOPICS or any(rx.search(plain_path) for rx in _KNOWN_FAMILIES):
        return True
    if ANALYTICS_SKIP.search(plain_path):  # FieldDetector/ObjectsOutside: the intrusion rule the other way round
        return True
    # Pro4 ObjectTrackingAlarm carries many rules: one with an unknown RuleType may still be "other"
    return matcher_for(plain_path) is not None and plain_path not in TRACKED_RULE_TOPICS


class EdgeTracker:
    """Turns notifications into edges. Kept across resubscribes so a state seen before a reconnect still counts.

    `chosen` is {kind: topic} or {kind: [topics]}. The topics of a merged kind (motion) form one state, on while any
    is on, so a camera that reports one motion on two topics gives one event, and one that lists a topic it never
    sends still works.

    Analytics kinds (event_analytics.py) are read through `classify()`: the kind may come from the message (Pro4
    RuleType), one event per kind + rule (A6), ranges merge the objects of one rule, moments come from a rising
    state, a pulse, or a changed value (an ObjectId, the people counts)."""

    def __init__(self, chosen: dict[str, str | list[str]], store_other: bool = False):
        self.kind_of: dict[str, str] = {}
        self.analytics: set[str] = {k for k in chosen if k in ANALYTICS_KINDS}
        self.analytic_topics: set[str] = set()
        for kind, paths in chosen.items():
            for path in [paths] if isinstance(paths, str) else paths:
                if kind in ANALYTICS_KINDS:
                    self.analytic_topics.add(plain(path))
                else:
                    self.kind_of.setdefault(plain(path), kind)
        self.signature = tuple(sorted((k, tuple(sorted([v] if isinstance(v, str) else v))) for k, v in chosen.items()))
        self.store_other = store_other
        self.last: dict[str, bool] = {}  # per (topic, source)
        self.group_of: dict[str, str] = {}  # (topic, source) -> its merged state
        self.on: dict[str, bool] = {}  # per merged state: what was last reported
        self.values: dict[str, str | None] = {}  # analytics value-read: last value per kind + rule

    def kind(self, topic: str) -> str | None:
        p = plain(topic)
        if p in self.kind_of:
            return self.kind_of[p]
        if not self.store_other or NEVER.search(p) or is_known(p):
            # "store other" means topics of NO known kind: another topic of a chosen kind reports the same thing twice
            # (D5), and a kind that is switched off must stay off (motion off + store other stored every
            # VideoSource/MotionAlarm as a "Camera event": shah-ho-1, 2026-11-29)
            return None
        return "onvif"

    def feed(self, n: Notification) -> Edge | None:
        if plain(n.topic) not in self.kind_of:
            a = classify(n.topic, n.source, n.data)
            if a is not None and a.kind in self.analytics:
                return self._analytic(n, a)
            if a is not None and a.kind is not None:
                return None  # an analytics kind that is off; an unknown RuleType (kind None) may be "other": below
        kind = self.kind(n.topic)
        if kind is None:
            return None
        key = n.topic + "|" + "|".join(f"{k}={v}" for k, v in sorted(n.source.items()))
        group = kind if kind in MERGED else key
        label = _label(kind, n.topic, n.source)
        info = {"topic": n.topic, "source": n.source, "data": n.data}

        def edge(action: str) -> Edge:
            return Edge(kind, group, action, label, info, n.utc_time)

        if n.state is None:  # no on/off value: a pulse (or a changed generic value) is a moment
            if n.operation is None or (kind == "onvif" and n.operation == "Changed"):
                return edge("moment")
            return None
        return self._state(key, group, n.state, n.operation, edge)

    def _state(self, member: str, group: str, state: bool, operation: str | None, edge) -> Edge | None:
        """One on/off report of `member`; the group is on while any member is on. Returns the start / end edge."""
        before = self.last.get(member)
        self.group_of[member] = group
        if operation == "Deleted":
            self.last.pop(member, None)
        else:
            self.last[member] = state
        now = any(v for k, v in self.last.items() if self.group_of.get(k) == group)
        was = self.on.get(group)
        self.on[group] = now
        if before is None and operation == "Initialized":
            # the first state we hear of is only the starting state (its time can be weeks old: lab Q6)
            return None
        # After that, Initialized counts like Changed: the Illustra Flex4K (SS004.01.03) sends every motion change
        # as Initialized (seen on jk-1, 2026-11-23). An old camera time is replaced by our receive time (D8).
        if bool(was) == now:
            return None  # repeat without change (Q7), or another topic of the same state
        return edge("start" if now else "end")

    def _analytic(self, n: Notification, a) -> Edge | None:
        kind = a.kind
        group = f"{kind}|{a.rule or plain(n.topic)}"
        data = {"topic": n.topic, **a.data}

        def edge(action: str) -> Edge:
            return Edge(kind, group, action, analytics_label(kind, data), data, n.utc_time)

        if a.read == "value":  # a moment whenever the value changes (the first Initialized only sets it)
            first = group not in self.values
            old = self.values.get(group)
            self.values[group] = a.value
            if (first and n.operation == "Initialized") or a.value is None or a.value == old:
                return None
            return edge("moment")
        if a.state is None:  # a pulse without a state item
            return edge("moment") if n.operation in (None, "Changed") else None
        if a.is_range:  # objects of one rule (Pro4 TrackingId) merge into one range
            return self._state(f"{group}|{a.track or ''}", group, a.state, n.operation, edge)
        if n.operation is None:  # a pulse: each "on" is one detection
            return edge("moment") if a.state else None
        e = self._state(group, group, a.state, n.operation, edge)  # a property: its rising edge is the moment
        return edge("moment") if e is not None and e.action == "start" else None
