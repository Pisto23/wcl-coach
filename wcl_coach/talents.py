"""Talent builds: names from Raidbots' talent trees, Blizzard import strings for the game and Wowhead.

WCL's combatantinfo only has talent entry and node IDs. Raidbots publishes the trees of every
spec – names, spell IDs and the node order the in-game export uses – and imports game strings
with that same data, so the strings built here match what the game exports.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Callable

import requests

from . import __version__
from .api import CACHE_DIR

TALENTS_URL = "https://www.raidbots.com/static/data/live/talents.json"
CACHE_FILE = CACHE_DIR / "talents-live.json"
MAX_AGE_S = 24 * 3600  # trees change with patches – once a day is plenty
EXPORT_VERSION = 2  # loadout serialization version since The War Within
B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
TREES = {"classNodes": "class", "specNodes": "spec", "heroNodes": "hero", "subTreeNodes": "subtree"}
CHOICE_TYPES = {"choice", "subtree"}  # the export stores which entry was picked


@dataclass(frozen=True)
class Talent:
    key: tuple[int, int]  # (node ID, picked entry ID on choice nodes, else 0) – the same for every player
    name: str
    spell_id: int | None
    rank: int
    max_rank: int
    tree: str  # "class" | "spec" | "hero"


@dataclass
class Build:
    hero: str | None  # hero talent tree, e.g. "Diabolist"
    talents: list[Talent]  # without free nodes, which everyone has
    export: str | None  # in-game import string; None if the log has talents the data doesn't know

    def calc_url(self, base: str = "https://www.wowhead.com") -> str | None:
        """Wowhead's talent calculator with this build – the part after /blizzard/ is the import string."""
        return f"{base}/talent-calc/blizzard/{self.export}" if self.export else None


class TalentData:
    def __init__(self, specs: list[dict]):
        self.specs = {s["specId"]: s for s in specs if s.get("specId") and s.get("fullNodeOrder")}

    def build(self, ci: dict | None) -> Build | None:
        """The build of a combatantinfo event, or None without a talent tree (Classic, unknown spec)."""
        ci = ci or {}
        spec = self.specs.get(ci.get("specID"))
        if not spec or not ci.get("talentTree"):
            return None
        nodes = {n["id"]: (tree, n) for key, tree in TREES.items() for n in spec.get(key) or []}
        picked: dict[int, list[dict]] = {}
        known = True
        for t in ci["talentTree"]:
            if t.get("nodeID") in nodes:
                picked.setdefault(t["nodeID"], []).append(t)
            else:
                known = False

        hero, talents = None, []
        states: dict[int, tuple[int, int, int | None, bool]] = {}  # node -> rank, max rank, choice, free
        for nid, ts in picked.items():
            tree, node = nodes[nid]
            index = {e.get("id"): i for i, e in enumerate(node["entries"]) if e.get("id")}  # some are empty
            if any(t.get("id") not in index for t in ts):
                known = False
                continue
            i = index[ts[0]["id"]]
            entry = node["entries"][i]
            rank = sum(t.get("rank", 1) for t in ts)  # tiered nodes list every tier with its own rank
            max_rank = node.get("maxRanks") or max(e.get("maxRanks") or 1 for e in node["entries"])
            choice = node["type"] in CHOICE_TYPES
            states[nid] = (rank, max_rank, i if choice else None, bool(node.get("freeNode")))
            if tree == "subtree":
                hero = entry.get("name")
            elif not node.get("freeNode"):
                talents.append(Talent((nid, entry["id"] if choice else 0), entry.get("name") or node.get("name", "?"),
                                      entry.get("spellId"), rank, max_rank, tree))
        return Build(hero, talents, export_string(spec, states) if known else None)


def export_string(spec: dict, states: dict[int, tuple[int, int, int | None, bool]]) -> str:
    """The game's loadout string: a header, then for every node of the class tree in the game's
    order whether it's picked, with how many ranks and which entry. Bits go in lowest first."""
    bits: list[int] = []

    def add(width: int, value: int) -> None:
        bits.extend((value >> i) & 1 for i in range(width))

    add(8, EXPORT_VERSION)
    add(16, spec["specId"])
    add(128, 0)  # tree hash – all zero like SimC's strings, the game only checks a non-empty one
    for nid in spec["fullNodeOrder"]:
        state = states.get(nid)
        add(1, state is not None)
        if state is None:
            continue
        rank, max_rank, choice, free = state
        add(1, not free)  # purchased – free nodes are granted
        if free:
            continue
        add(1, rank < max_rank)
        if rank < max_rank:
            add(6, rank)
        add(1, choice is not None)
        if choice is not None:
            add(2, choice)
    bits += [0] * (-len(bits) % 6)
    return "".join(B64[sum(b << i for i, b in enumerate(bits[j:j + 6]))] for j in range(0, len(bits), 6))


_loaded: TalentData | None = None


def load(log: Callable[[str], None] = lambda _m: None) -> TalentData | None:
    """Raidbots' talent trees, cached on disk for a day. None if neither download nor cache works."""
    global _loaded
    if _loaded is None:
        specs = _read(log)
        _loaded = TalentData(specs) if specs else None
    return _loaded


def _read(log: Callable[[str], None]) -> list[dict] | None:
    if not CACHE_FILE.exists() or time.time() - CACHE_FILE.stat().st_mtime > MAX_AGE_S:
        log("Lade Talentbäume von Raidbots …")
        try:
            r = requests.get(TALENTS_URL, timeout=60, headers={"User-Agent": f"wcl-coach/{__version__}"})
            r.raise_for_status()
            specs = r.json()
            if not isinstance(specs, list):
                raise ValueError("unexpected format")
            CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            CACHE_FILE.write_bytes(r.content)
            return specs
        except (requests.RequestException, ValueError) as e:
            log(f"  Talentbäume nicht geladen ({e})"
                + (" – nehme die gespeicherten" if CACHE_FILE.exists() else " – ohne Builds weiter"))
    if not CACHE_FILE.exists():
        return None
    try:
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except ValueError:
        return None
