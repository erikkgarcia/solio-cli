"""Turn a saved Solio result (results_*.json, written by solve.py) into a summary."""

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Transfer:
    out_player: str
    in_player: str


@dataclass
class GameweekPlan:
    gameweek: str  # "GW17"
    points: float | None  # expected points
    low: float | None  # range shown under the points, relative (e.g. -5)
    high: float | None  # e.g. +18
    bank: str  # "£0.1"
    free_transfers: str  # "1/5" = transfers used / available
    transfers: list[Transfer] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)  # other labels in the box (e.g. a chip)

    @property
    def points_range(self) -> str:
        if self.points is None or self.low is None or self.high is None:
            return ""
        return f"{self.points + self.low:.0f}–{self.points + self.high:.0f}"


@dataclass
class SolveResults:
    total_points: float
    total_transfers: int
    final_bank: str
    gameweek_plans: list[GameweekPlan] = field(default_factory=list)
    settings: dict = field(default_factory=dict)
    preset: str = ""
    risk: str = ""  # "±46.2" from the plans table
    current_plan_points: float | None = None  # your saved plan (no changes) over the same weeks
    created: str = ""
    alternatives: list[tuple[float, list[Transfer]]] = field(default_factory=list)  # next-best plans: points, moves this week

    @property
    def next_best(self) -> str:
        """The best plan with another move this week, and how many points it differs. Empty = not known."""
        if not self.alternatives:
            return ""
        points, moves = self.alternatives[0]
        gap = round(self.total_points - points, 1)
        move = ", ".join(f"{t.out_player} → {t.in_player}" for t in moves) or "Roll"
        return f"{move} ({'equal' if not gap else f'{abs(gap):.1f} pts ' + ('behind' if gap > 0 else 'ahead')})"

    @property
    def gain(self) -> float | None:
        if self.current_plan_points is None:
            return None
        return round(self.total_points - self.current_plan_points, 1)

    @property
    def gw_span(self) -> str:
        if not self.gameweek_plans:
            return ""
        return f"{self.gameweek_plans[0].gameweek}–{self.gameweek_plans[-1].gameweek}"


def parse_results_data(data: dict) -> SolveResults:
    plans = [
        GameweekPlan(
            gameweek=g.get("gameweek") or "?",
            points=g.get("points"),
            low=g.get("low"),
            high=g.get("high"),
            bank=g.get("bank", ""),
            free_transfers=g.get("free_transfers", ""),
            transfers=[Transfer(t.get("out") or "?", t.get("in") or "?") for t in g.get("transfers", [])],
            extra=g.get("extra", []),
        )
        for g in data.get("gameweeks", [])
    ]
    ev = data.get("evaluation") or {}
    draft = data.get("draft") or {}
    saved = data.get("saved") or []
    total_transfers = draft.get("transfers")  # from the PLANS table
    if total_transfers is None:
        total_transfers = sum(len(p.transfers) for p in plans)
    settings = data.get("settings") or {}
    return SolveResults(
        total_points=ev.get("points") or draft.get("points") or 0.0,
        total_transfers=int(total_transfers),
        # The end box's "£" figure is NOT the bank (showed £0.0 while every GW box said £0.6):
        # use the last gameweek's bank.
        final_bank=(plans[-1].bank if plans and plans[-1].bank else ev.get("bank", "")),
        gameweek_plans=plans,
        settings=settings,
        preset=settings.get("preset", ""),
        risk=draft.get("risk", ""),
        current_plan_points=saved[0].get("points") if saved else None,
        created=data.get("created", ""),
        alternatives=[(a["points"], [Transfer(t.get("out") or "?", t.get("in") or "?") for t in a["transfers"]])
                      for a in data.get("alternatives") or []],
    )


def parse_results_file(file_path: Path) -> SolveResults:
    return parse_results_data(json.loads(Path(file_path).read_text(encoding="utf-8")))


def settings_line(s: dict, preset: str = "") -> str:
    parts = []
    if s.get("horizon_weeks") is not None:
        parts.append(f"horizon {s['horizon_weeks']} GWs")
    if preset:
        parts.append(f"preset {preset}")
    if s.get("decision_disruption_probability") is not None:
        parts.append(f"disruption {s['decision_disruption_probability']:.0%}")
    if s.get("risk_preference") is not None:
        parts.append(f"risk {s['risk_preference']:+.2f}")
    return ", ".join(parts)


def format_results_text(results: SolveResults) -> str:
    lines = ["=" * 50, "SOLIO OPTIMISATION RESULTS", "=" * 50, ""]
    lines.append(f"Projected points ({results.gw_span}): {results.total_points}")
    if results.gain is not None:
        lines.append(f"Your current plan: {results.current_plan_points} ({results.gain:+.1f} with this plan)")
    lines.append(f"Transfers: {results.total_transfers}   Bank at the end: {results.final_bank}")
    if results.risk:
        lines.append(f"Uncertainty: {results.risk} pts")
    if results.next_best:
        lines.append(f"Next-best move this week: {results.next_best}")
    lines.append(f"Settings: {settings_line(results.settings, results.preset)}")
    lines.append("")
    for p in results.gameweek_plans:
        head = f"{p.gameweek}: {p.points} pts"
        if p.points_range:
            head += f" (range {p.points_range})"
        lines.append(head)
        info = f"  Transfers {p.free_transfers or '-'} | Bank {p.bank or '-'}"
        if p.extra:
            info += " | " + ", ".join(p.extra)
        lines.append(info)
        for t in p.transfers:
            lines.append(f"    {t.out_player} -> {t.in_player}")
    return "\n".join(lines)


def latest_results_file() -> Path | None:
    from .config import OUTPUT_DIR

    files = sorted(OUTPUT_DIR.glob("results_*.json"), key=lambda f: f.stat().st_mtime)
    return files[-1] if files else None


def main():
    """`solio-parse`: print the most recent saved result."""
    f = latest_results_file()
    if not f:
        print("No results_*.json files in the output folder yet.")
        return
    print(f"Parsing: {f}\n")
    print(format_results_text(parse_results_file(f)))


if __name__ == "__main__":
    main()
