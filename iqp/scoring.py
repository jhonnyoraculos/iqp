from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


NON_EVALUATED = {"folga", "ferias", "afastamento"}


@dataclass(frozen=True)
class ScoreResult:
    correct_punches: int
    missing_punches: int
    base_score: int
    lunch_penalty: int
    final_score: int
    evaluated: bool


DEFAULT_BASE_SCORES = {4: 3, 3: 2, 2: 1, 1: 0, 0: -3}
DEFAULT_LUNCH_PENALTIES = {
    "100": 0,
    "83": -1,
    "50": -2,
    "25": -3,
    "1": -4,
    "0": -5,
}


def lunch_penalty(
    minutes: int | None,
    expected_minutes: int,
    penalties: Mapping[str, int] | None = None,
) -> int:
    """Calcula a penalidade proporcional ao intervalo previsto.

    As chaves são limites percentuais mínimos: 100%, 83%, 50%, 25%, >0 e 0.
    Para 60 minutos isso reproduz 60+, 50–59, 30–49, 15–29, 1–14 e 0.
    """
    if minutes is None:
        return 0
    penalties = penalties or DEFAULT_LUNCH_PENALTIES
    expected = max(int(expected_minutes or 0), 1)
    ratio = max(minutes, 0) / expected * 100
    if ratio >= 100:
        return int(penalties.get("100", 0))
    if ratio >= 83.333333:
        return int(penalties.get("83", -1))
    if ratio >= 50:
        return int(penalties.get("50", -2))
    if ratio >= 25:
        return int(penalties.get("25", -3))
    if minutes > 0:
        return int(penalties.get("1", -4))
    return int(penalties.get("0", -5))


def calculate_score(
    punches: list[bool] | tuple[bool, ...],
    lunch_minutes: int | None,
    expected_lunch_minutes: int = 60,
    status: str = "regular",
    justification_approved: bool = False,
    base_scores: Mapping[int | str, int] | None = None,
    lunch_penalties: Mapping[str, int] | None = None,
) -> ScoreResult:
    """Aplica as regras diárias e mantém pontuação e regularidade separados."""
    status = (status or "regular").lower()
    correct = sum(bool(item) for item in punches[:4])
    missing = 4 - correct
    if status in NON_EVALUATED:
        return ScoreResult(correct, missing, 0, 0, 0, False)
    scores = base_scores or DEFAULT_BASE_SCORES
    base = int(scores.get(correct, scores.get(str(correct), 0)))
    penalty = 0
    lunch_known = len(punches) >= 3 and bool(punches[1]) and bool(punches[2])
    if lunch_known and lunch_minutes is not None:
        penalty = lunch_penalty(lunch_minutes, expected_lunch_minutes, lunch_penalties)
    if justification_approved:
        penalty = 0
        # A justificativa aprovada não pune batidas ausentes.
        base = int(scores.get(4, scores.get("4", 3)))
    return ScoreResult(correct, missing, base, penalty, base + penalty, True)


def classification(regularity: float | None, ranges: Mapping[str, float] | None = None) -> str:
    if regularity is None:
        return "Sem dados"
    ranges = ranges or {"excelente": 95, "bom": 85, "atencao": 70}
    if regularity >= float(ranges["excelente"]):
        return "Excelente"
    if regularity >= float(ranges["bom"]):
        return "Bom"
    if regularity >= float(ranges["atencao"]):
        return "Atenção"
    return "Crítico"

