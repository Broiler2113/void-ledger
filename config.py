"""Central tunables for MARKET.

Every knob in the simulation lives here so the small default scale can be
swapped out without touching code. Defaults match the TDD §1 start state.
"""
from dataclasses import dataclass, field


@dataclass
class WorldConfig:
    n_sectors: int = 8
    n_companies_start: int = 30
    n_companies_cap: int = 200
    n_investors_start: int = 500
    population_start: float = 1_000_000.0
    population_growth_yr: float = 0.005          # 0.5% / year
    trend_drift_sigma: float = 0.02              # per-tick trend wobble
    # consumer wallet: $/person/day of final demand. Calibrated so total
    # consumer demand ≈ total installed production capacity at the $10 start,
    # i.e. supply and demand roughly balance and goods prices don't secularly
    # deflate from chronic structural oversupply.
    consumer_spend_per_capita: float = 1.25
    # nominal demand growth: per-capita spending grows each year (wage /
    # monetary expansion). Without it, supply (company capacity) outpaces
    # near-flat demand and goods prices deflate secularly into a zero-rate
    # liquidity trap. ~3%/yr keeps nominal demand rising roughly in step with
    # capacity growth, so the price level is broadly stable instead of caving.
    consumer_spend_growth_yr: float = 0.03
    # startup founding triggers (lifecycle.maybe_found_company). The unmet
    # threshold is measured in REAL units, so it can't be inflated by falling
    # prices; the random rate is the baseline entrepreneurship hazard / tick.
    founding_unmet_threshold: float = 0.40       # spawn if >40% of demand unmet
    founding_random_rate: float = 0.00005        # ~0.005% per tick


@dataclass
class ClockConfig:
    days_per_quarter: int = 63                   # ~one trading quarter
    days_per_year: int = 252
    default_speed: str = "1x"                    # paused | 1x | fast | ludicrous
    seconds_per_tick: dict = field(default_factory=lambda: {
        "paused":   float("inf"),
        "1x":       1.0,
        "fast":     0.1,
        "ludicrous": 0.01,
    })


@dataclass
class ManagerConfig:
    # blended utility weights are personality-driven; these are population means.
    w_profit_mean: float = 0.6
    w_survival_mean: float = 0.4
    trait_sigma: float = 0.25                    # spread of personalities
    learning_cadence_days: int = 63              # adapt once per quarter
    learning_step: float = 0.05                  # hill-climb step size


@dataclass
class MarketConfig:
    # margin / leverage
    maintenance_margin: float = 0.25             # 25%
    initial_margin: float = 0.50
    borrow_fee_yr: float = 0.02                  # short borrow, 2% / year
    # options
    option_arb_band: float = 0.05                # arb agents quote within ±5% of fair value
    # IPO
    ipo_underwriting_discount: float = 0.10
    ipo_min_annual_revenue: float = 1_000_000.0  # size gate before a firm can list
    ipo_min_equity: float = 10_000_000.0
    ipo_price_band: float = 5.0                  # clamp IPO price to [1/band, band] × BVPS


@dataclass
class MacroConfig:
    rate_start: float = 0.03
    inflation_target: float = 0.02
    taylor_inflation_coef: float = 1.5
    taylor_output_coef: float = 0.5
    neutral_real_rate: float = 0.01             # r* in the Taylor rule
    rate_min: float = 0.0                        # zero lower bound
    rate_max: float = 0.20                       # policy ceiling
    rate_smoothing: float = 0.5                  # partial adjustment per review
    cb_cadence_days: int = 21                    # central bank reviews monthly
    credit_spread_yr: float = 0.02               # corp borrow = policy + spread
    gdp_ewma_days: int = 63                       # smooth real GDP over a quarter
    inflation_min_window_days: int = 63          # warm up before measuring infl
    inflation_measure_cap: float = 0.25          # clamp measured infl to ±25%


@dataclass
class PlayerConfig:
    starting_capital: float = 1_000_000.0


@dataclass
class Config:
    world: WorldConfig = field(default_factory=WorldConfig)
    clock: ClockConfig = field(default_factory=ClockConfig)
    manager: ManagerConfig = field(default_factory=ManagerConfig)
    market: MarketConfig = field(default_factory=MarketConfig)
    macro: MacroConfig = field(default_factory=MacroConfig)
    player: PlayerConfig = field(default_factory=PlayerConfig)
    rng_seed: int = 0


DEFAULT = Config()


# =====================================================================
# VOID LEDGER — game layer built on top of the MARKET sim.
# These tunables govern the procedural universe, factions, ship, jobs,
# banking, etc. The MARKET sim's own knobs stay in the Config above and
# are reused verbatim; VoidConfig only ADDS to them.
# =====================================================================


def _void_clock() -> ClockConfig:
    """The game runs at one of two speeds only: paused or normal.

    Per the design decision, ludicrous/fast are removed and 'normal' is
    deliberately slower than MARKET's 1x so a real-time space game is
    readable. 1 tick == 1 trading day; ~3 wall-seconds per day.
    """
    return ClockConfig(
        default_speed="normal",
        seconds_per_tick={"paused": float("inf"), "normal": 3.0},
    )


@dataclass
class UniverseConfig:
    n_stations: int = 220                # ">=200 stations" (TDD §4.1)
    n_factions_min: int = 5              # TDD §4.2 / §20: 5-9 archetypes
    n_factions_max: int = 9
    # station type weights (industrial, agricultural, mining, trade_hub,
    # military, black_market) — black markets are rare.
    station_type_weights: dict = field(default_factory=lambda: {
        "industrial":   0.26,
        "agricultural": 0.18,
        "mining":       0.20,
        "trade_hub":    0.16,
        "military":     0.14,
        "black_market": 0.06,
    })
    # route graph
    knn_intra: int = 3                   # nearest-neighbour edges per station
    border_edge_frac: float = 0.08       # extra sparse cross-faction links
    express_lane_frac: float = 0.15      # share of edges with an express lane
    fuel_cost_per_unit_dist: float = 12.0
    ticks_per_unit_dist: float = 26.0    # travel time scale (≈days)
    min_ticks: int = 1
    # hazard field: perlin-noise base + boost where an edge crosses a border
    hazard_noise_scale: float = 2.5
    border_hazard_boost: float = 0.35
    express_fee_frac: float = 0.5        # express fee = frac × base fuel cost
    cluster_sigma: float = 0.10          # station scatter around faction core


@dataclass
class FactionConfig:
    war_eval_cadence_days: int = 21      # factions reassess neighbours monthly
    war_expansionism_gate: float = 0.55  # min expansionism to consider war
    war_strength_ratio: float = 1.25     # need this strength edge to declare
    war_attrition_frac: float = 0.04     # treasury+strength burned per tick at war
    peace_roll_base: float = 0.05        # base chance/tick a war sues for peace
    treasury_start: float = 5.0e8
    # military strength = strength_base
    #   + mil_cap_coef × Σ(bound company mkt cap)      (wired in VL-M2)
    #   + territory_strength × #controlled_stations    (territory term)
    strength_base: float = 1.0e3
    mil_cap_coef: float = 1.0e-6
    territory_strength: float = 120.0
    # rep access thresholds (TDD §5.3), shared across factions
    rep_min: float = -1000.0
    rep_max: float = 1000.0
    rep_lock: float = -200.0             # below: hard docking lock
    rep_neutral: float = 0.0
    rep_friendly: float = 400.0
    rep_allied: float = 800.0


@dataclass
class ShipConfig:
    pilot_start_credits: float = 50_000.0
    # starter ship
    start_hull: float = 100.0
    start_fuel_capacity: float = 100.0
    start_cargo_capacity: float = 50.0      # cargo units
    start_ship_value: float = 120_000.0
    maintenance_interval: int = 120         # ticks between required services
    # repair: credits per hull-integrity point restored
    hull_repair_rate: float = 600.0
    # component effects by tier (index 0 == no component / tier 1 baseline)
    engine_efficiency: tuple = (1.0, 1.0, 1.25, 1.5)   # fuel burn divisor
    engine_speed: tuple = (1.0, 1.0, 0.85, 0.7)        # tick multiplier
    shield_absorb: tuple = (0.0, 0.0, 0.25, 0.5)       # hull-damage reduction
    cargo_expander_bonus: tuple = (0.0, 0.0, 25.0, 60.0)  # +cargo units
    smuggling_detect_mult: tuple = (1.0, 1.0, 0.5, 0.25)  # contraband detect ×


@dataclass
class HazardConfig:
    # interdiction fires with probability hazard_level × roll_scale
    roll_scale: float = 0.6
    # given an event fires, relative weights of each kind
    kind_weights: dict = field(default_factory=lambda: {
        "faction_patrol": 0.30,
        "pirate":         0.30,
        "debris":         0.25,
        "fuel_leak":      0.15,
    })
    # hull damage range (integrity points) for damaging events
    debris_damage: tuple = (8.0, 30.0)
    pirate_damage: tuple = (15.0, 45.0)     # taken only if toll refused/unaffordable
    pirate_toll_frac: float = 0.05          # toll = 5% of credits
    fuel_leak_frac: tuple = (0.1, 0.4)      # fraction of current fuel lost
    # contraband fine = fine_frac × cargo value; rep loss on detection
    contraband_fine_frac: float = 1.5
    contraband_rep_loss: float = 120.0


@dataclass
class JobsConfig:
    board_size_per_station: int = 3      # open contracts a station holds
    refresh_cadence_days: int = 7        # refill the board weekly
    job_ttl_days: int = 30               # how long a posting stays open
    # base payout (credits) per job type, before distance + macro scaling
    base_payout: dict = field(default_factory=lambda: {
        "cargo_hauling": 4_000.0,
        "courier":       3_000.0,
        "bounty":        9_000.0,
        "salvage":       6_000.0,
        "smuggling":     12_000.0,
        "prospecting":   5_000.0,
        "espionage":     15_000.0,
    })
    payout_per_tick: float = 900.0       # + this × route ticks
    cargo_units_range: tuple = (10.0, 40.0)
    # macro scaling: pay multiplier = clamp(1 + output_gap × coef, lo, hi)
    macro_gap_coef: float = 2.0
    macro_mult_lo: float = 0.6
    macro_mult_hi: float = 1.6
    # contraband odds for courier/smuggling postings
    courier_contraband_frac: float = 0.25
    # NPC contact jobs pay this fraction above the equivalent board rate
    contact_premium: tuple = (0.20, 0.40)
    rep_reward_complete: float = 25.0    # rep gained with employer on completion
    rep_penalty_fail: float = 40.0       # rep lost if an accepted job expires


@dataclass
class NpcConfig:
    n_named: int = 8                     # named story contacts at world start
    crowd_per_station: tuple = (2, 5)    # procedural minor NPCs per station
    # rep gate to unlock each named archetype's offers / interactions
    mentor_rep_gate: float = 0.0         # neutral
    informant_rep_gate: float = 0.0
    loan_shark_rep_gate: float = -1000.0 # always available (no checks)
    rival_rep_gate: float = -1000.0


@dataclass
class BankingConfig:
    # credit score (§12.2): 0..1000, starts neutral at 500
    credit_start: float = 500.0
    credit_min: float = 0.0
    credit_max: float = 1000.0
    # rate multiplier = clamp(1 + (mid-score)/span·k_score − rep/rep_max·k_rep)
    credit_mid: float = 500.0
    credit_span: float = 500.0
    credit_score_coef: float = 0.8       # how strongly score swings the rate
    credit_rep_coef: float = 0.3         # how strongly faction rep narrows it
    rate_mult_lo: float = 0.5
    rate_mult_hi: float = 3.0
    # tier access + pricing
    central_min_score: float = 550.0     # "clean credit" gate for the CIB
    faction_spread_yr: float = 0.04      # faction bank = base + this (pre-rep)
    faction_rep_min: float = 0.0         # hostile (<neutral) ⇒ no faction bank
    black_market_mult: tuple = (3.0, 5.0)  # black market = base × this range
    # principal caps per tier
    max_principal_central: float = 500_000.0
    max_principal_faction: float = 300_000.0
    max_principal_black: float = 200_000.0
    loan_term_ticks: int = 252           # ~one year, amortized per tick
    # default handling (§12.3)
    default_grace: int = 3               # missed payments before enforcement
    # credit-score deltas
    credit_on_payment: float = 1.5       # per on-time payment
    credit_on_premium: float = 0.5       # per insurance premium paid
    credit_on_default: float = 60.0      # per missed payment
    credit_on_repossession: float = 150.0
    credit_on_destruction_with_loan: float = 120.0
    black_default_bounty_frac: float = 0.5   # bounty = frac × outstanding balance


@dataclass
class InsuranceConfig:
    policy_term_ticks: int = 120         # premium charged every N ticks
    ship_premium_frac: float = 0.02      # % of ship value per term
    ship_deductible_frac: float = 0.10   # deductible on a hull claim
    ship_payout_frac: float = 1.0        # replacement value covered (pre-deduct)
    cargo_premium_frac: float = 0.05     # % of cargo value charged per route
    cargo_payout_frac: float = 1.0       # cargo value covered on loss
    life_premium_flat: float = 5_000.0   # flat premium per term


@dataclass
class GreyConfig:
    # §14.1 contraband catalog and pricing. Black-market nodes pay a premium;
    # legal factions refuse to trade these at all.
    contraband_goods: tuple = ("Narcotics", "Weapons",
                               "Stolen Data Cores", "Unlicensed Tech")
    contraband_base_price: dict = field(default_factory=lambda: {
        "Narcotics":         180.0,
        "Weapons":           260.0,
        "Stolen Data Cores": 340.0,
        "Unlicensed Tech":   220.0,
    })
    black_market_buy_mult: float = 1.0    # acquisition price at a black market
    black_market_sell_mult: float = 1.6   # resale premium at a black market
    legal_refuse: bool = True             # legal nodes won't touch contraband
    # repeat-offence docking ban tracks the faction rep_lock threshold
    # §14.2 war profiteering: the losing side buys these dear, the winner buys
    # intelligence dear. Premium multiplier over the live sector price.
    war_loser_goods: tuple = ("Weapons", "Medical Supplies", "Fuel")
    war_winner_goods: tuple = ("Intelligence",)
    war_premium: float = 1.5
    # §14.3 black-market hacking tools (name -> tier). Tools are contraband.
    hacking_tools: dict = field(default_factory=lambda: {
        "scanner_spoof": 1, "net_cracker": 2, "deep_tap": 3})
    tool_prices: dict = field(default_factory=lambda: {
        "scanner_spoof":  40_000.0,
        "net_cracker":    80_000.0,
        "deep_tap":      150_000.0,
    })
    scanner_spoof_detect_mult: float = 0.5   # extra smuggling-detection cut
    deep_tap_scanner_req: int = 3            # allied-level scanner hardware


@dataclass
class IntelConfig:
    # §13.2 hackable intelligence network
    allied_rep_gate: float = 800.0           # legitimate access at allied rep
    hack_base_success: float = 0.45          # base hack success probability
    hack_scanner_bonus: float = 0.12         # + per scanner-component tier
    net_cracker_min_tier: int = 2            # tool tier to hack neutral stations
    deep_tap_min_tier: int = 3               # tool tier for war plans + treasury
    detection_rep_loss: float = 200.0        # rep hit on a detected hack
    intel_ttl_days: int = 30                 # data goes stale after N ticks
    intel_base_value: float = 8_000.0        # base resale credits to an informant
    intel_strength_coef: float = 1.0e-5      # + this × faction military strength


@dataclass
class ReputationConfig:
    # service / commodity price multiplier by rep tier (§5.3)
    price_hostile: float = 1.25       # punitive prices when hostile
    price_neutral: float = 1.0
    price_friendly: float = 0.9       # discounts at friendly
    price_allied: float = 0.8         # deeper discounts at allied
    # interdiction-risk modifier by tier (multiplies a route's hazard roll)
    interdict_hostile: float = 1.3
    interdict_friendly: float = 0.85
    interdict_allied: float = 0.7


@dataclass
class CertConfig:
    # rep gates reuse the faction thresholds; these name the cert-specific bits
    bulk_cargo_threshold: float = 30.0     # cargo jobs above this need Cargo Master
    bounty_interdict_relief: float = 0.75  # Bounty Hunter Licence × hazard roll
    broker_detect_mult: float = 0.5        # Black Market Broker × contraband detect
    # black-market (forged) certs: cheaper, no rep gate, but can be revoked
    black_market_cert_price: float = 25_000.0
    forged_revoke_chance: float = 0.15     # per security scan, a forged cert risk


@dataclass
class VoidConfig:
    # the MARKET sim config, with the two-speed game clock swapped in
    market: Config = field(
        default_factory=lambda: Config(clock=_void_clock()))
    universe: UniverseConfig = field(default_factory=UniverseConfig)
    faction: FactionConfig = field(default_factory=FactionConfig)
    ship: ShipConfig = field(default_factory=ShipConfig)
    hazard: HazardConfig = field(default_factory=HazardConfig)
    jobs: JobsConfig = field(default_factory=JobsConfig)
    npc: NpcConfig = field(default_factory=NpcConfig)
    banking: BankingConfig = field(default_factory=BankingConfig)
    insurance: InsuranceConfig = field(default_factory=InsuranceConfig)
    grey: GreyConfig = field(default_factory=GreyConfig)
    intel: IntelConfig = field(default_factory=IntelConfig)
    reputation: ReputationConfig = field(default_factory=ReputationConfig)
    cert: CertConfig = field(default_factory=CertConfig)
    seed: int = 0                        # universe generation seed
    db_path: str = "void_ledger.db"      # SQLite game-state store


VOID_DEFAULT = VoidConfig()
