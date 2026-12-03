from datetime import date, time

import pandas as pd
import pytest

from iqp.scoring import calculate_lunch_minutes, calculate_score, classification, expected_mask_for_day_type, lunch_penalty
from iqp.initial_employees import INITIAL_EMPLOYEES
from iqp.auth import hash_remember_token
from iqp.services import metrics
from iqp.ui import _daily_row_payload, _format_daily_score, last_closed_month


def test_base_scores():
    assert calculate_score([1, 1, 1, 1], None).final_score == 4
    assert calculate_score([1, 1, 1, 0], None).final_score == 2
    assert calculate_score([1, 1, 0, 0], None).final_score == 0
    assert calculate_score([1, 0, 0, 0], None).final_score == -2
    assert calculate_score([0, 0, 0, 0], None).final_score == -4


def test_lunch_penalties_for_sixty_minutes():
    assert lunch_penalty(60, 60) == 0
    assert lunch_penalty(50, 60) == -1.5
    assert lunch_penalty(30, 60) == -1.5
    assert lunch_penalty(15, 60) == -1.5
    assert lunch_penalty(1, 60) == -1.5
    assert lunch_penalty(0, 60) == -1.5


def test_lunch_minutes_are_calculated_from_times():
    assert calculate_lunch_minutes(time(12, 0), time(13, 0)) == 60
    assert calculate_lunch_minutes(time(12, 15), time(12, 50)) == 35
    assert calculate_lunch_minutes("12:00", "13:00") == 60
    assert calculate_lunch_minutes("12:15:00", "12:50:00") == 35
    assert calculate_lunch_minutes(None, time(13, 0)) is None
    with pytest.raises(ValueError):
        calculate_lunch_minutes(time(13, 0), time(12, 0))


def test_missing_lunch_punch_disables_lunch_penalty():
    result = calculate_score([1, 0, 1, 1], 10)
    assert result.lunch_penalty == 0


def test_blank_lunch_is_positive_even_with_both_lunch_punches():
    result = calculate_score([1, 1, 1, 1], None)
    assert result.lunch_penalty == 0
    assert result.final_score == 4


def test_short_lunch_penalty_only_with_both_lunch_punches():
    complete_lunch = calculate_score([1, 1, 1, 1], 1)
    missing_return = calculate_score([1, 1, 0, 1], 1)
    assert complete_lunch.lunch_penalty == -1.5
    assert complete_lunch.final_score == 2.5
    assert missing_return.lunch_penalty == 0
    assert missing_return.final_score == 2


def test_short_lunch_is_half_irregular_in_metrics():
    frame = pd.DataFrame([{
        "avaliado": True,
        "colaborador_id": 1,
        "tipo_jornada": "completa",
        "pontos": 2.5,
        "batidas_corretas": 4,
        "batidas_esperadas": 4,
        "batidas_ausentes": 0,
        "almoco_saida": True,
        "almoco_retorno": True,
        "almoco_minutos": 45,
        "intervalo_previsto": 60,
        "almoco_reduzido": True,
        "creditos_regularidade": 3.5,
    }])
    result = metrics(frame)
    assert result["punch_regularity"] == 87.5
    assert result["fully_regular"] == 0
    assert result["inconsistencies"] == 0.5


def test_no_punches_action_forces_four_absences_and_minus_four():
    payload = _daily_row_payload(pd.Series({
        "employee_id": 7,
        "Jornada": "Completa (4)",
        "Entrada": True,
        "Almoço": True,
        "Retorno": True,
        "Saída": True,
        "Início almoço": time(12, 0),
        "Fim almoço": time(13, 0),
        "Min.": 60,
        "Situação": "regular",
        "Sem batidas": True,
        "Não conta": True,
        "Justificativa": "",
        "Aprovada": True,
        "Observações": "",
    }))
    punches = [
        payload["punch_entry"], payload["punch_lunch_out"],
        payload["punch_lunch_in"], payload["punch_exit"],
    ]
    assert punches == [False, False, False, False]
    assert payload["status"] == "inconsistente"
    assert payload["lunch_start"] is None
    assert payload["lunch_end"] is None
    assert payload["justification_approved"] is False
    assert calculate_score(punches, payload["lunch_minutes"]).final_score == -4


def test_approved_justification_is_not_penalized():
    result = calculate_score([0, 0, 0, 0], 0, justification_approved=True)
    assert result.final_score == 4


def test_leave_is_not_evaluated():
    result = calculate_score([0, 0, 0, 0], 0, status="ferias")
    assert result.evaluated is False


def test_not_counted_day_is_neutral():
    result = calculate_score([0, 0, 0, 0], 0, status="nao_conta")
    assert result.evaluated is False
    assert result.final_score == 0


def test_until_lunch_expects_only_two_punches():
    mask = expected_mask_for_day_type("ate_almoco")
    complete = calculate_score([1, 1, 0, 0], 10, expected_punch_mask=mask)
    one_missing = calculate_score([1, 0, 0, 0], 10, expected_punch_mask=mask)
    assert complete.expected_punches == 2
    assert complete.correct_punches == 2
    assert complete.missing_punches == 0
    assert complete.final_score == 4
    assert complete.lunch_penalty == 0
    assert one_missing.final_score == 0


def test_after_lunch_and_entry_exit_masks():
    after_lunch = calculate_score([1, 1, 1, 0], None, expected_punch_mask=expected_mask_for_day_type("apos_almoco"))
    after_lunch_one_missing = calculate_score([1, 1, 0, 0], None, expected_punch_mask=expected_mask_for_day_type("apos_almoco"))
    after_lunch_two_missing = calculate_score([1, 0, 0, 0], None, expected_punch_mask=expected_mask_for_day_type("apos_almoco"))
    afternoon_only = calculate_score([0, 0, 1, 1], None, expected_punch_mask=expected_mask_for_day_type("somente_tarde"))
    entry_exit = calculate_score([1, 0, 0, 1], None, expected_punch_mask=expected_mask_for_day_type("entrada_saida"))
    assert after_lunch.expected_punches == 3
    assert after_lunch.final_score == 4
    assert after_lunch_one_missing.correct_punches == 2
    assert after_lunch_one_missing.missing_punches == 1
    assert after_lunch_one_missing.final_score == 1.33
    assert after_lunch_two_missing.final_score == -1.33
    assert afternoon_only.final_score == 4
    assert entry_exit.final_score == 4


def test_classification_boundaries():
    assert classification(None) == "Sem dados"
    assert classification(95) == "Excelente"
    assert classification(85) == "Bom"
    assert classification(70) == "Atenção"
    assert classification(69.99) == "Crítico"


def test_initial_employee_list_is_complete_and_unique():
    assert len(INITIAL_EMPLOYEES) == 49
    assert len({row[0] for row in INITIAL_EMPLOYEES}) == 49
    assert len({row[1] for row in INITIAL_EMPLOYEES}) == 49
    assert sum(row[3] == "motorista" for row in INITIAL_EMPLOYEES) == 24
    assert sum(row[3] == "ajudante" for row in INITIAL_EMPLOYEES) == 25


def test_remember_token_is_hashed_before_storage():
    token = "token-secreto-do-navegador"
    digest = hash_remember_token(token)
    assert token not in digest
    assert len(digest) == 64
    assert digest == hash_remember_token(token)


def test_daily_score_has_visible_color_indicator():
    assert _format_daily_score(3) == "🟢 +3"
    assert _format_daily_score(1.33) == "🟢 +1,33"
    assert _format_daily_score(-1.33) == "🔴 -1,33"
    assert _format_daily_score(0) == "🟠 0"
    assert _format_daily_score(-3) == "🔴 -3"
    assert _format_daily_score(None) == "⚪ —"
    assert _format_daily_score(0, evaluated=False) == "⚪ NC"


def test_last_closed_month_handles_year_boundary():
    assert last_closed_month(date(2026, 12, 2)) == date(2026, 11, 30)
    assert last_closed_month(date(2027, 1, 10)) == date(2026, 12, 31)
