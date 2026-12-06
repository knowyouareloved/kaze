"""Day 01: the peer universe is well-formed and every entry is sourced."""
import re

from kaze import load_universe


def test_universe_shape():
    u = load_universe()
    segments = set(u["segments"])
    ents = u["entities"]
    assert 15 <= len(ents) <= 25
    for e in ents:
        assert e["segment"] in segments
        for k in ("code", "name_en", "name_ja", "why", "source"):
            assert e[k], (e.get("code"), k)
        # TSE codes: 4 characters, digits or the new alphanumeric format (e.g. 509A)
        assert re.fullmatch(r"[0-9]{3}[0-9A-Z]", e["code"]), e["code"]
        assert e["source"].startswith("https://")


def test_codes_unique_and_excluded_not_included():
    u = load_universe()
    codes = [e["code"] for e in u["entities"]]
    assert len(codes) == len(set(codes))
    assert not {x["code"] for x in u["excluded"]} & set(codes)


def test_every_segment_used():
    u = load_universe()
    used = {e["segment"] for e in u["entities"]}
    assert used == set(u["segments"])
