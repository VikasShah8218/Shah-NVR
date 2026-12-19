"""What this install may do right now (docs/LICENSING_PLAN.md §4): state, limits, features.

Loaded once at start (`startup`), kept in memory, recomputed from the clock on every `entitlements()` call, so a key
activated on the License page applies to the very next request (no restart). Only central checks the license;
recording and live view are never stopped by it.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from fastapi import HTTPException

from app.license import codec, features as F, machine
from app.license.models import License
from app.license.public_key import public_key
from utilities.common import utcnow

logger = logging.getLogger("central.license")

TAMPER_SLACK = timedelta(hours=24)


@dataclass(frozen=True)
class Entitlements:
    state: str  # trial | active | expiring | grace | restricted | tampered
    source: str  # trial | key | legacy | none
    tier: str
    tier_id: int
    cameras: int
    nodes: int | None  # None = unlimited
    features: frozenset[str] = field(default_factory=frozenset)
    days_left: int | None = None  # None = never expires
    expires_at: datetime | None = None
    serial: int | None = None
    bound: bool = False
    message: str = ""

    @property
    def restricted(self) -> bool:
        return self.state in ("restricted", "tampered")

    def has(self, feature: str) -> bool:
        return feature in self.features


@dataclass
class _State:
    row: dict | None = None  # License fields
    payload: codec.Payload | None = None
    key_error: str | None = None  # the stored key no longer works (e.g. other machine)


_state = _State()
_override: Entitlements | None = None  # tests: conftest sets Large / perpetual


def set_override(ent: Entitlements | None) -> None:
    global _override
    _override = ent


def large_unlimited() -> Entitlements:
    t = F.TIERS[3]
    return Entitlements(state="active", source="key", tier=t.name, tier_id=t.id, cameras=t.cameras, nodes=None,
                        features=F.ALL)


def reset_for_tests() -> None:
    global _state
    _state = _State()


# ---------------------------------------------------------------- load / save

async def _counts() -> tuple[int, int]:
    from app.nodes.models import MediaNode

    return await cameras_in_use(), await MediaNode.all().count()


async def cameras_in_use() -> int:
    from app.cameras.models import Camera

    return await Camera.filter(enabled=True).exclude(kind="mobile").count()  # Field Streams phones don't count


def _snapshot(row: License) -> dict:
    return {k: getattr(row, k) for k in ("key", "installed_at", "installed_by", "trial_started", "last_seen",
                                          "legacy_until", "legacy_cameras", "legacy_nodes")}


def _load_key(text: str | None) -> tuple[codec.Payload | None, str | None]:
    if not text:
        return None, None
    try:
        p = codec.verify(text, public_key())
    except codec.LicenseError as exc:
        return None, exc.message
    if p.bound and p.machine != machine.machine_bytes():
        return None, f"The installed key is for another machine (this machine: {machine.machine_code()})"
    return p, None


async def startup(now: datetime | None = None) -> None:
    """First run: start the trial (or the legacy grace for a big existing install). Later runs: load the key.
    Never stops central from starting (recording must go on); a missing table is logged loudly."""
    try:
        await _startup(now or utcnow())
    except Exception:  # noqa: BLE001
        logger.exception("License: could not load the license (did 'aerich upgrade' run? migration 29). "
                         "Working as a trial until fixed")


async def _startup(now: datetime) -> None:
    row = await License.first()
    if row is None:
        cams, nodes = await _counts()
        trial = F.TIERS[F.TRIAL_ID]
        legacy = cams > trial.cameras or nodes > (trial.nodes or 0)
        row = await License.create(
            trial_started=now, last_seen=now,
            legacy_until=now + timedelta(days=F.LEGACY_DAYS) if legacy else None,
            legacy_cameras=cams if legacy else None, legacy_nodes=nodes if legacy else None)
        logger.warning("License: no license yet; %s", f"existing install with {cams} cameras / {nodes} nodes gets "
                       f"{F.LEGACY_DAYS} days to install a key" if legacy else f"{F.TRIAL_DAYS}-day trial started")
    elif now > row.last_seen:
        row.last_seen = now
        await row.save(update_fields=["last_seen"])
    _state.row = _snapshot(row)
    _state.payload, _state.key_error = _load_key(row.key)
    if _state.key_error:
        logger.error("License: %s", _state.key_error)
    ent = entitlements(now)
    logger.info("License: %s, %s tier, %s cameras, %s nodes%s", ent.state, ent.tier, ent.cameras,
                ent.nodes if ent.nodes is not None else "unlimited",
                f", {ent.days_left} days left" if ent.days_left is not None else "")


async def clock_tick() -> None:
    """Every 10 minutes: remember the newest time seen (the clock check, §4)."""
    if _state.row is None:
        return
    now = utcnow()
    if now > _state.row["last_seen"]:
        _state.row["last_seen"] = now
        await License.filter().update(last_seen=now)


# ---------------------------------------------------------------- what is allowed now

def _days_until(end: datetime, now: datetime) -> int:
    return max(0, math.ceil((end - now).total_seconds() / 86400))


def _limits(tier: F.Tier, p: codec.Payload | None) -> tuple[int, int | None]:
    cams = (p.cameras if p and p.cameras else tier.cameras)
    if p and p.nodes == codec.NODES_UNLIMITED:
        return cams, None
    return cams, (p.nodes if p and p.nodes else tier.nodes)


def entitlements(now: datetime | None = None) -> Entitlements:
    if _override is not None:
        return _override
    now = now or utcnow()
    row = _state.row or {"trial_started": now, "last_seen": now, "legacy_until": None}
    effective = max(now, row["last_seen"])
    p = _state.payload

    if p is not None:
        tier = F.TIERS.get(p.tier, F.TIERS[1])
        cams, nodes = _limits(tier, p)
        base = Entitlements(state="active", source="key", tier=tier.name, tier_id=tier.id, cameras=cams, nodes=nodes,
                            features=tier.features | F.from_bits(p.extra_features), expires_at=p.expires_at,
                            serial=p.serial, bound=p.bound)
        if p.expires_at is not None:
            left = _days_until(p.expires_at, effective)
            base = replace(base, days_left=left)
            if effective >= p.expires_at + timedelta(days=F.GRACE_DAYS):
                base = replace(base, state="restricted", features=frozenset(),
                               message=f"The license expired on {p.expires_at.date()}. Recording and live view keep "
                                       "running; install a new key to make changes again")
            elif effective >= p.expires_at:
                grace_end = p.expires_at + timedelta(days=F.GRACE_DAYS)
                base = replace(base, state="grace", days_left=_days_until(grace_end, effective),
                               message=f"The license expired on {p.expires_at.date()}; "
                                       f"{_days_until(grace_end, effective)} days of grace left")
            elif left <= F.EXPIRING_DAYS:
                base = replace(base, state="expiring", message=f"The license ends in {left} days")
    else:
        trial = F.TIERS[F.TRIAL_ID]
        legacy_until = row.get("legacy_until")
        trial_end = row["trial_started"] + timedelta(days=F.TRIAL_DAYS)
        if legacy_until is not None and effective < legacy_until:
            base = Entitlements(state="grace", source="legacy", tier=trial.name, tier_id=trial.id,
                                cameras=max(trial.cameras, row.get("legacy_cameras") or 0),
                                nodes=max(trial.nodes or 1, row.get("legacy_nodes") or 0), features=F.ALL,
                                days_left=_days_until(legacy_until, effective), expires_at=legacy_until,
                                message="This install existed before licensing: install a license key within "
                                        f"{_days_until(legacy_until, effective)} days")
        elif effective < trial_end:
            base = Entitlements(state="trial", source="trial", tier=trial.name, tier_id=trial.id,
                                cameras=trial.cameras, nodes=trial.nodes, features=trial.features,
                                days_left=_days_until(trial_end, effective), expires_at=trial_end,
                                message=f"Trial: {_days_until(trial_end, effective)} days left")
        else:
            base = Entitlements(state="restricted", source="none", tier=trial.name, tier_id=trial.id,
                                cameras=trial.cameras, nodes=trial.nodes, features=frozenset(), days_left=0,
                                expires_at=trial_end,
                                message="The trial has ended. Recording and live view keep running; install a "
                                        "license key to make changes again")
        if _state.key_error:
            base = replace(base, message=f"{_state.key_error}. {base.message}")

    if now + TAMPER_SLACK < row["last_seen"]:
        base = replace(base, state="tampered", features=frozenset(),
                       message="The server clock is behind the last time this server saw. Set the correct date and "
                               "time; until then the license works as expired")
    return base


# ---------------------------------------------------------------- checks used by routes

def check_feature(feature: str) -> None:
    ent = entitlements()
    if not ent.has(feature):
        raise HTTPException(403, {"code": "feature_not_licensed", "feature": feature,
                                  "message": f"Not included in your license: {F.LABELS.get(feature, feature)}"})


def check_restricted(method: str, path: str) -> None:
    ent = entitlements()
    if ent.restricted and not F.allowed_when_restricted(method, path):
        raise HTTPException(403, {"code": "license_restricted", "state": ent.state, "message": ent.message})


async def check_camera_slot(adding: int = 1) -> None:
    """Before a camera is created or switched on: refused beyond the license's camera limit (409)."""
    ent = entitlements()
    used = await cameras_in_use()
    if used + adding > ent.cameras:
        raise HTTPException(409, {"code": "license_limit_reached", "limit": "cameras", "max": ent.cameras,
                                  "used": used, "message": f"Your license allows {ent.cameras} cameras "
                                                           f"({used} in use). Switch one off or upgrade the license"})


async def node_slot_error() -> str | None:
    """Why a NEW node may not register (None = it may). Known nodes always re-register."""
    from app.nodes.models import MediaNode

    ent = entitlements()
    if ent.restricted:
        return f"license {ent.state}: no new nodes"
    if ent.nodes is None:
        return None
    used = await MediaNode.all().count()
    if used >= ent.nodes:
        return f"your license allows {ent.nodes} media node(s) ({used} registered)"
    return None


# ---------------------------------------------------------------- activate / remove

async def activate(text: str, by: str, now: datetime | None = None) -> Entitlements:
    now = now or utcnow()
    p = codec.verify(text, public_key())
    if p.bound and p.machine != machine.machine_bytes():
        raise codec.LicenseError("other_machine", f"This key is for machine {machine.code_of(p.machine)}; this "
                                                  f"server is {machine.machine_code()}")
    if p.expires_at is not None and max(now, (_state.row or {}).get("last_seen") or now) >= p.expires_at:
        raise codec.LicenseError("expired", f"This key expired on {p.expires_at.date()}")
    if p.tier not in F.TIERS or p.tier == F.TRIAL_ID:
        raise codec.LicenseError("wrong_product", "This key has an unknown tier: update the software")
    clean = codec.encode(codec.decode(text))
    row = await License.first()
    if row is None:
        row = await License.create(trial_started=now, last_seen=now)
    row.key, row.installed_at, row.installed_by = clean, now, by[:128]
    await row.save()
    _state.row = _snapshot(row)
    _state.payload, _state.key_error = p, None
    _changed()
    ent = entitlements(now)
    logger.info("License: key %s installed by %s (%s tier)", p.serial, by, ent.tier)
    return ent


async def remove(by: str) -> Entitlements:
    row = await License.first()
    if row is not None and row.key:
        row.key, row.installed_at, row.installed_by = None, None, None
        await row.save()
        _state.row = _snapshot(row)
    _state.payload, _state.key_error = None, None
    _changed()
    logger.warning("License: key removed by %s", by)
    return entitlements()


def installed_key() -> str | None:
    return (_state.row or {}).get("key")


def installed_info() -> dict:
    row = _state.row or {}
    return {"installed_at": row.get("installed_at"), "installed_by": row.get("installed_by")}


def _changed() -> None:
    from app.eventstream import bus

    ent = entitlements()
    bus.publish("system", "license.changed", None, {"state": ent.state, "tier": ent.tier})
