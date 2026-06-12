"""Certificates — the pilot's licence book (VOID LEDGER §15).

Certificates are permits a faction issues (or a forger sells) that unlock tiers
of work and access otherwise gated off. Seven exist (§15):

  * **Commercial Pilot Licence** — granted at creation; fly any civilian hull.
  * **Cargo Master** — neutral rep, any faction; unlocks bulk-cargo job tier.
  * **Hazardous Materials Handler** — friendly rep; carry flagged goods legally
    through a licensed scan (a patrol waves you through instead of impounding).
  * **Bounty Hunter Licence** — 400+ rep with a *law* faction; legitimizes
    bounty contracts and lowers interdiction risk on a route.
  * **Prospecting Permit** — 400+ rep with a *mining* faction; unlocks
    resource-node prospecting contracts.
  * **Intelligence Analyst** — 800+ (allied) rep, any faction; legitimate
    INTEL-network access anywhere, not just at allied stations.
  * **Black Market Broker** — issued only at a black-market node; cuts
    contraband-detection odds and unlocks tier-3 (Deep Tap) tool purchases.

Every certificate can also be **forged** at a black-market node — cheaper, no
rep gate, but a security scan can revoke it. All of this lives on the pilot and
is wiped on permadeath (§15). Pure game-layer logic over `GameWorld`; mutates
the pilot only. No `ui/`, no MARKET mutation.
"""
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum


class CertType(str, Enum):
    COMMERCIAL_PILOT = "commercial_pilot"
    CARGO_MASTER = "cargo_master"
    HAZMAT_HANDLER = "hazmat_handler"
    BOUNTY_HUNTER = "bounty_hunter"
    PROSPECTING_PERMIT = "prospecting_permit"
    INTEL_ANALYST = "intel_analyst"
    BLACK_MARKET_BROKER = "black_market_broker"


@dataclass(frozen=True)
class CertDef:
    title: str
    source: str            # "start" | "faction" | "black_market_only"
    rep_gate: str | None   # None | "neutral" | "friendly" | "allied"
    faction_type: str | None   # None | "law" | "mining"
    effect: str


# the licence catalog (§15). rep_gate names resolve against cfg.faction at
# runtime; faction_type maps to the station type a qualifying faction controls.
CERT_DEFS: dict[CertType, CertDef] = {
    CertType.COMMERCIAL_PILOT: CertDef(
        "Commercial Pilot Licence", "start", None, None,
        "fly any civilian ship class"),
    CertType.CARGO_MASTER: CertDef(
        "Cargo Master", "faction", "neutral", None,
        "bulk-cargo job tier"),
    CertType.HAZMAT_HANDLER: CertDef(
        "Hazardous Materials Handler", "faction", "friendly", None,
        "carry certain contraband legally in licensed zones"),
    CertType.BOUNTY_HUNTER: CertDef(
        "Bounty Hunter Licence", "faction", "friendly", "law",
        "legitimizes bounty jobs, reduces interdiction risk"),
    CertType.PROSPECTING_PERMIT: CertDef(
        "Prospecting Permit", "faction", "friendly", "mining",
        "resource-node mining jobs"),
    CertType.INTEL_ANALYST: CertDef(
        "Intelligence Analyst", "faction", "allied", None,
        "legitimate tier-2 INTEL network access"),
    CertType.BLACK_MARKET_BROKER: CertDef(
        "Black Market Broker", "black_market_only", None, None,
        "reduces contraband detection, unlocks tier-3 hacking tools"),
}

# faction_type -> the station type a faction must control to qualify.
_FACTION_TYPE_STATION = {"law": "military", "mining": "mining"}


@dataclass
class Certificate:
    ctype: CertType
    issuer_faction_id: int | None      # None for forged / start certs
    quality: str = "faction"           # "faction" | "forged"
    issued_day: int = 0

    @property
    def title(self) -> str:
        return CERT_DEFS[self.ctype].title

    @property
    def forged(self) -> bool:
        return self.quality == "forged"


# --------------------------------------------------------------- queries
def has_certificate(pilot, ctype: CertType) -> bool:
    return any(c.ctype == ctype for c in pilot.certificates)


def get_certificate(pilot, ctype: CertType) -> Certificate | None:
    for c in pilot.certificates:
        if c.ctype == ctype:
            return c
    return None


def _rep_gate_value(cfg, name: str | None) -> float | None:
    if name is None:
        return None
    fc = cfg.faction
    return {"neutral": fc.rep_neutral,
            "friendly": fc.rep_friendly,
            "allied": fc.rep_allied}[name]


def _faction_has_station_type(gw, fid: int, stype: str) -> bool:
    fac = gw.universe.factions.get(fid)
    if fac is None:
        return False
    return any(gw.universe.stations[sid].type == stype
               for sid in fac.controlled_stations)


def _faction_matches(gw, fid: int, faction_type: str | None) -> bool:
    if faction_type is None:
        return True
    stype = _FACTION_TYPE_STATION.get(faction_type)
    return stype is not None and _faction_has_station_type(gw, fid, stype)


# --------------------------------------------------------------- issuance
def can_issue(gw, pilot, ctype: CertType, station=None) -> tuple[bool, str]:
    """Whether the faction at `station` will legitimately issue `ctype` to the
    pilot right now (rep gate + faction-type + node-type checks)."""
    st = station or gw.universe.stations[pilot.current_station_id]
    defn = CERT_DEFS[ctype]
    if has_certificate(pilot, ctype):
        return False, "already certified"
    if defn.source == "start":
        return False, "issued only at pilot certification"
    if defn.source == "black_market_only":
        if st.type != "black_market":
            return False, "Black Market Broker is issued only at a black-market node"
        return True, "ok"
    # faction-issued cert
    if st.type == "black_market":
        return False, "legal faction certificate not issued at a black-market node"
    fid = st.faction_id
    gate = _rep_gate_value(gw.cfg, defn.rep_gate)
    if gate is not None and pilot.get_rep(fid) < gate:
        return False, f"requires {defn.rep_gate} rep with the issuing faction"
    if not _faction_matches(gw, fid, defn.faction_type):
        return False, f"requires a {defn.faction_type} faction to issue"
    return True, "ok"


def issue_certificate(gw, pilot, ctype: CertType, station=None) -> tuple[bool, str]:
    """Issue a legitimate (faction-quality) certificate at the current station."""
    if not pilot.alive:
        return False, "pilot is dead"
    st = station or gw.universe.stations[pilot.current_station_id]
    ok, msg = can_issue(gw, pilot, ctype, st)
    if not ok:
        return False, msg
    pilot.certificates.append(Certificate(
        ctype=ctype, issuer_faction_id=st.faction_id, quality="faction",
        issued_day=gw.market.clock.calendar.day))
    return True, f"issued {CERT_DEFS[ctype].title}"


def buy_black_market_cert(gw, pilot, ctype: CertType) -> tuple[bool, str]:
    """Forge any certificate at a black-market node (§15): cheaper, no rep gate,
    but revocable on a security scan. Quality is 'forged'."""
    if not pilot.alive:
        return False, "pilot is dead"
    st = gw.universe.stations[pilot.current_station_id]
    if st.type != "black_market":
        return False, "forged certificates are sold only at black-market nodes"
    if has_certificate(pilot, ctype):
        return False, "already certified"
    price = gw.cfg.cert.black_market_cert_price
    if pilot.credits < price - 1e-9:
        return False, "not enough credits"
    pilot.credits -= price
    pilot.certificates.append(Certificate(
        ctype=ctype, issuer_faction_id=None, quality="forged",
        issued_day=gw.market.clock.calendar.day))
    return True, f"forged {CERT_DEFS[ctype].title} for {price:,.0f} cr"


def grant_starting_cert(pilot, day: int = 0) -> None:
    """Grant the Commercial Pilot Licence at pilot creation (§15)."""
    if not has_certificate(pilot, CertType.COMMERCIAL_PILOT):
        pilot.certificates.append(Certificate(
            ctype=CertType.COMMERCIAL_PILOT, issuer_faction_id=None,
            quality="faction", issued_day=day))


def scan_forged_certs(gw, pilot, rng) -> list[CertType]:
    """A security scan can revoke forged certificates (§15). Returns the list of
    revoked cert types (empty when nothing is revoked)."""
    chance = gw.cfg.cert.forged_revoke_chance
    revoked: list[CertType] = []
    keep = []
    for c in pilot.certificates:
        if c.forged and rng.random() < chance:
            revoked.append(c.ctype)
        else:
            keep.append(c)
    pilot.certificates = keep
    return revoked


# --------------------------------------------------------------- effects
def job_cert_requirement(gw, contract) -> CertType | None:
    """The certificate (if any) a contract requires to accept (§15)."""
    from game.jobs import JobType
    if contract.jtype == JobType.BOUNTY:
        return CertType.BOUNTY_HUNTER
    if contract.jtype == JobType.PROSPECTING:
        return CertType.PROSPECTING_PERMIT
    if (contract.is_cargo
            and contract.cargo_units > gw.cfg.cert.bulk_cargo_threshold):
        return CertType.CARGO_MASTER
    return None


def carries_contraband_legally(pilot) -> bool:
    """Hazardous Materials Handler lets a patrol wave contraband through (§15)."""
    return has_certificate(pilot, CertType.HAZMAT_HANDLER)


def broker_detection_multiplier(gw, pilot) -> float:
    """Black Market Broker cuts contraband-detection odds (§15)."""
    if has_certificate(pilot, CertType.BLACK_MARKET_BROKER):
        return gw.cfg.cert.broker_detect_mult
    return 1.0


def can_buy_deep_tap(pilot) -> bool:
    """A Black Market Broker licence unlocks tier-3 tool purchases (§15)."""
    return has_certificate(pilot, CertType.BLACK_MARKET_BROKER)


def grants_legit_intel(pilot) -> bool:
    """Intelligence Analyst legitimizes INTEL-network access anywhere (§15)."""
    return has_certificate(pilot, CertType.INTEL_ANALYST)
