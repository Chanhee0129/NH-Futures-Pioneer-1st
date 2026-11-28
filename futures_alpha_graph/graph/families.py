"""SAME_UNDERLYING families. Micro / mini / nano versions of one underlying share prices, so research and relation
search use one representative per family (otherwise statistical search trivially "discovers" ES~MES)."""
FAMILIES = {
    "SP500": ["MES", "ES", "NES"], "NASDAQ100": ["MNQ", "NQ", "NNQ"], "RUSSELL2000": ["M2K", "RTY", "N2K"],
    "DOW": ["MYM", "YM", "NDOW"], "NIKKEI": ["NKD", "NIY", "SNK"], "WTI": ["MCL", "CL", "QM"],
    "NATGAS": ["NG", "QG"], "GOLD": ["MGC", "GC"], "SILVER": ["SI", "MSI"], "COPPER": ["MHG", "HG"],
    "EUR": ["6E", "M6E", "E7"], "JPY": ["6J", "J7"], "GBP": ["6B", "M6B"], "AUD": ["6A", "M6A"],
    "CAD": ["6C", "MCD"], "CHF": ["6S", "MSF"], "DAX": ["FDXM", "FDX", "FDXS"], "ESTOXX50": ["FESX", "FSXE"],
    "HSI": ["HSI", "MHI"], "HSCEI": ["HCEI", "MCH"], "VIX": ["VX", "VXM"], "USDCNH": ["HCUS", "SUC", "MSUC"],
    "KRWUSD": ["KU", "MKU"],
}
CODE_TO_FAMILY = {c: f for f, cs in FAMILIES.items() for c in cs}


def family(code: str) -> str:
    return CODE_TO_FAMILY.get(code, code)


def representatives(research_codes: list[str], liquidity: dict[str, float], margin: dict[str, float | None],
                    max_margin: float = 10000) -> dict[str, str]:
    """Pick one code per family: prefer affordable margin, then higher window liquidity."""
    by_fam: dict[str, list[str]] = {}
    for c in research_codes:
        by_fam.setdefault(family(c), []).append(c)
    reps = {}
    for fam, codes in by_fam.items():
        def key(c):
            m = margin.get(c)
            affordable = m is not None and m <= max_margin
            return (affordable, liquidity.get(c, 0.0))
        reps[fam] = max(codes, key=key)
    return reps
