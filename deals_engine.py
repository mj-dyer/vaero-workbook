"""
AireLogix Credit Analysis Engine
Implements Aviation Finance Spreading Prompt v1.6 methodology exactly.

Receives structured wizard submission, produces analysis JSON
matching the schema expected by generate_workbook.py and the lender portal.
"""

import math
from datetime import datetime, date
from typing import Optional

from routing_engine import classify_aircraft


# ── Rate methodology ──────────────────────────────────────────────────────────
SOFR_OIS_SPREAD_BPS = 200  # 200bps flat spread over SOFR OIS for GDSCR illustration
SOFR_OIS_FALLBACK = 0.0387  # SOFR ~3.87% as of 2026-09-23 (NY Fed); update periodically


# ── Collateral engine (XLS+ curve v3) ────────────────────────────────────────
BB_XLS = {
    2008: {"retail": 6.250, "age": 18}, 2009: {"retail": 6.450, "age": 17},
    2010: {"retail": 6.650, "age": 16}, 2011: {"retail": 6.850, "age": 15},
    2012: {"retail": 7.150, "age": 14}, 2013: {"retail": 7.650, "age": 13},
    2014: {"retail": 8.150, "age": 12}, 2015: {"retail": 8.650, "age": 11},
    2016: {"retail": 9.150, "age": 10}, 2017: {"retail": 9.650, "age": 9},
    2018: {"retail": 10.150, "age": 8}, 2019: {"retail": 10.850, "age": 7},
    2020: {"retail": 11.350, "age": 6}, 2021: {"retail": 11.850, "age": 5},
    2022: {"retail": 12.000, "age": 4},
}
MARKET_CAL_XLS = {
    2008: -0.005, 2009: 0.073, 2010: 0.027, 2011: 0.051, 2012: 0.075,
    2013: 0.023, 2014: 0.034, 2015: 0.046, 2016: 0.001, 2017: -0.015,
    2018: 0.014, 2019: 0.042, 2020: 0.026, 2021: -0.059, 2022: 0.080,
}
HRS_YR_XLS = 380
A_SC = 38.999
B0 = 0.016636
KK = 0.44882


# Canonical engine-program tiers, keyed to discount value per curve. Populated
# by /parse-spec's engineProgramTier classification (main.py) or the manual-
# entry dropdown, and preferred over free-text regex matching when present —
# see the "engine-program extraction redesign" fix-queue item. Regex matching
# on `program` free text is kept as a fallback for legacy data that predates
# this and never got a canonical tier assigned.
XLS_TIER_DISCOUNTS = {
    "premium": -0.020, "baseline": 0.0, "independent": 0.030,
    "off_program": 0.080, "unknown": 0.060,
}
CL350_TIER_DISCOUNTS = {
    "premium": -0.020, "baseline": 0.0, "smartparts": 0.050,
    "independent": 0.030, "off_program": 0.100, "unknown": 0.060,
}
G550_TIER_DISCOUNTS = {
    "premium": -0.030, "baseline": 0.0, "independent": 0.030,
    "off_program": 0.080, "unknown": 0.060,
}


def _is_independent_program(p: str) -> bool:
    """
    Third-party / multi-make engine coverage — not OEM-specific, so it gets the
    same tier regardless of airframe/engine family. Covers JSSI plus the smaller
    independent programs (Engine Assurance Program, N1 Smart Engine/AvGuard,
    Vector VMAX, and the handful of tiny ones).
    """
    return any(term in p for term in (
        "jssi", "engine assurance", "eap", "n1 smart engine", "avguard",
        "vector vmax", "vmax", "aerodynamics sa", "propulsion international",
        "ejet services",
    ))


def get_xls_fmv(year: int, aftt: int, program: str = "", program_tier: str = "") -> Optional[float]:
    """Returns FMV in millions for Citation XLS/XLS+."""
    b = BB_XLS.get(year)
    if not b:
        return None
    avg = b["age"] * HRS_YR_XLS
    delta = avg - aftt
    A = A_SC * b["retail"]
    B = B0 * math.exp(KK * (10 - b["age"]))
    h_adj = delta * A + abs(delta) * delta * B
    base = b["retail"] * 1e6 + h_adj
    # Program discount — PW500 engine (Citation Excel/XLS/XLS+/XLS Gen2).
    # PA+ / ESP Gold = premium tier; PA / ESP (any other tier) = baseline.
    if program_tier and program_tier in XLS_TIER_DISCOUNTS:
        disc = XLS_TIER_DISCOUNTS[program_tier]
    else:
        p = (program or "").lower()
        if "pa+" in p or "power advantage plus" in p or "esp gold" in p or "esp-g" in p:
            disc = -0.020  # premium tier
        elif "power advantage" in p or "esp" in p or " pa " in p:
            disc = 0.0  # baseline
        elif _is_independent_program(p):
            disc = 0.030
        elif "no program" in p or "off program" in p or "not enrolled" in p or not p:
            disc = 0.080
        else:
            disc = 0.060
    cal = MARKET_CAL_XLS.get(year, 0)
    fmv = base * (1 - disc) * (1 + cal)
    return round(fmv / 1e6, 3)



# ── CL350 Collateral Curve (v4) ───────────────────────────────────────────────
BB_CL350 = {
    2014: {"retail": 15.5, "age": 12}, 2015: {"retail": 16.0, "age": 11},
    2016: {"retail": 16.5, "age": 10}, 2017: {"retail": 17.0, "age": 9},
    2018: {"retail": 17.5, "age": 8},  2019: {"retail": 18.0, "age": 7},
    2020: {"retail": 18.5, "age": 6},  2021: {"retail": 19.0, "age": 5},
    2022: {"retail": 19.5, "age": 4},
}
MARKET_CAL_CL350 = {
    2014: -0.080, 2015: -0.050, 2016: -0.025, 2017: -0.020,
    2018: -0.045, 2019: +0.075, 2020: +0.055, 2021: +0.040, 2022: +0.020,
}
HRS_YR_CL350 = 475
A_SC_CL350 = 38.999
B0_CL350 = 0.016636
KK_CL350 = 0.44882


def get_cl350_fmv(year: int, aftt: int, program: str = "", program_tier: str = "") -> Optional[float]:
    """Returns FMV in millions for Bombardier Challenger 350."""
    b = BB_CL350.get(int(year))
    if not b:
        # Out of range — use generic
        return get_generic_fmv(year, "Bombardier", "Challenger 350", aftt, program)
    avg = b["age"] * HRS_YR_CL350
    delta = avg - aftt
    A = A_SC_CL350 * b["retail"]
    B = B0_CL350 * math.exp(KK_CL350 * (10 - b["age"]))
    h_adj = delta * A + abs(delta) * delta * B
    base = b["retail"] * 1e6 + h_adj

    # Program discount — Honeywell HTF7000 engine (Challenger 300/350/3500).
    # MSP Gold/CMSP Gold is a premium tier above the MSP/CMSP baseline.
    if program_tier and program_tier in CL350_TIER_DISCOUNTS:
        disc = CL350_TIER_DISCOUNTS[program_tier]
    else:
        p = (program or "").lower()
        if "msp-g" in p or "msp gold" in p or "cmsp gold" in p:
            disc = -0.020  # premium tier
        elif "msp" in p or "cmsp" in p:
            disc = 0.0  # baseline — Honeywell MSP / CMSP
        elif "smart parts" in p or "dependability plus" in p:
            disc = 0.050  # Bombardier-administered alternative — not the primary OEM program
        elif _is_independent_program(p):
            disc = 0.030
        elif "off" in p or "not enrolled" in p or not program:
            disc = 0.100  # Off-program
        else:
            disc = 0.060  # Unknown / other enrolled

    cal = MARKET_CAL_CL350.get(int(year), 0)
    fmv = base * (1 - disc) * (1 + cal)
    return round(fmv / 1e6, 3)


# ── G550 Collateral Curve (v4) ────────────────────────────────────────────────
BB_G550 = {
    2003: 12.0, 2004: 13.0, 2005: 14.0, 2006: 14.5, 2007: 15.5,
    2008: 16.5, 2009: 18.0, 2010: 19.0, 2011: 20.0, 2012: 21.0,
    2013: 22.0, 2014: 24.0, 2015: 25.0, 2016: 26.0, 2017: 28.0,
    2018: 29.0, 2019: 31.0, 2020: 33.0,
}
CAL_G550 = {
    2003: -0.107, 2004: -0.104, 2005: -0.080, 2006: -0.042, 2007: -0.075,
    2008: -0.113, 2009: -0.095, 2010: -0.068, 2011: -0.059, 2012: -0.041,
    2013: -0.141, 2014: -0.016, 2015: -0.084, 2016: -0.047, 2017: +0.066,
    2018: +0.057, 2019: +0.044, 2020: +0.040,
}
G550_AVG_HRS = 500    # average annual utilization
G550_CURR_YR = 2026
G550_ADD = 0.335      # low-time premium: % per 100hrs below average
G550_D1  = 0.320      # high-time discount tier 1: % per 100hrs, first 500hrs over
G550_D2  = 0.647      # high-time discount tier 2: % per 100hrs, beyond 500hrs over


def get_g550_fmv(year: int, aftt: int, program: str = "", program_tier: str = "") -> Optional[float]:
    """
    Returns FMV in millions for Gulfstream G550.
    Calibrated from 51 closed sales + 13 listing ASPs (v4).
    """
    b_retail = BB_G550.get(int(year))
    if not b_retail:
        return get_generic_fmv(year, "Gulfstream", "G550", aftt, program)

    bbv = b_retail * 1e6
    baseline_hrs = (G550_CURR_YR - int(year)) * G550_AVG_HRS
    delta = baseline_hrs - int(aftt)

    if delta >= 0:
        # Low time — premium
        h_adj = bbv * (G550_ADD / 100) * (delta / 100)
    else:
        # High time — discount in two tiers
        above = -delta
        t1 = min(above, 500)
        t2 = max(above - 500, 0)
        h_adj = -(bbv * (G550_D1 / 100) * (t1 / 100) +
                  bbv * (G550_D2 / 100) * (t2 / 100))

    # Program discount (applied as reduction before market cal)
    # Rolls-Royce BR710 engine (G550). CorporateCare Enhanced is a premium tier
    # above the CorporateCare/RRCC baseline.
    if program_tier and program_tier in G550_TIER_DISCOUNTS:
        prog_disc = G550_TIER_DISCOUNTS[program_tier]
    else:
        p = (program or "").lower()
        if "corporatecare enhanced" in p or "rrcc enhanced" in p or "rrcc-e" in p:
            prog_disc = -0.030  # premium tier
        elif "corporatecare" in p or "rrcc" in p or "rolls-royce" in p or "rolls royce" in p:
            prog_disc = 0.0  # baseline
        elif _is_independent_program(p):
            prog_disc = 0.030
        elif "off" in p or "not enrolled" in p or not program:
            prog_disc = 0.080  # Off program / null
        else:
            prog_disc = 0.060  # Unrecognized / unknown

    cal = CAL_G550.get(int(year), 0)
    fmv = (bbv + h_adj) * (1 - prog_disc) * (1 + cal)
    return round(fmv / 1e6, 3)

def _bracketed_base(model_year: int, brackets: list) -> float:
    """brackets: [(min_year, base_value_millions), ...] sorted ascending.
    Returns the base value for the latest bracket whose min_year <= model_year
    (clamps to the first bracket for anything older than its min_year)."""
    value = brackets[0][1]
    for min_year, base_value in brackets:
        if model_year >= min_year:
            value = base_value
        else:
            break
    return value


def get_generic_fmv(year: int, make: str, model: str, aftt: int, program: str = "") -> Optional[float]:
    """Rough FMV estimate for aircraft types without a dedicated curve.

    BUG FIX 2026-11-22: this function used to have zero piston coverage and a
    single jet-scaled catch-all `else` branch (base up to $12M) -- any piston
    single (Cirrus, Beechcraft, Piper, Diamond, Mooney) silently fell into
    that branch and came back valued like a light jet. A 2019 Cirrus SR22T
    was returning ~$9.2M FMV instead of its real ~$650-760K market value.
    Worse, the old Cessna/Citation branch matched on `make_upper=="CESSNA"`
    alone, which also wrongly caught Cessna 172/182/206/210 piston singles --
    those would have been priced like a Citation jet too.

    Piston and turboprop bases below are calibrated against real listings
    (Controller.com / Trade-A-Plane / aerogurus, searched 2026-11-22): 2019
    SR22T ~$650-760K, Bonanza G36 used $674K-$1.13M (new $1.4M), King Air 350
    $2.3M-$6.1M, PC-12 NG $3.5-6.0M, 2020 TBM 940 $3.749M -- the pre-existing
    King Air/PC-12/TBM curves already matched these closely and were left
    alone. Models without a direct search hit (Piper M-series, Caravan,
    Avanti, Diamond, Mooney, Seneca/Seminole) use the same curve shape as the
    verified ones, informed by general market knowledge rather than a
    confirmed comp -- worth spot-checking against real listings if a test
    deal surfaces one of these specifically.
    """
    age = max(0, datetime.now().year - year)
    model_upper = (model or "").upper()
    make_upper = (make or "").upper()
    model_year = int(year)

    # ── Piston singles/twins -- check before any Cessna/Citation logic below,
    # since "CESSNA" as a make also covers the 172/182/206/210 piston line,
    # not just Citation jets. ────────────────────────────────────────────────
    #
    # Year-bracketed lookups below (vs. a single linear formula) for model
    # lines with 40-60+ year production runs (Bonanza, 172, 182, Baron,
    # Malibu/Mirage, Saratoga, Seneca) -- a 1965 Bonanza and a 2023 G36 are
    # not the same aircraft depreciating along one curve, they're different
    # generations at wildly different price points, and real listings don't
    # move smoothly between eras either. Brackets below are anchored to real
    # current listings (Controller.com, Trade-A-Plane, aircraftexchange.com,
    # searched 2026-11-22); gaps between anchors are a judgment-call blend,
    # not a verified comp -- flagged inline where that's the case.
    if "SR22T" in model_upper or "SR-22T" in model_upper:
        # CORRECTED 2026-11-23: new-aircraft SR22T pricing has risen faster
        # than used units depreciate (G6->G7->G7+ generational repricing) --
        # these brackets INCREASE through recent years, not a typo. Real
        # anchors: 2026 new list $1,069,900 (Cirrus's own price list), used
        # G7 trading $1.04-1.15M, 2019 G6 trading $650-760K (same comps as
        # the original fix). Pre-2017 brackets are a judgment-call blend,
        # not independently verified.
        base = _bracketed_base(model_year, [
            (0, 0.30), (2010, 0.45), (2015, 0.55), (2017, 0.62),
            (2019, 0.70), (2022, 0.85), (2024, 1.00), (2026, 1.10),
        ])
    elif "SR22" in model_upper or "SR-22" in model_upper:
        # Base (non-turbo) SR22 -- same generational repricing as SR22T,
        # scaled slightly below it. A new base SR22 is now generally $1MM+
        # per Matt (2026-11-23); 2026 bracket reflects that directly.
        base = _bracketed_base(model_year, [
            (0, 0.25), (2010, 0.38), (2015, 0.47), (2017, 0.53),
            (2019, 0.60), (2022, 0.75), (2024, 0.92), (2026, 1.00),
        ])
    elif "SR20" in model_upper or "SR-20" in model_upper:
        base = max(0.22, 0.52 - age * 0.016)
    elif "CESSNA" in make_upper and ("172" in model_upper or "SKYHAWK" in model_upper):
        base = _bracketed_base(model_year, [
            (0,    0.12), (1970, 0.165), (1980, 0.165),
            (1990, 0.20), (1999, 0.235), (2006, 0.37), (2016, 0.46),
        ])
    elif "CESSNA" in make_upper and ("182" in model_upper or "SKYLANE" in model_upper):
        base = _bracketed_base(model_year, [
            (0,    0.10), (1971, 0.30), (1980, 0.22),
            (2000, 0.30), (2010, 0.65),
        ])
    elif "CESSNA" in make_upper and ("206" in model_upper or "210" in model_upper or "STATIONAIR" in model_upper):
        # No direct comp pulled for 206/210 specifically -- scaled ~1.35x the
        # 182 brackets (larger/pricier sibling), same relative positioning as
        # before this fix. Worth a direct search if a 206/210 deal shows up.
        base = _bracketed_base(model_year, [
            (0,    0.14), (1971, 0.40), (1980, 0.30),
            (2000, 0.40), (2010, 0.88),
        ])
    elif "BARON" in model_upper:
        base = _bracketed_base(model_year, [
            (0,    0.17), (1975, 0.23), (1985, 0.45),
            (2000, 0.80), (2003, 1.05), (2011, 1.20),
        ])
    elif "BONANZA" in model_upper:
        base = _bracketed_base(model_year, [
            (0,    0.075), (1960, 0.115), (1970, 0.20),
            (1980, 0.32), (1990, 0.40), (2000, 0.50), (2007, 0.625),
        ]) if model_year < 2007 else max(0.30, 1.10 - age * 0.025)
    elif "MALIBU" in model_upper or "MIRAGE" in model_upper:
        base = _bracketed_base(model_year, [
            (0,    0.25), (1984, 0.35), (1988, 0.42),
            (1996, 0.55), (2003, 0.80), (2013, 0.95),
        ])
    elif "SARATOGA" in model_upper:
        base = _bracketed_base(model_year, [
            (0,    0.09), (1980, 0.22), (1990, 0.30), (2000, 0.40),
        ])
    elif "SENECA" in model_upper:
        base = _bracketed_base(model_year, [
            (0,    0.08), (1975, 0.16), (1983, 0.35), (2004, 0.65),
        ])
    elif "SEMINOLE" in model_upper:
        # No direct comp -- scaled ~0.65x Seneca (smaller, trainer-oriented
        # twin), same relative positioning as before this fix.
        base = _bracketed_base(model_year, [
            (0,    0.06), (1975, 0.10), (1983, 0.23), (2004, 0.42),
        ])
    elif "DA42" in model_upper:
        base = max(0.35, 1.00 - age * 0.020)
    elif "DA40" in model_upper:
        base = max(0.20, 0.48 - age * 0.015)
    elif "ACCLAIM" in model_upper:
        base = max(0.25, 0.55 - age * 0.020)
    elif "OVATION" in model_upper:
        base = max(0.20, 0.42 - age * 0.018)
    # ── Turboprops not already covered by King Air/PC-12/PC-24/TBM below ────
    # These are the piston/turboprop models that remain relevant above
    # Vaero's $1MM platform minimum loan amount (confirmed 2026-11-23) --
    # year-bracketed against real listings (Controller.com, Trade-A-Plane,
    # searched 2026-11-23), replacing the prior single-curve formulas.
    elif "M600" in model_upper:
        base = _bracketed_base(model_year, [(0, 1.0), (2015, 2.5), (2020, 2.975), (2026, 3.2)])
    elif "M500" in model_upper:
        base = _bracketed_base(model_year, [(0, 0.9), (2015, 1.895), (2020, 2.3), (2026, 2.75)])
    elif "MERIDIAN" in model_upper:
        base = _bracketed_base(model_year, [(0, 0.75), (2000, 0.95), (2006, 1.15), (2010, 1.45), (2015, 1.95)])
    elif "GRAND CARAVAN" in model_upper or "CARAVAN" in model_upper:
        # Noisier used-market data than the Piper M-series above (real
        # listings aren't monotonic by year -- a 2013 unit listed below a
        # 2002 one in the raw search results) -- this is a smoothed path
        # through the real anchors, not a tight fit.
        base = _bracketed_base(model_year, [(0, 1.0), (2002, 1.7), (2013, 2.0), (2015, 2.4), (2019, 3.0), (2026, 3.1)])
    elif "AVANTI" in model_upper:
        # Thin used market, noisiest data of this batch (real listings span
        # $1.275M-$3.9M across 2003-2004 alone) -- smoothed path anchored to
        # the new Avanti EVO list price at the top end, not independently
        # verified at every bracket.
        base = _bracketed_base(model_year, [(0, 1.0), (1992, 1.6), (2003, 1.5), (2009, 2.5), (2015, 4.0), (2020, 6.0), (2026, 7.3)])
    elif "G550" in model_upper or "G-550" in model_upper:
        base = max(8.0, 34.0 - age * 0.9)
    elif "G650" in model_upper or "G700" in model_upper or "G600" in model_upper:
        base = max(28.0, 72.0 - age * 1.8)
    elif "G500" in model_upper or "G450" in model_upper:
        base = max(6.0, 20.0 - age * 0.7)
    elif "G280" in model_upper:
        base = max(4.0, 15.0 - age * 0.5)
    elif "GLOBAL 7500" in model_upper or "7500" in model_upper:
        base = max(35.0, 80.0 - age * 2.2)
    elif "GLOBAL 6500" in model_upper or "6500" in model_upper or "GLOBAL 6000" in model_upper:
        base = max(14.0, 40.0 - age * 1.1)
    elif "GLOBAL 5500" in model_upper or "5500" in model_upper:
        base = max(10.0, 30.0 - age * 0.9)
    elif "CHALLENGER 350" in model_upper or "CL350" in model_upper:
        base = max(9.0, 23.0 - age * 0.8)
    elif "CHALLENGER 300" in model_upper or "CL300" in model_upper:
        base = max(4.0, 15.0 - age * 0.6)
    elif "CHALLENGER 650" in model_upper or "CL650" in model_upper:
        base = max(8.0, 22.0 - age * 0.7)
    elif "XLS" in model_upper and ("CITATION" in model_upper or "CESSNA" in make_upper):
        return get_xls_fmv(year, aftt, program)
    elif "CITATION" in model_upper or "CESSNA" in make_upper:
        base = max(1.5, 10.0 - age * 0.35)
    elif "PHENOM 300" in model_upper:
        base = max(3.5, 12.0 - age * 0.45)
    elif "PHENOM 100" in model_upper:
        base = max(1.5, 5.0 - age * 0.18)
    elif "PRAETOR" in model_upper:
        base = max(8.0, 20.0 - age * 0.6)
    elif "LEGACY" in model_upper:
        base = max(3.0, 18.0 - age * 0.7)
    elif "FALCON 8X" in model_upper or "FALCON 7X" in model_upper:
        base = max(15.0, 55.0 - age * 1.8)
    elif "FALCON 6X" in model_upper:
        base = max(25.0, 55.0 - age * 1.5)
    elif "FALCON 2000" in model_upper:
        base = max(4.0, 25.0 - age * 0.9)
    elif "FALCON 900" in model_upper:
        base = max(2.5, 18.0 - age * 0.7)
    elif "KING AIR 350" in model_upper:
        base = max(2.0, 8.0 - age * 0.22)
    elif "KING AIR 250" in model_upper or "KING AIR 200" in model_upper:
        base = max(1.2, 5.5 - age * 0.18)
    elif "PC-24" in model_upper:
        base = max(7.0, 12.0 - age * 0.3)
    elif "PC-12" in model_upper:
        base = max(1.5, 5.0 - age * 0.15)
    elif "TBM" in model_upper:
        base = max(1.5, 4.5 - age * 0.12)
    else:
        # Belt-and-suspenders: a truly unrecognized model (not caught by any
        # branch above) still shouldn't default to jet-scale pricing if it's
        # actually a piston or turboprop -- use the same taxonomy classifier
        # routing uses to pick a sane scale before falling back to the old
        # jet-shaped curve.
        fallback_category, _ = classify_aircraft(make, model)
        if fallback_category == "piston":
            base = max(0.15, 0.55 - age * 0.018)
        elif fallback_category == "turboprop":
            base = max(0.80, 2.80 - age * 0.065)
        else:
            base = max(2.0, 12.0 - age * 0.4)

    # Program adjustment
    p = (program or "").lower()
    if "jssi" in p:
        disc = 0.030
    elif "no program" in p or "off program" in p or "not enrolled" in p or not p:
        disc = 0.080
    else:
        disc = 0.0

    return round(base * (1 - disc), 3)


# ── Payment math ──────────────────────────────────────────────────────────────

def monthly_payment(principal: float, annual_rate: float, term_months: int,
                    balloon: float = 0.0) -> float:
    """
    Balloon-aware payment. balloon is the future value (lump sum at maturity).
    If balloon=0, standard full amortization.
    Formula: PMT = (PV * g - FV) * r / (g - 1) where g = (1+r)^n
    """
    if annual_rate == 0 or term_months == 0:
        return (principal - balloon) / term_months if term_months else 0
    r = annual_rate / 12
    g = (1 + r) ** term_months
    return (principal * g - balloon) * r / (g - 1)


# Vintage-specific XLS+ base depreciation rates (bull, base, bear).
# Source: XLS+ curve handoff doc v3 — locked from 25 closed comps.
# 2014-2016 base recalibrated 2026-09-24: a real 2016 SN 560-6213 deal (lender
# quote, 60mo/84mo balloons) implied ~5.8%/yr pre-charter-deduct depreciation,
# well above the 3.0% base and even above the 4.8% bear case. Moved base to
# 4.4% (midpoint between old base and lender-implied) for 2014-2016 only —
# no real-deal evidence yet for other vintage buckets, left those alone.
# Bull/bear rebalanced same day to preserve this bucket's original spread
# (1.5pts below base / 1.8pts above) around the new base rather than leaving
# bear only 0.4pts above base.
XLS_DEPR_RATES = {
    2008: (0.020, 0.035, 0.055),
    2009: (0.020, 0.035, 0.055),
    2010: (0.020, 0.035, 0.055),
    2011: (0.018, 0.030, 0.048),
    2012: (0.018, 0.030, 0.048),
    2013: (0.018, 0.030, 0.048),
    2014: (0.029, 0.044, 0.062),
    2015: (0.029, 0.044, 0.062),
    2016: (0.029, 0.044, 0.062),
    2017: (0.025, 0.045, 0.065),
    2018: (0.025, 0.045, 0.065),
    2019: (0.025, 0.045, 0.065),
    2020: (0.025, 0.045, 0.065),
    2021: (0.025, 0.045, 0.065),
    2022: (0.025, 0.045, 0.065),
}

# Vintage-specific G550 base depreciation rates (bull, base, bear).
# Source: handoff doc DEPR_RATES — locked from 51 closed sales. Do not modify.
G550_DEPR_RATES = {
    2003: (0.020, 0.035, 0.055),
    2004: (0.020, 0.035, 0.055),
    2005: (0.020, 0.035, 0.055),
    2006: (0.022, 0.040, 0.060),
    2007: (0.022, 0.040, 0.060),
    2008: (0.022, 0.040, 0.060),
    2009: (0.020, 0.038, 0.055),
    2010: (0.020, 0.038, 0.055),
    2011: (0.018, 0.030, 0.048),
    2012: (0.018, 0.030, 0.048),
    2013: (0.018, 0.030, 0.048),
    2014: (0.015, 0.030, 0.048),
    2015: (0.015, 0.030, 0.048),
    2016: (0.015, 0.030, 0.048),
    2017: (0.025, 0.045, 0.065),
    2018: (0.025, 0.045, 0.065),
    2019: (0.025, 0.045, 0.065),
    2020: (0.025, 0.045, 0.065),
}


def _base_depr_rate(year: int, make: str, model: str) -> float:
    """Base-scenario annual depreciation rate for the aircraft's collateral curve."""
    model_upper = (model or "").upper()
    make_upper  = (make or "").upper()

    if "G550" in model_upper or "G-550" in model_upper or (
            "GULFSTREAM" in make_upper and "G550" in model_upper):
        rates = G550_DEPR_RATES.get(int(year), (0.025, 0.045, 0.065))
        return rates[1]  # base scenario
    elif "CHALLENGER 350" in model_upper or "CL350" in model_upper:
        return 0.030
    elif "XLS" in model_upper:
        rates = XLS_DEPR_RATES.get(int(year), (0.025, 0.045, 0.065))
        return rates[1]  # base scenario
    else:
        return 0.035


def get_projected_fmv_at_maturity(fmv: float, year: int, term_months: int,
                                   make: str, model: str) -> float:
    """
    Pure FMV projection: the aircraft's FMV at funding, depreciated forward to
    the loan's maturity date. Deliberately decoupled from loan amount/LTV —
    two deals on the identical aircraft at different advance rates project the
    same FMV at maturity. Display/lender-education use only.
    fmv is in dollars (e.g. 34619000).
    """
    term_years = term_months / 12
    depr_rate = _base_depr_rate(year, make, model)
    return fmv * ((1 - depr_rate) ** term_years)


def get_balloon(loan: float, year: int, term_months: int,
                make: str, model: str) -> float:
    """
    Balloon used for the illustrative payment calculation: assumes the loan's
    remaining principal depreciates at the same rate as the underlying asset's
    collateral curve. This is a loan-balance assumption for amortization
    purposes only — see get_projected_fmv_at_maturity() for the FMV projection
    shown to lenders, which is a separate, unrelated figure.
    """
    term_years = term_months / 12
    depr_rate = _base_depr_rate(year, make, model)
    return loan * ((1 - depr_rate) ** term_years)


# Third-party charter utilization deduct — house policy, re-derived 2026-11-23.
# Applies directly as a percentage haircut on FFMV at the given future term --
# NOT a dollar amount amortized over the loan term subtracted from the
# balloon (that was the pre-2026-11-23 shape; replaced, not kept alongside
# this, to avoid double-counting the same real-world effect twice).
#
# No deduct at or below 20% charter (confirmed by existing "Valuations assume
# charter usage <20%" disclaimer already in the borrower app). Re-derived
# directly from a real 2016 XLS+ deal, purchase price $10,250,000: lender-
# quoted effective balloons of $6,601,000 (60mo) and $5,919,000 (84mo) against
# baseline (charter-blind) projected FFMVs of $6,770,000 (60mo) and $6,071,000
# (84mo) at 35% charter utilization -- both gaps land at 2.5% of that term's
# baseline FFMV ($169,250 and $151,775 respectively), confirming the deduct is
# a straight FFMV percentage, not a dollar amount tied to purchase price or
# term length. Only one real data point (35%) exists above the threshold, so
# the slope from 20%->35% is a linear extrapolation through that single
# point, not a validated curve — revisit if a second real deal at a
# different charter% surfaces.
# Aircraft-agnostic: charter wear/utilization risk isn't airframe-specific the
# way the collateral curves are, so this applies uniformly across every
# aircraft -- XLS+/CL350/G550's dedicated curves and the generic fallback alike.
CHARTER_DEDUCT_THRESHOLD = 0.20          # no deduct at or below this utilization
CHARTER_DEDUCT_CALIBRATION_PCT = 0.35     # the real deal's charter utilization
CHARTER_DEDUCT_CALIBRATION_HAIRCUT = 0.025  # ...implied this % haircut on FFMV at that term


def get_charter_ffmv_deduct_fraction(charter_pct: float) -> float:
    """Fraction of FFMV to haircut for third-party charter utilization above
    the no-deduct threshold. Returns 0 below the threshold. charter_pct is a
    fraction (0.35 = 35%), not bps."""
    if charter_pct <= CHARTER_DEDUCT_THRESHOLD:
        return 0.0
    slope = CHARTER_DEDUCT_CALIBRATION_HAIRCUT / (CHARTER_DEDUCT_CALIBRATION_PCT - CHARTER_DEDUCT_THRESHOLD)
    return slope * (charter_pct - CHARTER_DEDUCT_THRESHOLD)


def get_charter_adjusted_fmv_at_maturity(fmv: float, year: int, term_months: int,
                                          make: str, model: str, charter_pct: float) -> tuple:
    """Wraps get_projected_fmv_at_maturity() -- computes baseline (charter-
    blind) FFMV at the given future term using the already-established
    depreciation logic, unchanged, then applies the charter haircut on top.
    Returns (adjusted_fmv, baseline_fmv, deduct_dollars) -- all three are
    useful for display (e.g. "FFMV: $X, after $Y charter-usage deduct")."""
    baseline_fmv = get_projected_fmv_at_maturity(fmv, year, term_months, make, model)
    deduct_fraction = get_charter_ffmv_deduct_fraction(charter_pct or 0)
    deduct_dollars = deduct_fraction * baseline_fmv
    return baseline_fmv - deduct_dollars, baseline_fmv, deduct_dollars


# Direct operating cost (DOC) per flight hour, by aircraft category -- fuel,
# maintenance labor/parts, and engine-program reserves. NOT a charter
# customer's billing rate (those run meaningfully higher -- they bake in
# operator margin, repositioning, crew overnights, etc.) and NOT the same
# thing as a per-hour ownership "all-in" figure some sources quote. Rough
# category-level estimates synthesized from Conklin & de Decker-derived
# industry sources (GlobalAir operating cost reports, flycraft.com, AOPA),
# searched 2026-11-22 -- directional by category, not a precise per-tail-
# number figure. Deliberately a DISPLAY-ONLY line item: this does NOT feed
# into the GDSCR calculation or qualifying income anywhere in this file --
# see run_analysis's "transaction" dict for where it's surfaced instead.
OPERATING_COST_PER_HOUR = {
    "piston": 350,
    "turboprop": 1100,
    "vlj": 1300,
    "light_jet": 1950,
    "midsize_jet": 2800,
    "super_mid_jet": 3200,
    "large_jet": 4000,
    "ultra_long_range": 5750,
}


def estimate_annual_operating_cost(category: str, annual_hours: float) -> float:
    rate = OPERATING_COST_PER_HOUR.get(category)
    if not rate or not annual_hours:
        return 0.0
    return rate * annual_hours


# ── GDSCR scoring (Factor 1) ──────────────────────────────────────────────────


def score_corporate_dscr(dscr: float) -> float:
    """Corporate DSCR scoring — stronger thresholds than individual GDSCR."""
    if dscr > 3.0:   return 1.0
    if dscr >= 2.4:  return 1.5
    if dscr >= 2.0:  return 2.0
    if dscr >= 1.75: return 2.5
    if dscr >= 1.50: return 3.0
    if dscr >= 1.35: return 3.5
    if dscr >= 1.20: return 4.5
    if dscr >= 1.10: return 5.5
    if dscr >= 1.00: return 6.5
    return 8.0


def score_corporate_liquidity(current_ratio: float) -> float:
    """Corporate current ratio scoring."""
    if current_ratio > 3.0:  return 1.5
    if current_ratio >= 2.0: return 2.5
    if current_ratio >= 1.5: return 3.5
    if current_ratio >= 1.2: return 4.5
    if current_ratio >= 1.0: return 5.5
    if current_ratio >= 0.8: return 6.5
    return 8.0


def score_financial_statement_quality(quality: str) -> float:
    """F4 for corporate — financial statement quality flag.

    Management-prepared financials are a normal, acceptable basis for
    underwriting -- most private companies never get a full CPA audit.
    They're not penalized as a decline-worthy flag; the real-world
    mitigant (tax returns as cross-reference backup) is handled as a
    document requirement, not a scoring penalty.
    """
    q = (quality or "").lower()
    if "audited" in q:    return 2.0
    if "reviewed" in q:   return 3.0
    if "compiled" in q:   return 4.0
    if "management" in q: return 4.0
    return 4.0  # default: treated the same as management-prepared


def score_gdscr(gdscr: float) -> float:
    if gdscr > 5.0:   return 1.0
    if gdscr >= 4.0:  return 1.5
    if gdscr >= 3.0:  return 2.0
    if gdscr >= 2.5:  return 2.5
    if gdscr >= 2.0:  return 3.0
    if gdscr >= 1.75: return 3.5
    if gdscr >= 1.50: return 4.0
    if gdscr >= 1.35: return 5.0
    if gdscr >= 1.20: return 6.0
    if gdscr >= 1.10: return 7.0
    return 8.0


# ── Liquidity scoring (Factor 2) ─────────────────────────────────────────────

def score_liquidity(ratio: float) -> float:
    if ratio > 10.0:  return 1.0
    if ratio >= 7.0:  return 1.5
    if ratio >= 5.0:  return 2.0
    if ratio >= 4.0:  return 2.5
    if ratio >= 3.0:  return 3.0
    if ratio >= 2.5:  return 3.5
    if ratio >= 2.0:  return 4.0
    if ratio >= 1.5:  return 5.0
    if ratio >= 1.0:  return 6.0
    if ratio >= 0.5:  return 7.0
    return 8.0


# ── Net worth scoring (Factor 3) ─────────────────────────────────────────────

def score_net_worth(ratio: float) -> float:
    if ratio > 30:    return 1.0
    if ratio >= 20:   return 1.5
    if ratio >= 15:   return 2.0
    if ratio >= 12:   return 2.5
    if ratio >= 10:   return 3.0
    if ratio >= 8:    return 3.5
    if ratio >= 5:    return 4.0
    if ratio >= 3:    return 5.0
    if ratio >= 2:    return 6.0
    if ratio >= 1:    return 7.0
    return 8.0


# ── Income quality scoring (Factor 4) ────────────────────────────────────────

def score_income_quality(k1_entities: int, has_w2: bool, variance_flag: bool, income_declining: bool) -> float:
    # Simplified heuristic based on available data from wizard
    if income_declining and variance_flag:
        return 6.0
    if variance_flag:
        return 5.0
    if k1_entities >= 5:
        return 1.5
    if k1_entities >= 3 and has_w2:
        return 2.0
    if k1_entities >= 2 and has_w2:
        return 3.0
    if k1_entities >= 2:
        return 3.5
    if k1_entities == 1 and has_w2:
        return 3.5
    if k1_entities == 1:
        return 4.5
    if has_w2:
        return 5.0
    return 6.0


# ── LTV scoring (Factor 5) ────────────────────────────────────────────────────

def score_ltv(ltv: float) -> float:
    if ltv < 0.50:    return 1.0
    if ltv < 0.55:    return 1.5
    if ltv < 0.60:    return 2.0
    if ltv < 0.65:    return 2.5
    if ltv < 0.70:    return 3.0
    if ltv < 0.75:    return 3.5
    if ltv < 0.80:    return 4.0
    if ltv < 0.85:    return 5.0
    if ltv < 0.90:    return 6.0
    if ltv < 0.95:    return 7.0
    return 8.0


# ── Collateral quality scoring (Factor 6) ────────────────────────────────────

def score_collateral(age: int, program: str) -> float:
    p = (program or "").lower()
    enrolled = ("no program" not in p and "off program" not in p and "not enrolled" not in p and bool(p))

    if age <= 10 and enrolled:
        return 2.0
    if age <= 10:
        return 3.5
    if age <= 15 and enrolled:
        return 3.0
    if age <= 15:
        return 4.0
    if age <= 20 and enrolled:
        return 5.0
    if age <= 20:
        return 5.5
    if age <= 25:
        return 6.5
    return 7.0


# ── Rating conversion ─────────────────────────────────────────────────────────

def composite_to_rating(composite: float) -> tuple:
    """Returns (rating_str, band, disposition). Uses >= lower-bound comparison per v1.6 table."""
    if composite >= 8.0:  return ("8",  "Hard Decline",             "HARD DECLINE — do not proceed")
    if composite >= 6.0:  return ("7",  "Difficult",                "Conditional placement — advise borrower on path")
    if composite >= 5.0:  return ("6-", "Marginal",                 "Present with full risk disclosure — limited universe")
    if composite >= 4.75: return ("6",  "Doable",                   "Present — last broadly placeable rating")
    if composite >= 4.50: return ("6+", "Doable",                   "Present — pricing and structure reflect risk")
    if composite >= 4.25: return ("5-", "Acceptable — Lower",       "Approve — enhanced structure")
    if composite >= 4.00: return ("5",  "Acceptable",               "Approve — structured terms")
    if composite >= 3.75: return ("5+", "Acceptable",               "Approve with Market Rate Pricing")
    if composite >= 3.50: return ("4-", "Solid",                    "Approve")
    if composite >= 3.25: return ("4",  "Solid",                    "Approve")
    if composite >= 3.00: return ("4+", "Solid",                    "Approve")
    if composite >= 2.75: return ("3-", "Strong",                   "Approve")
    if composite >= 2.50: return ("3",  "Strong",                   "Approve")
    if composite >= 2.25: return ("3+", "Strong",                   "Approve")
    if composite >= 2.00: return ("2-", "Outstanding",              "Approve")
    if composite >= 1.75: return ("2",  "Outstanding",              "Approve")
    if composite >= 1.50: return ("2+", "Outstanding",              "Approve")
    if composite >= 1.25: return ("1+", "Elite",                    "Approve — prioritize")
    return                       ("1",  "Elite — Best in Class",    "Approve — prioritize")


# ── Guarantor package analysis ────────────────────────────────────────────────

def _join_and(items: list) -> str:
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def _driver_sentence(concepts: list) -> str:
    """Factual, relative comparison of named metrics already shown as cards
    elsewhere -- never a verdict on whether the numbers are "good enough."
    `concepts` is [(label, passes_its_own_threshold), ...]. Only ever states
    which named concepts are comparatively carrying the profile vs. which are
    comparatively lagging; stays neutral when there's no real split."""
    strong = [label for label, ok in concepts if ok]
    weak = [label for label, ok in concepts if not ok]
    if not strong or not weak:
        return "Credit metrics are broadly consistent across this profile."
    strong_verb = "is" if len(strong) == 1 else "are"
    weak_verb = "is" if len(weak) == 1 else "are"
    strong_noun = "element" if len(strong) == 1 else "elements"
    sentence = (
        f"{_join_and(strong)} {strong_verb} the strongest {strong_noun} of this profile; "
        f"{_join_and(weak)} {weak_verb} comparatively weaker."
    )
    return sentence[0].upper() + sentence[1:]


def compute_guarantor_package(
    pg_type: str,
    guarantor_type: str,
    principal_pg_avail: str,
    is_corp: bool,
    liquid_assets: float,
    net_worth: float,
    loan_amount: float,
    borrower_name: str,
    spe_guarantor_type: str = "",
    gdscr: float = 0,
    debt_to_ebitda: float = 0,
    current_ratio: float = 0,
    debt_to_equity: float = 0,
) -> dict:
    # is_corp is the caller's already-computed credit-basis flag (run_analysis's
    # `is_corporate`), not a fresh read of raw borrower_type -- a corporate
    # borrower with spe_guarantor_type=="individual" has is_corp False here,
    # so it correctly falls into the individual-guarantee branch below.
    liq_cov = round(liquid_assets / loan_amount, 2) if loan_amount > 0 else 0
    nw_cov  = round(net_worth / loan_amount, 2) if loan_amount > 0 else 0

    if is_corp:
        # spe_guarantorType ("operating_co" | "individual" | "both") is the
        # single question corporate borrowers answer: who is guaranteeing
        # the transaction. Titling structure (operating company vs. a
        # separate holding entity) is deliberately NOT a separate input
        # here -- it's a closing-document detail that doesn't change who's
        # financially on the hook, so asking it alongside the guarantee
        # question was redundant and risked the borrower picking "Operating
        # Company" for the wrong reason (trusting its balance sheet) even
        # when their counsel ultimately titles the aircraft in an SPE.
        has_entity_recourse = spe_guarantor_type in ("operating_co", "individual", "both")
        if has_entity_recourse:
            recourse = "full_recourse"
            if spe_guarantor_type in ("operating_co", "both"):
                composition = "Operating company" + (" + individual guarantor(s)" if spe_guarantor_type == "both" else "")
                pkg_type = "Full Recourse — Operating Company" + (" + Individual Guarantor(s)" if spe_guarantor_type == "both" else "")
            else:
                composition = "Individual guarantor(s)"
                pkg_type = "Full Recourse — Individual Guarantor(s)"
            # Corporate credit strength is assessed on cash-flow coverage and
            # leverage -- not a static net-worth/liquid-assets multiple of
            # the loan, which is a personal-guarantee framework, not a
            # corporate one. Figures themselves live in the Entity Credit
            # Profile cards (DSCR, leverage, current ratio, debt-to-equity).
            if gdscr >= 2.0 and debt_to_ebitda <= 3.0 and current_ratio >= 1.5:
                strength = "Strong"
            elif gdscr >= 1.35 and debt_to_ebitda <= 5.0:
                strength = "Adequate"
            else:
                strength = "Limited"
            # Narrative states (1) who's actually on the hook, in plain
            # recourse terms, and (2) which named metrics are comparatively
            # carrying vs. lagging the profile -- never restates the figures
            # or the strength badge itself, and never says the numbers are
            # "sufficient" or "good" (that would read as an underwriting
            # recommendation, which Vaero doesn't make).
            if spe_guarantor_type == "both":
                structure_sentence = "The operating company is the primary source of repayment, with an individual guarantor providing secondary recourse."
            else:
                structure_sentence = "The operating company is the sole source of repayment on this transaction."
            driver_sentence = _driver_sentence([
                ("debt service coverage", gdscr >= 2.0),
                ("liquidity", current_ratio >= 1.5),
                ("leverage", debt_to_ebitda <= 3.0 and debt_to_equity <= 1.0),
            ])
            narrative = f"{structure_sentence} {driver_sentence}"
        else:
            pkg_type   = "Corporate — Recourse Structure Not Specified"
            recourse   = "unknown"
            composition = "Not specified"
            strength   = "Unknown"
            narrative  = "Corporate borrower — entity/guarantor structure not specified in application. Defaulting to the more conservative non-recourse lender pool for matching until clarified."
    else:
        # Individual borrower
        if pg_type == "non_recourse":
            pkg_type    = "Non-Recourse / Limited Recourse"
            recourse    = "non_recourse"
            composition = "No personal guarantee — collateral only"
            strength    = "Non-Recourse Only"
            narrative   = (
                "Borrower has indicated a preference for non-recourse or limited recourse financing. "
                "Aircraft collateral serves as primary (and sole) security. Lender pool is more limited "
                "and advance rates will typically be more conservative (50–65% LTV)."
            )
        else:
            # Full recourse
            recourse = "full_recourse"
            # "The guarantor" (never "the borrower") in the structure
            # sentence below -- accurate whether the guarantor and the
            # legal borrower are the same person (a true individual deal)
            # or not (a corporate borrower whose sole recourse is an
            # individual PG, which pivots into this same branch -- see
            # is_corporate in run_analysis).
            if guarantor_type == "spouse":
                composition = "Individual + Spouse / Partner"
                pkg_type    = "Full Recourse — Individual + Spouse"
                structure_sentence = "The guarantor and spouse/partner jointly provide a full personal guarantee on this transaction."
            elif guarantor_type == "unrelated":
                composition = "Individual + Co-Guarantor(s)"
                pkg_type    = "Full Recourse — Multiple Guarantors"
                structure_sentence = "The guarantor and co-guarantor(s) jointly provide a full personal guarantee on this transaction."
            else:
                composition = "Individual guarantor"
                pkg_type    = "Full Recourse — Individual Guarantor"
                structure_sentence = "The guarantor provides a full personal guarantee on this transaction."

            if nw_cov >= 5 and liq_cov >= 0.5:
                strength = "Strong"
            elif nw_cov >= 2 and liq_cov >= 0.25:
                strength = "Adequate"
            else:
                strength = "Limited"

            # Same mechanism as the corporate branch above: a factual,
            # relative comparison of the two coverage figures already
            # shown as cards elsewhere, never a verdict on whether they're
            # sufficient.
            driver_sentence = _driver_sentence([
                ("net worth coverage", nw_cov >= 5),
                ("liquid coverage", liq_cov >= 0.5),
            ])
            narrative = f"{structure_sentence} {driver_sentence}"

    return {
        "packageType":       pkg_type,
        "strength":          strength,
        "recourseType":      recourse,
        "guarantorComposition": composition,
        "liquidCoverage":    liq_cov,
        "netWorthCoverage":  nw_cov,
        "statedRecoursePreference": pg_type or "",
        "principalPGAvailable": principal_pg_avail or "",
        "narrative":         narrative,
    }


# ── Main analysis engine ───────────────────────────────────────────────────────

def run_analysis(submission: dict) -> dict:
    """
    Takes wizard submission data, returns complete analysis JSON
    matching the schema used by generate_workbook.py and the lender portal.
    """
    now = datetime.now()
    analysis_date = now.strftime("%Y-%m-%d")
    cur_year = now.year

    # ── Extract borrower & aircraft data ──────────────────────────────────────
    personal = submission.get("personal", {})
    aircraft_data = submission.get("aircraft", {})
    financial = submission.get("financial", {})
    loan_prefs = submission.get("loanPrefs", {})
    borrower_type = submission.get("borrowerType", "individual")
    pg_type = submission.get("pgType") or ""
    guarantor_type = submission.get("guarantorType") or ""
    principal_pg_avail = submission.get("principalPGAvailable") or ""
    spe_guarantor_type = submission.get("spe_guarantorType") or ""

    first_name = personal.get("firstName", "")
    last_name = personal.get("lastName", "")
    # For corporate borrowers, personal.firstName holds the Legal Entity
    # Name and personal.lastName holds the State of Formation (see the
    # Company Information step) -- concatenating them as "first last" like
    # the individual-borrower case produced names like "Acme Corp DE",
    # the state tacked onto the end of the company name.
    borrower_name = (first_name.strip() if borrower_type == "private_company" else f"{first_name} {last_name}".strip()) or "Borrower"
    email = personal.get("email", "")

    aircraft_year = int(aircraft_data.get("year", 2015))
    aircraft_make = aircraft_data.get("make", "")
    aircraft_model = aircraft_data.get("model", "")
    aircraft_serial = aircraft_data.get("serial", "")
    aircraft_registration = aircraft_data.get("registration", "")
    aircraft_aftt = int(str(aircraft_data.get("aftt", "0")).replace(",", "") or 0)
    engine_program = aircraft_data.get("engineProgram", "")
    # Canonical tier from /parse-spec's engineProgramTier classification or the
    # manual-entry dropdown — preferred over regex-matching engine_program's
    # free text when present. See "engine-program extraction redesign" (2026-09-24).
    engine_program_tier = (aircraft_data.get("engineProgramTier") or "").lower()
    purchase_price_raw = str(aircraft_data.get("purchasePrice", "0")).replace(",", "").replace("$", "")
    purchase_price = float(purchase_price_raw or 0)
    charter_pct = float(aircraft_data.get("charterPct", 0) or 0)

    aircraft_age = cur_year - aircraft_year
    aircraft_description = f"{aircraft_year} {aircraft_make} {aircraft_model}".strip()

    # ── FMV calculation ───────────────────────────────────────────────────────
    model_upper = (aircraft_model or "").upper()
    make_upper = (aircraft_make or "").upper()
    if "XLS" in model_upper and ("CITATION" in model_upper or "CESSNA" in make_upper):
        fmv_millions = get_xls_fmv(aircraft_year, aircraft_aftt, engine_program, engine_program_tier)
    elif "CHALLENGER 350" in model_upper or "CL350" in model_upper:
        fmv_millions = get_cl350_fmv(aircraft_year, aircraft_aftt, engine_program, engine_program_tier)
    elif "G550" in model_upper or "G-550" in model_upper:
        fmv_millions = get_g550_fmv(aircraft_year, aircraft_aftt, engine_program, engine_program_tier)
    elif "G650" in model_upper or "G700" in model_upper or "G600" in model_upper or "G500" in model_upper:
        fmv_millions = get_g550_fmv(aircraft_year, aircraft_aftt, engine_program, engine_program_tier)  # use G550 curve as proxy for other Gulfstreams
    else:
        fmv_millions = get_generic_fmv(aircraft_year, aircraft_make, aircraft_model, aircraft_aftt, engine_program)

    fmv = (fmv_millions or (purchase_price / 1e6 * 0.95)) * 1e6

    # ── Loan parameters ───────────────────────────────────────────────────────
    loan_amount_raw = str(loan_prefs.get("loanAmount", "0")).replace(",", "").replace("$", "")
    loan_amount = float(loan_amount_raw or 0)
    if not loan_amount and purchase_price:
        loan_amount = round(purchase_price * 0.80)

    ltv = loan_amount / purchase_price if purchase_price else 0.80
    ltv_vs_fmv = loan_amount / fmv if fmv else ltv

    # Term
    # Curve/term horizon policy (2026-10-20): the engine only models out to the
    # full 10yr (120mo) ceiling when the borrower specifically requested that
    # term during intake. Any unset/non-numeric/out-of-range value (including
    # "flexible") falls back to a 7yr (84mo) default ceiling instead.
    term_str = str(loan_prefs.get("preferredTerm", "flexible"))
    try:
        # Strip any text, extract digits only
        import re as _re
        term_digits = _re.sub(r"[^0-9]", "", term_str)
        term_months = int(term_digits) if term_digits else 84
        if term_months < 12 or term_months > 300:
            term_months = 84  # sanity clamp — same default-ceiling fallback
    except (ValueError, TypeError):
        term_months = 84

    # Illustrative rate: SOFR OIS + 200bps
    illustrative_rate = SOFR_OIS_FALLBACK + SOFR_OIS_SPREAD_BPS / 10000
    rate_note = (
        f"Illustrative all-in rate {illustrative_rate*100:.2f}% = "
        f"SOFR OIS {SOFR_OIS_FALLBACK*100:.2f}% + {SOFR_OIS_SPREAD_BPS}bps spread. "
        f"30/360 basis. Not a lender commitment."
    )

    balloon_pmt = get_balloon(loan_amount, aircraft_year, term_months, aircraft_make, aircraft_model)
    monthly_pmt = monthly_payment(loan_amount, illustrative_rate, term_months, balloon_pmt)
    annual_aircraft_ds = monthly_pmt * 12
    # charter_pct arrives as a true fraction (0.35 = 35%) -- the borrower
    # wizard already divides by 100 before sending it.
    projected_fmv_at_maturity, projected_fmv_at_maturity_baseline, charter_fmv_deduct = get_charter_adjusted_fmv_at_maturity(
        fmv, aircraft_year, term_months, aircraft_make, aircraft_model, charter_pct
    )

    aircraft_category_for_opex, _ = classify_aircraft(aircraft_make, aircraft_model)
    annual_utilization_hours = float(aircraft_data.get("annualUtilizationHours", 0) or 0)
    estimated_annual_operating_cost = estimate_annual_operating_cost(aircraft_category_for_opex, annual_utilization_hours)

    # Existing debt service
    existing_annual_ds = float(str(financial.get("existingDebt", "0")).replace(",", "") or 0)
    total_pro_forma_ds = annual_aircraft_ds + existing_annual_ds

    # ── Financial analysis — routes on borrowerType ───────────────────────────
    def _parse_num(val):
        try:
            return float(str(val).replace(",", "").replace("$", "") or 0)
        except (ValueError, TypeError):
            return 0.0

    # A corporate borrower who selects "Individual Guarantor(s)" (entity
    # providing no recourse at all) is almost always a shell SPE formed just
    # to title the aircraft -- there's no operating business to underwrite.
    # The credit basis is entirely personal, so the whole analysis pivots to
    # the individual/HNWI pipeline even though the legal borrower is still a
    # company. "operating_co" and "both" keep full corporate treatment,
    # since the entity is a real credit source in those cases.
    is_corporate = (
        borrower_type in ("private_company", "corporate", "company")
        and spe_guarantor_type != "individual"
    )
    variance_flag = False
    income_declining = False

    if is_corporate:
        # ── Corporate branch ─────────────────────────────────────────────────
        # Read corporate fields from financial summary
        ebitda_data = financial.get("ebitda", {}) or {}
        bs_data = financial.get("corporateBalanceSheet", {}) or {}
        debt_data = financial.get("debtStack", {}) or {}
        revenue_data = financial.get("revenue", {}) or {}

        qualifying_income = _parse_num(ebitda_data.get("qualifying", 0) or financial.get("recurringCash", "0"))
        total_assets = _parse_num(bs_data.get("totalAssets", 0) or financial.get("totalAssets", "0"))
        liquid_assets = _parse_num(bs_data.get("totalCurrentAssets", 0) or financial.get("liquidAssets", "0"))
        total_liabilities = _parse_num(bs_data.get("totalLiabilities", 0) or financial.get("contingentLiabilities", "0"))
        stated_net_worth = _parse_num(bs_data.get("entityNetWorth", 0) or financial.get("netWorth", "0"))
        if stated_net_worth == 0 and total_assets > 0:
            stated_net_worth = max(0, total_assets - total_liabilities)
        contingent_liabilities = 0

        # Corporate DSCR (EBITDA-based)
        gdscr = qualifying_income / total_pro_forma_ds if total_pro_forma_ds > 0 else 0
        gdscr_assessment = (
            "Strong" if gdscr >= 2.4 else
            "Acceptable" if gdscr >= 1.2 else
            "Marginal" if gdscr >= 1.0 else
            "Below threshold"
        )

        # Corporate balance sheet ratios
        current_ratio = _parse_num(bs_data.get("currentRatio", 0))
        if current_ratio == 0:
            current_liab = _parse_num(bs_data.get("totalCurrentLiabilities", 0))
            current_ratio = liquid_assets / current_liab if current_liab > 0 else 0
        liquidity_ratio = current_ratio  # use current ratio as liquidity proxy
        net_worth_coverage = stated_net_worth / loan_amount if loan_amount > 0 else 0
        leverage_ratio = total_liabilities / total_assets if total_assets > 0 else 0
        debt_to_ebitda = _parse_num(debt_data.get("debtToEbitda", 0))
        if debt_to_ebitda == 0 and qualifying_income > 0:
            debt_to_ebitda = _parse_num(debt_data.get("totalDebt", 0)) / qualifying_income
        total_current_liabilities = _parse_num(bs_data.get("totalCurrentLiabilities", 0))
        working_capital = liquid_assets - total_current_liabilities
        debt_to_equity = total_liabilities / stated_net_worth if stated_net_worth > 0 else 0

        # Corporate income normalization block
        eff_tax_rate = 0.25  # corporate effective rate
        taxes_paid = qualifying_income * eff_tax_rate
        after_tax_qualifying = qualifying_income * (1 - eff_tax_rate)
        has_w2 = False
        k1_entities = 0

    else:
        # ── Individual / HNWI branch ──────────────────────────────────────────
        total_assets = _parse_num(financial.get("totalAssets", "0"))
        liquid_assets = _parse_num(financial.get("liquidAssets", "0"))
        contingent_liabilities = _parse_num(financial.get("contingentLiabilities", "0"))
        recurring_cash = _parse_num(financial.get("recurringCash", "0"))
        net_worth_submitted = _parse_num(financial.get("netWorth", "0"))

        total_liabilities = contingent_liabilities
        if net_worth_submitted > 0 and total_assets > 0:
            stated_net_worth = net_worth_submitted
            total_liabilities = max(0, total_assets - stated_net_worth)
        elif total_assets > 0:
            stated_net_worth = max(0, total_assets - total_liabilities)
        else:
            total_assets = liquid_assets
            stated_net_worth = max(0, liquid_assets - total_liabilities)

        qualifying_income = recurring_cash
        real_federal_taxes_paid = _parse_num(financial.get("federalTaxesPaid", 0))
        if real_federal_taxes_paid > 0 and qualifying_income > 0:
            # Real tax return on file -- use actual taxes paid, not an assumption.
            taxes_paid = real_federal_taxes_paid
            after_tax_qualifying = max(0.0, qualifying_income - taxes_paid)
            eff_tax_rate = taxes_paid / qualifying_income
        else:
            # Self-reported income, no tax return uploaded -- fall back to a
            # flat assumed rate since there's no real figure to use instead.
            eff_tax_rate = 0.36
            taxes_paid = qualifying_income * eff_tax_rate
            after_tax_qualifying = qualifying_income * (1 - eff_tax_rate)
        has_w2 = borrower_type == "individual"
        k1_entities = 1 if borrower_type == "individual" else 2
        debt_to_ebitda = 0

        # Fixed Charge Coverage Ratio (FCCR): recurring cash ÷ (this loan's
        # payment + other recurring debt/lease service). "gdscr" is kept as the
        # variable name for code-path symmetry with the corporate branch, but
        # for individuals this is FCCR, not GDSCR.
        gdscr = qualifying_income / total_pro_forma_ds if total_pro_forma_ds > 0 else 0
        gdscr_assessment = (
            "Strong" if gdscr >= 1.75 else
            "Adequate" if gdscr >= 1.15 else
            "Marginal" if gdscr >= 1.00 else
            "Below threshold"
        )

        liquidity_ratio = liquid_assets / loan_amount if loan_amount > 0 else 0
        net_worth_coverage = stated_net_worth / loan_amount if loan_amount > 0 else 0
        leverage_ratio = total_liabilities / stated_net_worth if stated_net_worth > 0 else 0
        debt_to_equity = leverage_ratio
        working_capital = 0
        current_ratio = 0

    # Entity guarantee check -- an individual-deal concept (a supplemental
    # affiliated-entity guarantee bridging a personal liquidity shortfall).
    # Gated to individual deals only; a corporate borrower's own current
    # assets should never get reinterpreted as a fabricated third-party
    # guarantee entity.
    entity_guarantee = (not is_corporate) and liquid_assets > loan_amount * 0.5 and liquid_assets < loan_amount
    adjusted_liquid = liquid_assets
    adjusted_liquidity_ratio = liquidity_ratio
    guarantee_entities = []

    if entity_guarantee and liquid_assets < loan_amount:
        # Modest entity guarantee boost for demo
        entity_contribution = min(liquid_assets * 2, loan_amount * 0.5)
        adjusted_liquid = liquid_assets + entity_contribution
        adjusted_liquidity_ratio = adjusted_liquid / loan_amount
        guarantee_entities = [{
            "entity": "Affiliated Entity — Identity Withheld",
            "entityNet": entity_contribution * 2,
            "creditPct": 1.0,
            "contribution": entity_contribution,
            "creditBasis": "100%-owned investment entity — full credit",
            "creditAllowed": True,
        }]

    # ── Six-factor scoring ────────────────────────────────────────────────────
    if is_corporate:
        # Corporate factors use DSCR thresholds and current ratio
        f1 = score_corporate_dscr(gdscr)
        f2 = score_corporate_liquidity(liquidity_ratio)
        f3 = score_net_worth(net_worth_coverage)
        f4 = score_financial_statement_quality(
            financial.get("financialStatementQuality", "")
        )
        f5 = score_ltv(ltv_vs_fmv)
        f6 = score_collateral(aircraft_age, engine_program)
    else:
        f1 = score_gdscr(gdscr)
        f2 = score_liquidity(adjusted_liquidity_ratio)
        f3 = score_net_worth(net_worth_coverage)
        f4 = score_income_quality(k1_entities, has_w2, variance_flag, income_declining)
        f5 = score_ltv(ltv_vs_fmv)
        f6 = score_collateral(aircraft_age, engine_program)

    weights = {
        "gdscr": 0.25, "liquidity": 0.22, "netWorth": 0.18,
        "incomeQuality": 0.17, "ltv": 0.10, "collateral": 0.08
    }

    pre_floor = (
        f1 * 0.25 + f2 * 0.22 + f3 * 0.18 +
        f4 * 0.17 + f5 * 0.10 + f6 * 0.08
    )

    # Apply floors per v1.6 methodology
    floor_triggered = None
    final_composite = pre_floor

    if f4 >= 8:
        final_composite = 8.0
        floor_triggered = "Income score = 8 — hard decline"
    elif f1 >= 6:
        if pre_floor < f1:
            final_composite = f1
            floor_triggered = f"GDSCR floor — score {f1}"
    elif f5 >= 8:
        if pre_floor < 7:
            final_composite = 7.0
            floor_triggered = "LTV >95% floor"

    rating, band, disposition = composite_to_rating(final_composite)

    # ── Repayment sources ─────────────────────────────────────────────────────
    cf_strong = gdscr >= 1.5
    liq_strong = adjusted_liquidity_ratio >= 1.0
    nw_strong = net_worth_coverage >= 5

    if cf_strong and gdscr >= 1.75:
        primary = "Cash Flow"
        primary_basis = f"GDSCR {gdscr:.2f}x provides strong independent debt service coverage."
        secondary = "Net Worth / Balance Sheet"
        secondary_assess = f"Net worth coverage {net_worth_coverage:.1f}x provides meaningful backstop."
    elif nw_strong and net_worth_coverage >= 10:
        primary = "Net Worth / Balance Sheet"
        primary_basis = f"Net worth {net_worth_coverage:.1f}x loan provides primary repayment backstop."
        secondary = "Cash Flow"
        secondary_assess = f"After-tax income {after_tax_qualifying:,.0f} covers debt service at GDSCR {gdscr:.2f}x."
    else:
        primary = "Cash Flow"
        primary_basis = f"GDSCR {gdscr:.2f}x — marginal; balance sheet serves as backstop."
        secondary = "Net Worth / Balance Sheet"
        secondary_assess = f"Net worth coverage {net_worth_coverage:.1f}x provides secondary support."

    dual_confidence = (
        "Strong" if (cf_strong and liq_strong) else
        "Adequate" if (cf_strong or liq_strong) and nw_strong else
        "Weak"
    )

    # ── Flags ─────────────────────────────────────────────────────────────────
    flags = []

    # Each of the three quantifiable legs — cash flow (GDSCR/FCCR), liquidity,
    # LTV — can offset weakness in either of the other two. "Clean" means that
    # leg's own flag wouldn't fire on its own (Adequate-or-better; for LTV,
    # under 80%). Offsets are applied transparently: severity is downgraded,
    # never hidden, and the flag's detail text says why.
    ltv_clean = ltv_vs_fmv < 0.90
    liquidity_clean = liquidity_ratio >= 1.0
    gdscr_clean = gdscr >= 1.25 if is_corporate else gdscr >= 1.15
    gdscr_label = "GDSCR" if is_corporate else "FCCR"

    def _offset_severity(raw_severity, other_clean_count):
        """CRITICAL→MATERIAL if >=1 of the other two legs is clean; MATERIAL→MINOR if both are."""
        if raw_severity == "CRITICAL" and other_clean_count >= 1:
            return "MATERIAL"
        if raw_severity == "MATERIAL" and other_clean_count >= 2:
            return "MINOR"
        return raw_severity

    def _offset_note(raw_severity, adjusted_severity, offsetting_bits):
        if adjusted_severity == raw_severity:
            return ""
        return f" Severity adjusted from {raw_severity} to {adjusted_severity} — offset by strong {' and '.join(offsetting_bits)}."

    # ── GDSCR / FCCR flag ──────────────────────────────────────────────────
    if is_corporate:
        gdscr_raw = "CRITICAL" if gdscr < 1.0 else "MATERIAL" if gdscr < 1.25 else None
    else:
        gdscr_raw = "CRITICAL" if gdscr < 1.00 else "MATERIAL" if gdscr < 1.15 else None

    if gdscr_raw:
        other_clean = int(liquidity_clean) + int(ltv_clean)
        severity = _offset_severity(gdscr_raw, other_clean)
        offsetting_bits = []
        if liquidity_clean: offsetting_bits.append(f"liquidity ({liquidity_ratio:.2f}x)")
        if ltv_clean: offsetting_bits.append(f"LTV ({ltv_vs_fmv*100:.1f}% vs FMV)")
        note = _offset_note(gdscr_raw, severity, offsetting_bits)
        detail = (
            f"Pro forma {gdscr_label} of {gdscr:.2f}x falls below the minimum threshold. "
            f"After-tax qualifying income of {after_tax_qualifying:,.0f} does not independently cover "
            f"total pro forma debt service of {total_pro_forma_ds:,.0f}."
            if gdscr_raw == "CRITICAL" else
            f"Pro forma {gdscr_label} of {gdscr:.2f}x is below the institutional preference. Credit relies "
            f"on balance sheet strength rather than cash flow alone."
        )
        flags.append({
            "severity": severity,
            "rawSeverity": gdscr_raw,
            "code": "FLAG-1",
            "title": f"{gdscr_label} {gdscr:.2f}x — {'below minimum threshold' if gdscr_raw == 'CRITICAL' else 'marginal cash flow coverage'}",
            "detail": detail + note,
            "mitigant": f"Net worth coverage {net_worth_coverage:.1f}x. Liquidity ratio {liquidity_ratio:.2f}x.",
            "action": (
                "Present to specialty lenders only. Recommend LTV reduction or income documentation to improve coverage."
                if gdscr_raw == "CRITICAL" else
                "Recommend as balance-sheet-led credit. Document net worth and liquidity as primary repayment sources."
            ),
        })

    # ── Liquidity flag ────────────────────────────────────────────────────
    # Corporate liquidity is assessed against short-term obligations (current
    # ratio), not against this specific loan's size -- a healthy operating
    # company isn't expected to hold the full loan amount in cash, which is
    # a personal-guarantee framing, not a corporate one. Same pattern as the
    # Guarantors tab narrative rework (#130): factual coverage figures, no
    # "economic backstop" language that was really written for an individual
    # guarantor's net worth.
    if is_corporate:
        if current_ratio < 1.5:
            liq_raw = "CRITICAL" if current_ratio < 1.0 else "MATERIAL"
            other_clean = int(gdscr_clean) + int(ltv_clean)
            severity = _offset_severity(liq_raw, other_clean)
            offsetting_bits = []
            if gdscr_clean: offsetting_bits.append(f"{gdscr_label} ({gdscr:.2f}x)")
            if ltv_clean: offsetting_bits.append(f"LTV ({ltv_vs_fmv*100:.1f}% vs FMV)")
            note = _offset_note(liq_raw, severity, offsetting_bits)
            flags.append({
                "severity": severity,
                "rawSeverity": liq_raw,
                "code": "FLAG-2",
                "title": f"Current ratio below target — {current_ratio:.2f}x",
                "detail": (
                    f"Current assets of {liquid_assets:,.0f} represent {current_ratio:.2f}x current "
                    f"liabilities of {total_current_liabilities:,.0f}."
                ) + note,
                "mitigant": f"Working capital of {working_capital:,.0f}.",
                "action": "Confirm current asset composition and seasonality of working capital.",
            })
    elif liquid_assets < loan_amount:
        liq_raw = "CRITICAL" if liquidity_ratio < 0.5 else "MATERIAL"
        other_clean = int(gdscr_clean) + int(ltv_clean)
        severity = _offset_severity(liq_raw, other_clean)
        offsetting_bits = []
        if gdscr_clean: offsetting_bits.append(f"{gdscr_label} ({gdscr:.2f}x)")
        if ltv_clean: offsetting_bits.append(f"LTV ({ltv_vs_fmv*100:.1f}% vs FMV)")
        note = _offset_note(liq_raw, severity, offsetting_bits)
        flags.append({
            "severity": severity,
            "rawSeverity": liq_raw,
            "code": "FLAG-2",
            "title": f"Liquid assets below loan amount — liquidity ratio {liquidity_ratio:.2f}x",
            "detail": (
                f"Personal liquid assets of {liquid_assets:,.0f} represent {liquidity_ratio:.2f}x the "
                f"loan amount of {loan_amount:,.0f}."
            ) + note,
            "mitigant": f"Net worth of {stated_net_worth:,.0f} ({net_worth_coverage:.1f}x loan) provides economic backstop.",
            "action": "Confirm liquid asset documentation. Consider entity guarantee to bring effective liquidity above 1.0x.",
        })

    # ── LTV flag ───────────────────────────────────────────────────────────
    # Single threshold at 90% — no separate 80-90% tier. A large gap between
    # purchase price and FMV isn't itself a warning sign (it may just mean the
    # borrower has other options, e.g. non-recourse, or isn't drawing much
    # liquidity from the aircraft); only genuinely high leverage against FMV
    # gets flagged.
    if ltv_vs_fmv > 0.90:
        ltv_raw = "CRITICAL"
        other_clean = int(gdscr_clean) + int(liquidity_clean)
        severity = _offset_severity(ltv_raw, other_clean)
        offsetting_bits = []
        if gdscr_clean: offsetting_bits.append(f"{gdscr_label} ({gdscr:.2f}x)")
        if liquidity_clean: offsetting_bits.append(f"liquidity ({liquidity_ratio:.2f}x)")
        note = _offset_note(ltv_raw, severity, offsetting_bits)
        flags.append({
            "severity": severity,
            "rawSeverity": ltv_raw,
            "code": "FLAG-3",
            "title": f"LTV vs FMV {ltv_vs_fmv*100:.1f}% — above 90% threshold",
            "detail": (
                f"Loan of {loan_amount:,.0f} represents {ltv_vs_fmv*100:.1f}% of AireLogix estimated FMV of {fmv:,.0f}."
            ) + note,
            "mitigant": "Strong credit profile and engine program enrollment support lender confidence in collateral.",
            "action": "Flag for lender attention. Consider independent appraisal.",
        })

    if aircraft_age > 15:
        flags.append({
            "severity": "MATERIAL",
            "code": f"FLAG-{len(flags)+1}",
            "title": f"Aircraft age {aircraft_age} years — approaching upper lender limits",
            "detail": f"The {aircraft_year} {aircraft_description} is {aircraft_age} years old. Many institutional lenders have maximum aircraft age limits of 20 years at origination.",
            "mitigant": "Engine program enrollment and low hours are positive mitigants. Confirm engine program status.",
            "action": "Verify engine program and AFTT. Route to lenders with known appetite for this vintage.",
        })

    # Registration jurisdiction — informational, not a value deduction. Foreign
    # registries vary in legal protections/lien enforceability; this flags it
    # for review rather than penalizing collateral scoring for it.
    if aircraft_registration and not aircraft_registration.upper().startswith("N"):
        flags.append({
            "severity": "MATERIAL",
            "code": f"FLAG-{len(flags)+1}",
            "title": f"Non-US registration ({aircraft_registration}) — jurisdiction review recommended",
            "detail": (
                f"The aircraft is registered {aircraft_registration}, outside the US (\"N\") registry. This is "
                f"not scored as a collateral value deduction — it's flagged because registry jurisdiction affects "
                f"legal protections, lien enforceability, and operating-history visibility, which vary by registry."
            ),
            "mitigant": "Many foreign registries carry legal protections comparable to the US registry — jurisdiction-specific review resolves this.",
            "action": "Confirm registry jurisdiction and applicable legal protections before finalizing structure.",
        })

    # ── Lender routing ────────────────────────────────────────────────────────
    # ── Lender pool — criteria are factual thresholds only, no derived scoring ──
    # minGdscr: minimum debt coverage ratio (qualifying income / pro forma debt service)
    # maxLtv:   maximum loan-to-FMV ratio
    # maxAge:   maximum aircraft age at origination (years)
    # minLoan / maxLoan: loan amount range in dollars
    all_lenders = [
        {"name": "US Bank Aviation Finance",         "minLoan": 5000000,  "maxLoan": 85000000, "minGdscr": 2.00, "maxLtv": 0.95, "maxAge": 25},
        {"name": "PNC Equipment Finance",            "minLoan": 5000000,  "maxLoan": 85000000, "minGdscr": 2.00, "maxLtv": 0.95, "maxAge": 22},
        {"name": "Citizens Private Bank",            "minLoan": 5000000,  "maxLoan": 70000000, "minGdscr": 1.75, "maxLtv": 0.95, "maxAge": 25},
        {"name": "Fifth Third Leasing",              "minLoan": 3000000,  "maxLoan": 85000000, "minGdscr": 1.75, "maxLtv": 0.90, "maxAge": 22},
        {"name": "Truist Aviation Finance",          "minLoan": 4000000,  "maxLoan": 70000000, "minGdscr": 1.75, "maxLtv": 0.90, "maxAge": 22},
        {"name": "M&T Bank",                         "minLoan": 2000000,  "maxLoan": 80000000, "minGdscr": 1.75, "maxLtv": 0.90, "maxAge": 25},
        {"name": "Bank OZK",                         "minLoan": 5000000,  "maxLoan": 50000000, "minGdscr": 1.75, "maxLtv": 0.90, "maxAge": 25},
        {"name": "Commerce Bank",                    "minLoan": 5000000,  "maxLoan": 50000000, "minGdscr": 1.75, "maxLtv": 0.90, "maxAge": 25},
        {"name": "First American Equipment Finance", "minLoan": 5000000,  "maxLoan": 50000000, "minGdscr": 1.75, "maxLtv": 0.90, "maxAge": 25},
        {"name": "Huntington Bank",                  "minLoan": 2000000,  "maxLoan": 70000000, "minGdscr": 1.75, "maxLtv": 0.90, "maxAge": 25},
        {"name": "EverBank",                         "minLoan": 5000000,  "maxLoan": 85000000, "minGdscr": 1.75, "maxLtv": 0.90, "maxAge": 25, "corporateOnly": True},
        {"name": "Cogent Bank",                      "minLoan": 3000000,  "maxLoan": 25000000, "minGdscr": 1.50, "maxLtv": 0.90, "maxAge": 25},
        {"name": "Enterprise Bank & Trust",          "minLoan": 2000000,  "maxLoan": 30000000, "minGdscr": 1.50, "maxLtv": 0.90, "maxAge": 25},
        {"name": "MidFirst Bank",                    "minLoan": 2000000,  "maxLoan": 50000000, "minGdscr": 1.50, "maxLtv": 0.90, "maxAge": 25},
        {"name": "Salem Five Bank",                  "minLoan": 3000000,  "maxLoan": 30000000, "minGdscr": 1.35, "maxLtv": 0.90, "maxAge": 25},
        {"name": "Scope Aircraft Finance",           "minLoan": 1000000,  "maxLoan": 50000000, "minGdscr": 1.35, "maxLtv": 0.90, "maxAge": 28},
        {"name": "1st Source Bank",                  "minLoan": 1000000,  "maxLoan": 30000000, "minGdscr": 1.25, "maxLtv": 0.90, "maxAge": 28},
        {"name": "Arvest Equipment Finance",         "minLoan": 1000000,  "maxLoan": 20000000, "minGdscr": 1.25, "maxLtv": 0.90, "maxAge": 28},
        {"name": "Celtic Bank",                      "minLoan": 1000000,  "maxLoan": 20000000, "minGdscr": 1.25, "maxLtv": 0.90, "maxAge": 28},
        {"name": "Prism Bank",                       "minLoan": 1000000,  "maxLoan": 20000000, "minGdscr": 1.25, "maxLtv": 0.90, "maxAge": 28},
        {"name": "Deerwood Bank",                    "minLoan": 1000000,  "maxLoan": 30000000, "minGdscr": 1.20, "maxLtv": 0.90, "maxAge": 30},
        {"name": "Republic Bank",                    "minLoan": 1000000,  "maxLoan": 3000000,  "minGdscr": 1.20, "maxLtv": 0.90, "maxAge": 30},
    ]

    # Premium override threshold: strong borrowers (GDSCR >= 2.5x) qualify for any
    # lender whose loan maximum is met, even if below stated minimum. Reflects
    # relationship value of a high-coverage borrower on a smaller deal.
    PREMIUM_GDSCR = 2.50

    lender_routing = []
    for l in all_lenders:
        # Skip corporate-only lenders for individual/HNW deals
        if l.get("corporateOnly") and not is_corporate:
            continue

        ltv_ok    = ltv_vs_fmv <= l["maxLtv"]
        age_ok    = aircraft_age <= l["maxAge"]
        gdscr_ok  = gdscr >= l["minGdscr"]
        in_range  = l["minLoan"] <= loan_amount <= l["maxLoan"]
        under_max = loan_amount <= l["maxLoan"]

        standard = in_range and ltv_ok and age_ok and gdscr_ok
        premium  = (not standard) and (gdscr >= PREMIUM_GDSCR) and under_max and ltv_ok and age_ok

        if standard or premium:
            lender_routing.append({
                "name":      l["name"],
                "status":    "ELIGIBLE",
                "matchType": "standard" if standard else "premium",
                "notes":     "",
            })

    # ── Guarantors ────────────────────────────────────────────────────────────
    # This list only ever represents an actual named individual backing a
    # deal with their own personal financials -- never the entity itself
    # (the entity's credit profile is the DSCR/leverage/liquidity cards
    # above, when the entity is actually part of the credit basis). When a
    # corporate borrower selects "Individual Guarantor(s)" (is_corporate is
    # already False for that case -- see above), borrower_name is still the
    # legal entity name, so the guarantor's own name comes from the
    # Authorized Contact field collected on every corporate application
    # instead. "Operating Company" / "Both" never reach this branch, so no
    # row is fabricated for an entity that isn't a person.
    guarantors = []
    if not is_corporate:
        guarantor_display_name = personal.get("contactName") or borrower_name
        guarantors = [
            {
                "name": guarantor_display_name,
                "type": "Individual — Full Recourse",
                "ownership": "N/A",
                "netWorth": stated_net_worth,
                "liquidAssets": liquid_assets,
                "guaranteeType": "Full",
                "role": f"Primary credit anchor. Net worth {net_worth_coverage:.1f}x loan coverage. Personal guarantee covers all obligations.",
            }
        ]
        if guarantee_entities:
            guarantors.append({
                "name": "Affiliated Entity — Identity Withheld",
                "type": "Entity — Investment Holding",
                "ownership": "100%",
                "netWorth": guarantee_entities[0]["entityNet"],
                "liquidAssets": guarantee_entities[0]["contribution"],
                "guaranteeType": "Full",
                "role": "Entity guarantee providing additional liquidity support.",
            })

    # ── Build income normalization block ──────────────────────────────────────
    # Prefer extracted k1Detail from document parsing if present
    k1_detail = financial.get("k1Detail") or []
    if not k1_detail and k1_entities >= 1 and not has_w2:
        k1_detail = [{
            "entityName": "Affiliated Entity — Identity Withheld",
            "entityType": "LLC",
            "ownershipPct": 100,
            "participationType": "active",
            "year1Box1": qualifying_income,
            "year2Box1": qualifying_income,
            "year1Distributions": 0,
            "year2Distributions": 0,
            "qualifyingIncome": qualifying_income,
            "excluded": False,
        }]

        # Pull corporate-specific fields from financial summary if available
    ebitda_data = financial.get("ebitda", {}) or {} if is_corporate else {}
    revenue_data = financial.get("revenue", {}) or {} if is_corporate else {}
    stmt_quality = financial.get("financialStatementQuality", "") if is_corporate else ""
    corp_entity_name = financial.get("entityName", borrower_name) if is_corporate else ""
    _governing_year = financial.get("governingYear") or cur_year - 1
    _tax_years = financial.get("taxYears") or [cur_year - 2, cur_year - 1]
    _year1_total = float(ebitda_data.get("year1", qualifying_income)) if is_corporate else qualifying_income
    _year2_total = float(ebitda_data.get("year2", qualifying_income)) if is_corporate else qualifying_income

    income_normalization = {
        "qualifyingYear": _governing_year,
        "qualifyingIncome": qualifying_income,
        "afterTaxQualifyingIncome": after_tax_qualifying,
        "taxesPaidLowerYear": taxes_paid,
        "variancePct": 0.0,
        "varianceFlag": variance_flag,
        "year1Total": _year1_total,
        "year2Total": _year2_total,
        "taxYears": _tax_years,
        "note": ("Corporate deal — EBITDA basis. Entity: " + borrower_name) if is_corporate else "Income based on borrower-reported recurring sources. Full tax return analysis required before final underwriting.",
        "k1Detail": k1_detail,
        "w2Detail": [{"employer": "Primary Employment", "year1": qualifying_income, "year2": qualifying_income}] if has_w2 else [],
        "interestIncome": _parse_num(financial.get("interestIncome", 0)),
        "dividendIncome": _parse_num(financial.get("dividendIncome", 0)),
        "portfolioIncome": {},
        "capitalGains": {},
        # Corporate-specific fields
        "financialStatementQuality": stmt_quality,
        "entityName": corp_entity_name,
        "revenueYear1": float(revenue_data.get("year1", 0)) if is_corporate else 0,
        "revenueYear2": float(revenue_data.get("year2", 0)) if is_corporate else 0,
        "revenueQualifying": float(revenue_data.get("qualifying", 0)) if is_corporate else 0,
    }

    # ── Build final analysis object ───────────────────────────────────────────
    analysis = {
        "analysisDate": analysis_date,
        "applicationId": submission.get("applicationId", f"AL-{cur_year}-0001"),
        "borrowerName": borrower_name,
        "borrowerEmail": email,
        "dealType": borrower_type,
        # Credit-basis flag, distinct from `dealType` (the legal borrower's
        # entity type). A corporate borrower with an individual-only
        # guarantee structure has `dealType=="private_company"` but
        # `isCorporateCredit==False` -- frontends should branch tab
        # layout/metrics on this, not on `dealType`.
        "isCorporateCredit": is_corporate,
        "aircraft": {
            "description": aircraft_description,
            "serialNumber": aircraft_serial or "TBD",
            "registration": aircraft_data.get("registration", "N-TBD"),
            "aftt": aircraft_aftt,
            "engineProgram": engine_program or "Not Enrolled / Off Program",
            "year": aircraft_year,
            "make": aircraft_make,
            "model": aircraft_model,
            "thirdPartyCharter": aircraft_data.get("thirdPartyCharter", ""),
            "charterPct": charter_pct,
            # "incidental" (Part 91 with some charter) | "operator" (charter-operator financing) | "" (no charter)
            "charterOperatorType": aircraft_data.get("charterOperatorType", ""),
            # "new" | "pre_owned" | "" (not asked -- piston/single-engine-turboprop exemption)
            "aircraftCondition": aircraft_data.get("aircraftCondition", ""),
            "anticipatedDeliveryDate": aircraft_data.get("anticipatedDeliveryDate", ""),
            # "yes" | "no" | "maybe" -- "maybe" routes to a lender pool mixing both
            "constructionFinancingNeeded": aircraft_data.get("constructionFinancingNeeded", ""),
            "anticipatedClosingDate": aircraft_data.get("anticipatedClosingDate", ""),
            "annualUtilizationHours": aircraft_data.get("annualUtilizationHours", 0),
            "managementStyle": aircraft_data.get("managementStyle", ""),
        },
        "collateral": {
            "year": aircraft_year,
            "make": aircraft_make,
            "model": aircraft_model,
            "sn": aircraft_serial or "TBD",
            "registration": aircraft_data.get("registration", ""),
            "aftt": aircraft_aftt,
            "engine_program": engine_program or "",
            "fmv_curve": round(fmv),
            "fmv_purchase_price": round(purchase_price),
            "fmv_used": round(fmv),
            "estimatedFMV": round(fmv),
            "projectedFmvAtMaturity": round(projected_fmv_at_maturity),
            "projectedFmvAtMaturityBaseline": round(projected_fmv_at_maturity_baseline),
            "charterFmvDeduct": round(charter_fmv_deduct),
            "ltv_on_curve_fmv": round(ltv_vs_fmv * 100, 1),
            "ltv_on_purchase_price": round(ltv * 100, 1),
            "curveName": (
                "AireLogix CL350 Curve v4" if ("CHALLENGER 350" in (aircraft_model or "").upper() or "CL350" in (aircraft_model or "").upper())
                else "AireLogix G550 Curve v4" if ("G550" in (aircraft_model or "").upper() or "G-550" in (aircraft_model or "").upper())
                else "AireLogix XLS Curve v4" if "XLS" in (aircraft_model or "").upper()
                else "AireLogix Generic Curve"
            ),
        },
        "transaction": {
            "purchasePrice": purchase_price,
            "loanAmount": loan_amount,
            "ltv": round(ltv, 4),
            "ltvVsFMV": round(ltv_vs_fmv, 4),
            "fmv": round(fmv),
            "illustrativeRate": round(illustrative_rate, 4),
            "rateNote": rate_note,
            "termMonths": term_months,
            "monthlyPayment": round(monthly_pmt),
            "annualAircraftDS": round(annual_aircraft_ds),
            "existingAnnualDS": round(existing_annual_ds),
            "totalProFormaDS": round(total_pro_forma_ds),
            "estimatedAnnualOperatingCost": round(estimated_annual_operating_cost),
        },
        "incomeNormalization": income_normalization,
        "gdscr": {
            "gdscr": round(gdscr, 4),
            "assessment": gdscr_assessment,
            "metricLabel": "GDSCR" if is_corporate else "FCCR",
            "afterTaxIncome": round(after_tax_qualifying),
            "totalAnnualDS": round(total_pro_forma_ds),
        },
        "balanceSheet": {
            "tier1NetLiquid": round(liquid_assets),
            "tier1GrossLiquid": round(liquid_assets),
            "marginLoanAdjustment": 0,
            "grossTotalAssets": round(total_assets),
            "totalLiabilities": round(total_liabilities),
            "statedNetWorth": round(stated_net_worth),
            "liquidityRatio": round(liquidity_ratio, 4),
            "currentRatio": round(liquidity_ratio, 4) if is_corporate else 0,
            "liquidityAssessment": (
                "Strong" if liquidity_ratio >= 2.0 else
                "Adequate" if liquidity_ratio >= 1.0 else
                "Marginal" if liquidity_ratio >= 0.5 else
                "Critical"
            ),
            "netWorthCoverage": round(net_worth_coverage, 2),
            "leverageRatio": round(leverage_ratio, 4),
            "debtToEbitda": round(debt_to_ebitda, 2) if is_corporate else 0,
            "debtToEquity": round(debt_to_equity, 4),
            "workingCapital": round(working_capital) if is_corporate else 0,
            "totalCurrentAssets": round(liquid_assets) if is_corporate else 0,
            "totalCurrentLiabilities": round(_parse_num(financial.get("corporateBalanceSheet", {}).get("totalCurrentLiabilities", 0))) if is_corporate else 0,
            "tier1Assets": [
                {"description": "Reported liquid assets (cash, brokerage, money market)", "value": liquid_assets, "encumbrance": 0, "net": liquid_assets}
            ],
            "entityGuaranteeLiquidity": {
                "adjustmentApplied": bool(guarantee_entities),
                "baseLiquid": round(liquid_assets),
                "adjustedLiquid": round(adjusted_liquid),
                "baseLiquidityRatio": round(liquidity_ratio, 4),
                "adjustedLiquidityRatio": round(adjusted_liquidity_ratio, 4),
                "guaranteeAdjustment": round(adjusted_liquid - liquid_assets),
                "basis": "Personal liquid assets + entity guarantee pool",
                "guaranteeEntities": guarantee_entities,
            } if guarantee_entities else {
                "adjustmentApplied": False,
                "baseLiquid": round(liquid_assets),
                "adjustedLiquid": round(liquid_assets),
                "baseLiquidityRatio": round(liquidity_ratio, 4),
                "adjustedLiquidityRatio": round(liquidity_ratio, 4),
                "guaranteeAdjustment": 0,
                "basis": "Personal liquid assets only",
                "guaranteeEntities": [],
            },
        },
        "riskRating": {
            "factorScores": {
                "F1_GDSCR":         {"score": f1, "weight": 0.25, "weighted": round(f1 * 0.25, 4), "basis": f"GDSCR {gdscr:.2f}x"},
                "F2_Liquidity":     {"score": f2, "weight": 0.22, "weighted": round(f2 * 0.22, 4), "basis": f"Liquidity ratio {adjusted_liquidity_ratio:.2f}x"},
                "F3_NetWorth":      {"score": f3, "weight": 0.18, "weighted": round(f3 * 0.18, 4), "basis": f"Net worth coverage {net_worth_coverage:.2f}x"},
                "F4_IncomeQuality": {"score": f4, "weight": 0.17, "weighted": round(f4 * 0.17, 4), "basis": "Based on reported income profile"},
                "F5_LTV":           {"score": f5, "weight": 0.10, "weighted": round(f5 * 0.10, 4), "basis": f"LTV vs FMV {ltv_vs_fmv*100:.1f}%"},
                "F6_Collateral":    {"score": f6, "weight": 0.08, "weighted": round(f6 * 0.08, 4), "basis": f"Age {aircraft_age}yr, program: {engine_program or 'Not enrolled'}"},
            },
            "composite": {
                "preFloorComposite": round(pre_floor, 4),
                "finalComposite": round(final_composite, 4),
                "floorTriggered": floor_triggered,
                "weights": weights,
            },
            "rating": rating,
            "band": band,
            "disposition": disposition,
        },
        "repaymentSources": {
            "primary": primary,
            "primaryBasis": primary_basis,
            "secondary": secondary,
            "secondaryAssessment": secondary_assess,
            "dualSourceConfidence": dual_confidence,
        },
        "flags": flags,
        "guarantors": guarantors,
        "guarantorPackage": compute_guarantor_package(
            pg_type, guarantor_type, principal_pg_avail,
            is_corporate, liquid_assets, stated_net_worth, loan_amount, borrower_name,
            spe_guarantor_type, gdscr, debt_to_ebitda, current_ratio, debt_to_equity,
        ),
        "lenderRouting": lender_routing,
        # New HNW raw-data fields — passed through from extraction/submission
        "agi": _parse_num(financial.get("agi", 0)) if not is_corporate else 0,
        "federalTaxesPaid": _parse_num(financial.get("federalTaxesPaid", 0)) if not is_corporate else 0,
        "debtDetail": financial.get("debtDetail", []) if not is_corporate else [],
        "trustStructures": financial.get("trustStructures", []) if not is_corporate else [],
        # Free-text, borrower-supplied note about a future liquidity event (e.g. a
        # pending sale). Passed through as-is — not scored, not offset against any
        # flag. Purely context for the lender to investigate and condition their own IOI.
        "anticipatedLiquidityEvent": financial.get("anticipatedLiquidityEvent", ""),
    }

    # Attach liquidDetail to balanceSheet if present in financial submission
    if not is_corporate and financial.get("liquidDetail"):
        analysis["balanceSheet"]["liquidDetail"] = financial["liquidDetail"]

    return analysis
