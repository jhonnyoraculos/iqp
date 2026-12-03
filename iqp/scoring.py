from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from typing import Mapping


NON_EVALUATED = {"folga", "ferias", "afastamento", "nao_conta"}
DAY_TYPE_MASKS = {
    "completa": (True, True, True, True),
    "ate_almoco": (True, True, False, False),
    "apos_almoco": (True, True, True, False),
    "somente_tarde": (False, False, True, True),
    "entrada_saida": (True, False, False, True),
}


@dataclass(frozen=True)
class ScoreResult:
    correct_punches: int
    missing_punches: int
    expected_punches: int
    base_score: float
    lunch_penalty: float
    final_score: float
    evaluated: bool


DEFAULT_BASE_SCORES = {4: 4, 3: 2, 2: 0, 1: -2, 0: -4}
DEFAULT_LUNCH_PENALTIES = {
    "100": 0,
    "83": -1.5,
    "50": -1.5,
    "25": -1.5,
    "1": -1.5,
    "0": -1.5,
}


def lunch_penalty(
    minutes: int | None,
    expected_minutes: int,
    penalties: Mapping[str, float] | None = None,
) -> float:
    """Calcula a penalidade configurável do intervalo previsto.

    Na regra padrão, qualquer duração informada abaixo do previsto vale -1,5.
    O campo vazio é tratado antes e não gera penalidade.
    """
    if minutes is None:
        return 0
    penalties = penalties or DEFAULT_LUNCH_PENALTIES
    expected = max(int(expected_minutes or 0), 1)
    ratio = max(minutes, 0) / expected * 100
    if ratio >= 100:
        return float(penalties.get("100", 0))
    if ratio >= 83.333333:
        return float(penalties.get("83", -1.5))
    if ratio >= 50:
        return float(penalties.get("50", -1.5))
    if ratio >= 25:
        return float(penalties.get("25", -1.5))
    if minutes > 0:
        return float(penalties.get("1", -1.5))
    return float(penalties.get("0", -1.5))


def calculate_score(
    punches: list[bool] | tuple[bool, ...],
    lunch_minutes: int | None,
    expected_lunch_minutes: int = 60,
    status: str = "regular",
    justification_approved: bool = False,
    base_scores: Mapping[int | str, int] | None = None,
    lunch_penalties: Mapping[str, float] | None = None,
    expected_punch_mask: list[bool] | tuple[bool, ...] | None = None,
) -> ScoreResult:
    """Aplica as regras diárias e mantém pontuação e regularidade separados."""
    status = (status or "regular").lower()
    expected_mask = tuple(expected_punch_mask or (True, True, True, True))[:4]
    expected = sum(bool(item) for item in expected_mask)
    correct = sum(bool(punches[index]) for index in range(4) if expected_mask[index])
    missing = expected - correct
    if status in NON_EVALUATED:
        return ScoreResult(correct, missing, expected, 0, 0, 0, False)
    # A escala diária permanece sempre entre -4 e +4. O peso é
    # distribuído igualmente pela quantidade de batidas esperadas.
    base = round(((2 * correct - expected) * 4 / expected), 2) if expected else 0.0
    penalty = 0
    lunch_known = expected_mask[1] and expected_mask[2] and bool(punches[1]) and bool(punches[2])
    if lunch_known and lunch_minutes is not None:
        penalty = lunch_penalty(lunch_minutes, expected_lunch_minutes, lunch_penalties)
    if justification_approved:
        penalty = 0
        # A justificativa aprovada não pune batidas ausentes.
        base = 4.0 if expected else 0.0
    return ScoreResult(correct, missing, expected, base, penalty, round(base + penalty, 2), True)


def expected_mask_for_day_type(day_type: str | None) -> tuple[bool, bool, bool, bool]:
    return DAY_TYPE_MASKS.get(day_type or "completa", DAY_TYPE_MASKS["completa"])


def normalize_time(value) -> time | None:
    if value is None:
        return None
    if isinstance(value, time):
        return value
    if isinstance(value, datetime):
        return value.time().replace(microsecond=0)
    if hasattr(value, "to_pydatetime"):
        converted = value.to_pydatetime()
        return converted.time().replace(microsecond=0) if isinstance(converted, datetime) else converted
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return time.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"Horário inválido: {value}") from exc
    raise ValueError(f"Formato de horário não reconhecido: {type(value).__name__}")


def calculate_lunch_minutes(start: time | str | None, end: time | str | None) -> int | None:
    start = normalize_time(start)
    end = normalize_time(end)
    if start is None or end is None:
        return None
    start_total = start.hour * 60 + start.minute
    end_total = end.hour * 60 + end.minute
    if end_total < start_total:
        raise ValueError("O fim do almoço deve ser posterior ao início.")
    return end_total - start_total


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

