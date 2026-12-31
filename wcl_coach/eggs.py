"""Ula'tek (The Venomous Abyss): egg carriers who lose their egg too early.

Picking up an egg puts Noxious Shell on the player; the shells are meant to break together
(Rancid Yolk follows). An egg hatches early – a Blightscale Viper – when two carriers come too
close or a Caustic Wave hits a carrier. The log shows both in the moment the shell drops:

- collision: Noxious Splash lands on the carrier at the same time
- wave: Caustic Waves lands on the carrier at the same time

Who walked into whom comes from the positions WCL keeps with most events (includeResources):
whoever closed the distance while both carried an egg. Pure functions – the fetching is in
pipeline.egg_fights, so everything here works on plain event dicts.
"""
from __future__ import annotations

import bisect
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Callable

from .fetch import Fight

BOSS = "ula'tek"  # default fight selection of the eggs command

SHELL = 1307612  # Noxious Shell: carrying an egg
SPLASH = 1307635  # Noxious Splash: two eggs touched
WAVES = 1292403  # Caustic Waves
AURAS = (SHELL, SPLASH, WAVES)

# An early hatch and its cause are logged within a few ms of each other (max. 35 ms seen).
# A wave that hits 0.4 s after a shell broke normally is no fail.
SAME_MOMENT_MS = 100
COLLISION_MS = 1000  # both eggs of one collision drop within this
APPROACH_MS = 3000  # who closed the distance in this time before the collision
FRESH_MS = 2500  # an egg picked up this shortly before was picked up next to the other carrier
PARTNER_MS = 1000  # only one egg popped: the other carrier is the one closest in this time
WINDOW_BEFORE_MS = 4000  # events fetched around a collision, for positions and movement abilities
WINDOW_AFTER_MS = 500

# Abilities that cover distance fast – the usual way into another carrier. Names, not IDs: they
# survive patches, and WCL reports them in English.
MOBILITY = frozenset({
    "Demonic Circle: Teleport", "Demonic Gateway", "Burning Rush",  # warlock
    "Divine Steed",  # paladin
    "Blink", "Shimmer", "Alter Time",  # mage
    "Sprint", "Shadowstep", "Grappling Hook",  # rogue
    "Heroic Leap", "Charge", "Intervene",  # warrior
    "Disengage", "Aspect of the Cheetah",  # hunter
    "Dash", "Tiger Dash", "Wild Charge", "Stampeding Roar",  # druid
    "Roll", "Chi Torpedo", "Transcendence: Transfer", "Flying Serpent Kick",  # monk
    "Fel Rush", "Vengeful Retreat", "Infernal Strike",  # demon hunter
    "Death's Advance", "Wraith Walk",  # death knight
    "Hover",  # evoker
    "Angelic Feather",  # priest
    "Ghost Wolf", "Gust of Wind", "Spirit Walk", "Feral Lunge",  # shaman
})
PULLED = frozenset({"Leap of Faith", "Rescue"})  # cast by someone else, moves the target

Track = list[tuple[float, float, float]]  # (ms, x, y) in yards, sorted by time


@dataclass
class Collision:
    t: float  # ms, report time
    popped: list[str]  # whose eggs hatched – sometimes only one of the two
    runner: str | None = None  # who closed the distance; None without position data
    other: str | None = None
    share: float | None = None  # the runner's part of the approach, 0..1
    distance: float | None = None  # yards between the two when the approach window starts
    window_s: float = 0.0  # how long both carried an egg before, at most APPROACH_MS
    fresh: tuple[str, float] | None = None  # (player, seconds): picked the egg up right before
    mobility: list[tuple[str, float]] = field(default_factory=list)  # (ability, seconds before) of the runner


@dataclass
class WaveHit:
    t: float  # ms, report time
    player: str
    held_s: float  # how long the egg had been carried


@dataclass
class EggFight:
    fight: Fight
    carried: Counter = field(default_factory=Counter)  # eggs picked up per player name
    collisions: list[Collision] = field(default_factory=list)
    waves: list[WaveHit] = field(default_factory=list)


@dataclass
class EggPlayer:
    name: str
    carried: int = 0
    caused: int = 0  # walked into another carrier
    bumped: int = 0  # another carrier walked into them
    unclear: int = 0  # collisions without position data to tell who moved
    waves: int = 0

    @property
    def fails(self) -> int:
        return self.caused + self.waves


# ------------------------------------------------------------------ hatches


def shell_spans(debuffs: list[dict]) -> dict[int, list[tuple[float, float | None]]]:
    """Per player: (picked up, dropped) of every egg; dropped is None if the pull ended first."""
    spans: dict[int, list[tuple[float, float | None]]] = defaultdict(list)
    for e in sorted(debuffs, key=lambda e: e["timestamp"]):
        if e.get("abilityGameID") != SHELL:
            continue
        pid = e.get("targetID")
        if e.get("type") == "applydebuff":
            spans[pid].append((e["timestamp"], None))
        elif e.get("type") == "removedebuff" and spans[pid] and spans[pid][-1][1] is None:
            spans[pid][-1] = (spans[pid][-1][0], e["timestamp"])
    return dict(spans)


def early_hatches(debuffs: list[dict]) -> tuple[list[list[tuple[float, int]]], list[tuple[float, int]]]:
    """Collisions – each a list of (ms, player id) whose egg popped – and wave hits (ms, player id).
    A shell that drops without Noxious Splash or Caustic Waves at the same moment broke as planned
    (or its carrier died)."""
    by_target: dict[int, list[dict]] = defaultdict(list)
    for e in debuffs:
        by_target[e.get("targetID")].append(e)
    splashed, waves = [], []
    for e in debuffs:
        if e.get("abilityGameID") != SHELL or e.get("type") != "removedebuff":
            continue
        t, pid = e["timestamp"], e.get("targetID")
        near = [x for x in by_target[pid] if abs(x["timestamp"] - t) <= SAME_MOMENT_MS]
        if any(x.get("abilityGameID") == SPLASH and x.get("type") == "applydebuff" for x in near):
            splashed.append((t, pid))
        elif any(x.get("abilityGameID") == WAVES and x.get("type") in ("applydebuff", "applydebuffstack")
                 for x in near):
            waves.append((t, pid))
    groups: list[list[tuple[float, int]]] = []
    for t, pid in sorted(splashed):
        if groups and t - groups[-1][0][0] <= COLLISION_MS:
            groups[-1].append((t, pid))
        else:
            groups.append([(t, pid)])
    return groups, sorted(waves)


# ---------------------------------------------------------------- positions


def tracks(events: list[dict]) -> dict[int, Track]:
    """Positions per actor. WCL stores x/y in 1/100 yard, of the event's source (resourceActor 1)
    or its target (resourceActor 2)."""
    raw: dict[int, dict[float, tuple[float, float]]] = defaultdict(dict)
    for e in events:
        if "x" not in e or "y" not in e:
            continue
        actor = e.get("sourceID") if e.get("resourceActor") == 1 else e.get("targetID")
        if actor is not None:
            raw[actor].setdefault(e["timestamp"], (e["x"] / 100, e["y"] / 100))
    return {a: sorted((t, x, y) for t, (x, y) in pts.items()) for a, pts in raw.items()}


def position(track: Track, t: float, max_gap_ms: float = 1500) -> tuple[float, float] | None:
    """Interpolated between the samples around t; None if the nearest one is too far away."""
    if not track:
        return None
    i = bisect.bisect_left(track, (t,))
    if i < len(track) and track[i][0] == t:
        return track[i][1:]
    before = track[i - 1] if i > 0 else None
    after = track[i] if i < len(track) else None
    if before and after and after[0] - before[0] <= 2 * max_gap_ms:
        f = (t - before[0]) / (after[0] - before[0])
        return before[1] + f * (after[1] - before[1]), before[2] + f * (after[2] - before[2])
    near = min((p for p in (before, after) if p), key=lambda p: abs(p[0] - t))
    return near[1:] if abs(near[0] - t) <= max_gap_ms else None


def approach(a: Track, b: Track, end: float, window_ms: float, step_ms: float = 100) -> tuple[float, float, float | None]:
    """Yards a and b each moved towards the other in the window before `end` (negative: away),
    and their distance when it starts."""
    ca = cb = 0.0
    t = end - window_ms
    while t + step_ms <= end:
        a0, a1, b0, b1 = position(a, t), position(a, t + step_ms), position(b, t), position(b, t + step_ms)
        if a0 and a1 and b0 and b1:
            ux, uy = b0[0] - a0[0], b0[1] - a0[1]
            n = math.hypot(ux, uy) or 1.0
            ca += ((a1[0] - a0[0]) * ux + (a1[1] - a0[1]) * uy) / n
            cb -= ((b1[0] - b0[0]) * ux + (b1[1] - b0[1]) * uy) / n
        t += step_ms
    pa, pb = position(a, end - window_ms), position(b, end - window_ms)
    return ca, cb, math.dist(pa, pb) if pa and pb else None


# ------------------------------------------------------------------ analysis


def _holding(spans: dict[int, list[tuple[float, float | None]]], t: float) -> dict[int, float]:
    """Players carrying an egg at t -> when they picked it up. Eggs dropping right at t still count."""
    return {
        pid: start
        for pid, ss in spans.items()
        for start, end in ss
        if start < t and (end is None or end >= t - SAME_MOMENT_MS)
    }


def _mobility(events: list[dict], runner: int, t: float, names: dict[int, str],
              abilities: dict[int, str]) -> list[tuple[str, float]]:
    """Movement abilities of the runner (or pulls by someone else) shortly before t, first use each."""
    out: dict[str, float] = {}
    for e in sorted(events, key=lambda e: e["timestamp"]):
        if not t - WINDOW_BEFORE_MS <= e["timestamp"] <= t:
            continue
        name = abilities.get(e.get("abilityGameID"), "")
        kind, src, tgt = e.get("type"), e.get("sourceID"), e.get("targetID")
        if name in MOBILITY and (
            (kind == "cast" and src == runner) or (kind in ("applybuff", "applydebuff") and tgt == runner)
        ):
            out.setdefault(name, (t - e["timestamp"]) / 1000)
        elif name in PULLED and kind == "cast" and tgt == runner and src != runner:
            out.setdefault(f"{name} von {names.get(src, src)}", (t - e["timestamp"]) / 1000)
    return list(out.items())


def explain_collision(group: list[tuple[float, int]], spans: dict[int, list[tuple[float, float | None]]],
                      events: list[dict], names: dict[int, str], abilities: dict[int, str]) -> Collision:
    """Who walked into whom: the one who closed the distance while both carried an egg."""
    t = group[0][0]
    popped = [pid for _, pid in group]
    col = Collision(t=t, popped=[names.get(p, str(p)) for p in popped])
    tr = tracks(events)
    holding = _holding(spans, t)
    a = popped[0]
    if len(popped) > 1:
        b = popped[1]
    else:  # only one egg popped – the other carrier is the one that came closest
        dist = {}
        for c in holding:
            if c == a:
                continue
            ds = [math.dist(pa, pc) for dt in range(-PARTNER_MS, 1, 100)
                  if (pa := position(tr.get(a, []), t + dt)) and (pc := position(tr.get(c, []), t + dt))]
            if ds:
                dist[c] = min(ds)
        if not dist:
            return col
        b = min(dist, key=dist.get)
    held = {p: t - holding[p] for p in (a, b) if p in holding}
    window = min([APPROACH_MS, *held.values()])
    col.window_s = window / 1000
    fresh = [(p, h) for p, h in held.items() if h < FRESH_MS]
    if fresh:
        p, h = min(fresh, key=lambda x: x[1])
        col.fresh = (names.get(p, str(p)), h / 1000)
    # stop a moment before the hatch: the knock-back afterwards is no approach
    ca, cb, col.distance = approach(tr.get(a, []), tr.get(b, []), t - 100, window)
    if ca <= 0 and cb <= 0:
        col.other = names.get(b, str(b))
        return col
    runner, other = (a, b) if ca >= cb else (b, a)
    col.runner, col.other = names.get(runner, str(runner)), names.get(other, str(other))
    col.share = max(ca, cb) / (max(ca, 0) + max(cb, 0))
    col.mobility = _mobility(events, runner, t, names, abilities)
    return col


def analyze_fight(fight: Fight, debuffs: list[dict], window_events: Callable[[float], list[dict]],
                  names: dict[int, str], abilities: dict[int, str]) -> EggFight:
    """window_events(t) returns every friendly event around t, with positions – only called per collision."""
    spans = shell_spans(debuffs)
    result = EggFight(fight=fight)
    for pid, ss in spans.items():
        result.carried[names.get(pid, str(pid))] += len(ss)
    groups, waves = early_hatches(debuffs)
    for g in groups:
        result.collisions.append(explain_collision(g, spans, window_events(g[0][0]), names, abilities))
    for t, pid in waves:
        start = max((s for s, _ in spans.get(pid, []) if s <= t), default=t)
        result.waves.append(WaveHit(t=t, player=names.get(pid, str(pid)), held_s=(t - start) / 1000))
    return result


def summarize(fights: list[EggFight]) -> list[EggPlayer]:
    """Every carrier, most fails first."""
    players: dict[str, EggPlayer] = {}

    def get(name: str) -> EggPlayer:
        return players.setdefault(name, EggPlayer(name))

    for f in fights:
        for name, n in f.carried.items():
            get(name).carried += n
        for c in f.collisions:
            if c.runner:
                get(c.runner).caused += 1
                get(c.other).bumped += 1
            else:
                for name in c.popped:
                    get(name).unclear += 1
        for w in f.waves:
            get(w.player).waves += 1
    return sorted(players.values(), key=lambda p: (-p.fails, -p.waves, -p.bumped, p.name.lower()))
