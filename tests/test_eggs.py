"""Ula'tek eggs: early hatches from collisions and waves, who walked into whom."""
from __future__ import annotations

import pytest

from wcl_coach import cli
from wcl_coach import eggs as E
from wcl_coach.fetch import Fight
from wcl_coach.render import eggs_summary

START, DUR = 1_000_000, 300_000
NAMES = {1: "Anna", 2: "Bert", 3: "Cleo", 4: "Dora", 5: "Emil"}
TELEPORT = 48020
ABILITIES = {TELEPORT: "Demonic Circle: Teleport", 999: "Fireball"}
FIGHT = Fight(id=7, name="Ula'tek", encounter_id=3200, kill=False, difficulty=5, start=START, end=START + DUR,
              boss_pct=80.0)
T_COL = START + 30_000  # the collision


def ms(s: float) -> int:
    return int(START + s * 1000)


def aura(t: int, kind: str, pid: int, ability: int = E.SHELL) -> dict:
    return {"timestamp": t, "type": kind, "sourceID": 90, "targetID": pid, "abilityGameID": ability}


def debuffs(pairs: bool = True, bert_picks_up: float = 12) -> list[dict]:
    """Anna and Bert collide at 30s, a wave pops Cleo's egg at 40s, Dora's breaks as planned at 50s
    (the wave 0.45s later is no fail)."""
    ev = [aura(ms(10), "applydebuff", 1), aura(ms(bert_picks_up), "applydebuff", 2),
          aura(ms(14), "applydebuff", 3), aura(ms(16), "applydebuff", 4)]
    ev += [aura(T_COL, "removedebuff", 1), aura(T_COL + 2, "applydebuff", 1, E.SPLASH)]
    if pairs:
        ev += [aura(T_COL + 1, "removedebuff", 2), aura(T_COL + 3, "applydebuff", 2, E.SPLASH)]
    else:
        ev.append(aura(ms(45), "removedebuff", 2))
    ev += [aura(ms(40), "removedebuff", 3), aura(ms(40) + 2, "applydebuff", 3, E.WAVES)]
    ev += [aura(ms(50), "removedebuff", 4), aura(ms(50) + 450, "applydebuff", 4, E.WAVES)]
    ev.append(aura(ms(41), "applydebuff", 5, E.WAVES))  # no egg, no fail
    return ev


def pos(t: float, pid: int, x: float, y: float = 0.0) -> dict:
    """A damage event with the target's position – WCL stores 1/100 yard."""
    return {"timestamp": t, "type": "damage", "sourceID": 90, "targetID": pid, "abilityGameID": 1,
            "resourceActor": 2, "x": round(x * 100), "y": round(y * 100)}


def window(run_from: float = 3.0) -> list[dict]:
    """Anna stands at 0; Bert waits 20 yards away, then runs in during the last `run_from` seconds
    after a Demonic Circle: Teleport. Emil (no egg) stands right next to Anna."""
    ev = []
    for i in range(-40, 6):
        t = T_COL + i * 100
        rel = i / 10  # seconds relative to the collision
        bert = 20 if rel <= -run_from else 1 + 19 * (-rel / run_from) if rel < 0 else 1
        ev += [pos(t, 1, 0), pos(t, 2, bert), pos(t, 5, -0.5)]
    ev.append({"timestamp": T_COL - 600, "type": "cast", "sourceID": 2, "targetID": -1, "abilityGameID": TELEPORT,
               "resourceActor": 1, "x": 500, "y": 0})
    ev.append({"timestamp": T_COL - 500, "type": "cast", "sourceID": 1, "targetID": 90, "abilityGameID": 999})
    return ev


def analyze(debuff_events, window_events) -> E.EggFight:
    return E.analyze_fight(FIGHT, debuff_events, lambda t: window_events, NAMES, ABILITIES)


# ------------------------------------------------------------------ detection


def test_early_hatches_collision_and_wave_but_not_a_normal_break():
    groups, waves = E.early_hatches(debuffs())
    assert groups == [[(T_COL, 1), (T_COL + 1, 2)]]
    assert waves == [(ms(40), 3)]  # Dora's egg had broken already when the wave came


def test_shell_spans():
    spans = E.shell_spans(debuffs())
    assert spans[1] == [(ms(10), T_COL)] and spans[4] == [(ms(16), ms(50))]
    assert E.shell_spans([aura(ms(5), "applydebuff", 1)]) == {1: [(ms(5), None)]}


def test_positions_interpolate_and_give_up_on_gaps():
    tr = E.tracks([pos(1000, 1, 0), pos(2000, 1, 10),
                   {"timestamp": 1500, "sourceID": 3, "targetID": 1, "resourceActor": 1, "x": 9900, "y": 0}])
    assert tr[3] == [(1500, 99.0, 0.0)]  # resourceActor 1: the position is the source's
    assert E.position(tr[1], 1500) == pytest.approx((5.0, 0.0))
    assert E.position(tr[1], 2000) == (10.0, 0.0)
    assert E.position(tr[1], 9000) is None  # nothing near
    assert E.position([], 1000) is None


# ------------------------------------------------------------------ who walked in


def test_collision_runner_is_who_closed_the_distance():
    res = analyze(debuffs(), window())
    [col] = res.collisions
    assert col.popped == ["Anna", "Bert"]
    assert (col.runner, col.other) == ("Bert", "Anna")
    assert col.share == pytest.approx(1.0)
    assert col.distance == pytest.approx(20, abs=0.5) and col.window_s == 3.0
    assert col.mobility == [("Demonic Circle: Teleport", 0.6)]  # Anna's Fireball is no movement
    assert col.fresh is None
    assert [(w.player, w.held_s) for w in res.waves] == [("Cleo", 26.0)]
    assert res.carried == {"Anna": 1, "Bert": 1, "Cleo": 1, "Dora": 1}


def test_single_popped_egg_finds_the_other_carrier_not_a_bystander():
    res = analyze(debuffs(pairs=False), window())
    [col] = res.collisions
    assert col.popped == ["Anna"]
    assert (col.runner, col.other) == ("Bert", "Anna")  # Emil stands closer but carries no egg


def test_fresh_pickup_next_to_a_carrier():
    res = analyze(debuffs(bert_picks_up=28.5), window(run_from=1.0))
    [col] = res.collisions
    assert col.fresh == ("Bert", 1.5) and col.window_s == 1.5
    assert col.runner == "Bert"


def test_collision_without_positions_stays_unclear():
    res = analyze(debuffs(), [])
    [col] = res.collisions
    assert col.runner is None and col.share is None
    players = {p.name: p for p in E.summarize([res])}
    assert players["Anna"].unclear == players["Bert"].unclear == 1
    assert players["Anna"].fails == 0 and players["Cleo"].fails == 1


def test_summary_tables():
    res = analyze(debuffs(), window())
    md = eggs_summary("Raid", [res], markdown=True)
    assert "_1 Pull · 3 Eier zu früh geschlüpft: 1 Kollision, 1 Welle_" in md
    assert "| Cleo | 1 | – | – | 1 | 1 |" in md and "| Bert | 1 | 1 | – | – | 1 |" in md
    assert "| Anna | 1 | – | 1 | – | – |" in md
    assert md.index("| Cleo") < md.index("| Bert") < md.index("| Anna")  # most fails, then waves first
    assert "| #7 | 0:30 | Bert → Anna | 100% | 20y in 3.0s | Demonic Circle: Teleport 0.6s vorher |" in md
    assert "| #7 | Wipe (80%) | 5:00 | 0:30 Kollision Bert → Anna · 0:40 Welle Cleo |" in md
    assert "Kollision ungeklärt" not in md


# ------------------------------------------------------------------ end to end


class FakeEggClient:
    """Ula'tek #7 with the pull above, another boss #8 without eggs."""

    def __init__(self):
        self.windows = []

    def query(self, gql, variables=None, cache=True):
        v = variables or {}
        if "fights(killType" in gql:
            fights = [{"id": 7, "name": "Ula'tek", "encounterID": 3200, "kill": False, "difficulty": 5,
                       "startTime": START, "endTime": START + DUR, "fightPercentage": 80.0},
                      {"id": 8, "name": "Other Boss", "encounterID": 3201, "kill": True, "difficulty": 5,
                       "startTime": START + DUR, "endTime": START + 2 * DUR, "fightPercentage": 0}]
            actors = [{"id": i, "name": n, "server": "S"} for i, n in NAMES.items()]
            return {"reportData": {"report": {"code": v["code"], "title": "Raid", "zone": {"name": "Z"},
                                              "fights": fights, "masterData": {"actors": actors}}}}
        if "abilities" in gql:
            return {"reportData": {"report": {"masterData": {"abilities": [
                {"gameID": k, "name": n} for k, n in ABILITIES.items()]}}}}
        if "filterExpression" in gql:
            assert v["flt"] == f"ability.id in ({E.SHELL}, {E.SPLASH}, {E.WAVES})"
            data = debuffs() if v["fid"] == [7] else []
            return {"reportData": {"report": {"events": {"data": data, "nextPageTimestamp": None}}}}
        if "includeResources" in gql:
            self.windows.append((v["st"], v["et"]))
            data = [e for e in window() if v["st"] <= e["timestamp"] <= v["et"]]
            return {"reportData": {"report": {"events": {"data": data, "nextPageTimestamp": None}}}}
        raise AssertionError(f"unexpected query: {gql[:80]}")


def test_eggs_end_to_end(monkeypatch, capsys, tmp_path):
    client = FakeEggClient()
    monkeypatch.setattr(cli, "_client", lambda args: client)
    out_md = tmp_path / "eggs.md"
    cli.main(["eggs", "AbCdEf1234567890", "--md", str(out_md)])  # default: only the Ula'tek pulls
    captured = capsys.readouterr()
    assert "Ula'tek – Eierträger: Raid" in captured.out
    assert "Bert → Anna" in captured.out and "0:40 Welle Cleo" in captured.out
    assert "Other Boss" not in captured.err
    assert client.windows == [(T_COL - E.WINDOW_BEFORE_MS, T_COL + E.WINDOW_AFTER_MS)]  # positions only around it
    assert out_md.read_text().startswith("# Ula'tek – Eierträger: Raid")

    cli.main(["eggs", "AbCdEf1234567890", "-f", "all"])
    assert "übersprungen: keine Eier" in capsys.readouterr().err


def test_eggs_without_ulatek(monkeypatch):
    client = FakeEggClient()
    monkeypatch.setattr(cli, "_client", lambda args: client)
    with pytest.raises(SystemExit, match="nur bei Ula'tek"):
        cli.main(["eggs", "AbCdEf1234567890", "-f", "8"])
