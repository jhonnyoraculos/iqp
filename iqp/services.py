from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Iterable
import unicodedata

import pandas as pd
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import joinedload

from iqp.models import (
    AuditLog,
    ClassificationRule,
    CompanySettings,
    DailyRecord,
    Employee,
    ScoreRule,
)
from iqp.initial_employees import INITIAL_EMPLOYEES
from iqp.scoring import (
    DEFAULT_BASE_SCORES,
    DEFAULT_LUNCH_PENALTIES,
    calculate_score,
    calculate_lunch_minutes,
    classification,
    expected_mask_for_day_type,
    normalize_time,
)


STATUS_OPTIONS = ["regular", "inconsistente", "justificado", "falta", "folga", "ferias", "afastamento"]
PUNCH_FIELDS = ["punch_entry", "punch_lunch_out", "punch_lunch_in", "punch_exit"]
PUNCH_LABELS = ["Entrada", "Saída para almoço", "Retorno do almoço", "Saída final"]


def audit(session, user_id: int | None, action: str, entity: str, entity_id: Any, details: dict | None = None):
    session.add(
        AuditLog(
            user_id=user_id,
            action=action,
            entity=entity,
            entity_id=str(entity_id),
            details=details or {},
        )
    )


def ensure_defaults(session) -> None:
    changed = False
    if not session.scalar(select(ScoreRule.id).limit(1)):
        session.add(
            ScoreRule(
                effective_from=date(2000, 1, 1),
                base_scores={str(k): v for k, v in DEFAULT_BASE_SCORES.items()},
                lunch_penalties=DEFAULT_LUNCH_PENALTIES,
            )
        )
        changed = True
    if not session.scalar(select(ClassificationRule.id).limit(1)):
        session.add(
            ClassificationRule(
                effective_from=date(2000, 1, 1),
                ranges={"excelente": 95, "bom": 85, "atencao": 70},
            )
        )
        changed = True
    if not session.get(CompanySettings, 1):
        session.add(CompanySettings(id=1))
        changed = True
    if changed:
        session.commit()


def _normalized_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    return " ".join("".join(char for char in normalized if not unicodedata.combining(char)).upper().split())


def seed_initial_employees(session) -> tuple[int, int]:
    """Inclui a lista fornecida pelo usuário sem duplicar nomes ou matrículas."""
    existing = list(session.scalars(select(Employee)))
    by_name = {_normalized_name(employee.name): employee for employee in existing}
    by_registration = {employee.registration.upper(): employee for employee in existing}
    created = updated = 0
    try:
        for registration, name, role, category in INITIAL_EMPLOYEES:
            employee = by_registration.get(registration) or by_name.get(_normalized_name(name))
            if employee:
                changed = False
                if not employee.role or employee.role.lower() in {"motorista", "ajudante", "outros"}:
                    employee.role = role
                    changed = True
                if employee.category in {"", "outros", None}:
                    employee.category = category
                    changed = True
                if changed:
                    updated += 1
                continue
            employee = Employee(
                name=name,
                registration=registration,
                role=role,
                department="",
                category=category,
                active=True,
                workdays=[0, 1, 2, 3, 4],
                expected_lunch_minutes=60,
                work_schedule="08:00–18:00",
            )
            session.add(employee)
            session.flush()
            audit(
                session,
                None,
                "importar",
                "colaborador",
                employee.id,
                {"origem": "carga inicial solicitada", "matricula_provisoria": registration},
            )
            by_name[_normalized_name(name)] = employee
            by_registration[registration] = employee
            created += 1
        if created or updated:
            session.commit()
    except Exception:
        session.rollback()
        raise
    return created, updated


def apply_unit_scoring_rules(session) -> int:
    """Migra uma vez para +1 por batida, -1 por ausência e -1 por almoço curto."""
    settings = session.get(CompanySettings, 1)
    if not settings or (settings.scoring_version or 1) >= 2:
        return 0

    desired_base = {str(k): value for k, value in DEFAULT_BASE_SCORES.items()}
    desired_lunch = dict(DEFAULT_LUNCH_PENALTIES)
    rules = list(session.scalars(select(ScoreRule)))
    for rule in rules:
        rule.base_scores = desired_base
        rule.lunch_penalties = desired_lunch

    records = list(
        session.scalars(select(DailyRecord).options(joinedload(DailyRecord.employee))).unique()
    )
    for record in records:
        expected = record.employee.expected_lunch_minutes
        result = calculate_score(
            [record.punch_entry, record.punch_lunch_out, record.punch_lunch_in, record.punch_exit],
            record.lunch_minutes,
            expected,
            record.status,
            record.justification_approved,
            desired_base,
            desired_lunch,
            expected_punch_mask=expected_mask_for_day_type(record.day_type),
        )
        record.score = result.final_score
        record.correct_punches = result.correct_punches
        record.missing_punches = result.missing_punches
        record.expected_punches = result.expected_punches
        record.evaluated = result.evaluated
        record.scoring_snapshot = {
            "base_scores": desired_base,
            "lunch_penalties": desired_lunch,
            "expected_lunch_minutes": expected,
            "base_score": result.base_score,
            "lunch_penalty": result.lunch_penalty,
            "day_type": record.day_type,
            "expected_punches": result.expected_punches,
            "version": 2,
        }

    settings.scoring_version = 2
    audit(
        session,
        None,
        "migrar",
        "regra_pontuacao",
        2,
        {"registros_recalculados": len(records), "regra": "+1 marcado / -1 ausente / -1 almoço curto"},
    )
    session.commit()
    return len(records)


def current_score_rule(session, on_date: date) -> ScoreRule:
    rule = session.scalar(
        select(ScoreRule)
        .where(ScoreRule.effective_from <= on_date, ScoreRule.active.is_(True))
        .order_by(ScoreRule.effective_from.desc())
        .limit(1)
    )
    if not rule:
        ensure_defaults(session)
        return current_score_rule(session, on_date)
    return rule


def apply_partial_day_v2(session) -> int:
    """Recalcula jornadas parciais com as máscaras de batidas vigentes."""
    settings = session.get(CompanySettings, 1)
    if not settings or (settings.scoring_version or 1) >= 4:
        return 0
    records = list(
        session.scalars(
            select(DailyRecord)
            .where(DailyRecord.day_type.in_(["ate_almoco", "apos_almoco", "somente_tarde", "entrada_saida"]))
            .options(joinedload(DailyRecord.employee))
        ).unique()
    )
    rules_by_date = {}
    for record in records:
        rule = rules_by_date.setdefault(record.record_date, current_score_rule(session, record.record_date))
        expected = record.employee.expected_lunch_minutes
        result = calculate_score(
            [record.punch_entry, record.punch_lunch_out, record.punch_lunch_in, record.punch_exit],
            record.lunch_minutes,
            expected,
            record.status,
            record.justification_approved,
            rule.base_scores,
            rule.lunch_penalties,
            expected_punch_mask=expected_mask_for_day_type(record.day_type),
        )
        record.score = result.final_score
        record.correct_punches = result.correct_punches
        record.missing_punches = result.missing_punches
        record.expected_punches = result.expected_punches
        record.evaluated = result.evaluated
        record.scoring_snapshot = {
            "base_scores": rule.base_scores,
            "lunch_penalties": rule.lunch_penalties,
            "expected_lunch_minutes": expected,
            "base_score": result.base_score,
            "lunch_penalty": result.lunch_penalty,
            "day_type": record.day_type,
            "expected_punches": result.expected_punches,
            "version": 4,
        }
    settings.scoring_version = 4
    audit(session, None, "migrar", "jornada_parcial", 4, {"registros_recalculados": len(records)})
    session.commit()
    return len(records)


def apply_normalized_scale_v5(session) -> int:
    """Recalcula todos os dias na escala fixa de -4 a +4 com duas casas."""
    settings = session.get(CompanySettings, 1)
    if not settings or (settings.scoring_version or 1) >= 5:
        return 0
    records = list(
        session.scalars(select(DailyRecord).options(joinedload(DailyRecord.employee))).unique()
    )
    rules_by_date = {}
    for record in records:
        if record.record_date not in rules_by_date:
            rules_by_date[record.record_date] = current_score_rule(session, record.record_date)
        rule = rules_by_date[record.record_date]
        expected_lunch = record.employee.expected_lunch_minutes
        result = calculate_score(
            [record.punch_entry, record.punch_lunch_out, record.punch_lunch_in, record.punch_exit],
            record.lunch_minutes,
            expected_lunch,
            record.status,
            record.justification_approved,
            rule.base_scores,
            rule.lunch_penalties,
            expected_punch_mask=expected_mask_for_day_type(record.day_type),
        )
        record.score = result.final_score
        record.correct_punches = result.correct_punches
        record.missing_punches = result.missing_punches
        record.expected_punches = result.expected_punches
        record.evaluated = result.evaluated
        record.scoring_snapshot = {
            "base_scores": rule.base_scores,
            "lunch_penalties": rule.lunch_penalties,
            "expected_lunch_minutes": expected_lunch,
            "base_score": result.base_score,
            "lunch_penalty": result.lunch_penalty,
            "day_type": record.day_type,
            "expected_punches": result.expected_punches,
            "version": 5,
        }
    settings.scoring_version = 5
    audit(session, None, "migrar", "escala_normalizada", 5, {"registros_recalculados": len(records)})
    session.commit()
    return len(records)


def apply_short_lunch_v6(session) -> int:
    """Aplica -1,5 ao almoco curto e corrige os registros existentes."""
    settings = session.get(CompanySettings, 1)
    if not settings or (settings.scoring_version or 1) >= 6:
        return 0
    desired_lunch = dict(DEFAULT_LUNCH_PENALTIES)
    for rule in session.scalars(select(ScoreRule)):
        rule.lunch_penalties = desired_lunch
    records = list(
        session.scalars(select(DailyRecord).options(joinedload(DailyRecord.employee))).unique()
    )
    rules_by_date = {}
    for record in records:
        rule = rules_by_date.setdefault(record.record_date, current_score_rule(session, record.record_date))
        expected_lunch = record.employee.expected_lunch_minutes
        result = calculate_score(
            [record.punch_entry, record.punch_lunch_out, record.punch_lunch_in, record.punch_exit],
            record.lunch_minutes,
            expected_lunch,
            record.status,
            record.justification_approved,
            rule.base_scores,
            desired_lunch,
            expected_punch_mask=expected_mask_for_day_type(record.day_type),
        )
        record.score = result.final_score
        record.correct_punches = result.correct_punches
        record.missing_punches = result.missing_punches
        record.expected_punches = result.expected_punches
        record.evaluated = result.evaluated
        if record.status in {"regular", "inconsistente"}:
            record.status = "regular" if result.missing_punches == 0 and result.lunch_penalty == 0 else "inconsistente"
        record.scoring_snapshot = {
            "base_scores": rule.base_scores,
            "lunch_penalties": desired_lunch,
            "expected_lunch_minutes": expected_lunch,
            "base_score": result.base_score,
            "lunch_penalty": result.lunch_penalty,
            "day_type": record.day_type,
            "expected_punches": result.expected_punches,
            "version": 6,
        }
    settings.scoring_version = 6
    audit(
        session, None, "migrar", "regra_pontuacao", 6,
        {"registros_recalculados": len(records), "regra": "-1,5 por almoco abaixo do previsto"},
    )
    session.commit()
    return len(records)


def current_classification_ranges(session, on_date: date | None = None) -> dict:
    on_date = on_date or date.today()
    rule = session.scalar(
        select(ClassificationRule)
        .where(ClassificationRule.effective_from <= on_date)
        .order_by(ClassificationRule.effective_from.desc())
        .limit(1)
    )
    return rule.ranges if rule else {"excelente": 95, "bom": 85, "atencao": 70}


def list_employees(session, active: bool | None = None) -> list[Employee]:
    query = select(Employee).order_by(Employee.name)
    if active is not None:
        query = query.where(Employee.active.is_(active))
    return list(session.scalars(query))


def employees_for_date(session, on_date: date) -> list[Employee]:
    weekday = on_date.weekday()
    employees = list_employees(session, True)
    return [e for e in employees if weekday in (e.workdays or [])]


def upsert_employee(session, data: dict, user_id: int | None, employee_id: int | None = None) -> Employee:
    registration = str(data["registration"]).strip()
    duplicate = session.scalar(select(Employee).where(Employee.registration == registration))
    if duplicate and duplicate.id != employee_id:
        raise ValueError("Já existe um colaborador com esta matrícula.")
    employee = session.get(Employee, employee_id) if employee_id else Employee()
    if not employee:
        raise ValueError("Colaborador não encontrado.")
    for key in ["name", "registration", "role", "department", "category", "active", "workdays", "expected_lunch_minutes", "work_schedule"]:
        setattr(employee, key, data[key])
    session.add(employee)
    session.flush()
    audit(session, user_id, "editar" if employee_id else "criar", "colaborador", employee.id)
    session.commit()
    return employee


def import_employees(session, frame: pd.DataFrame, user_id: int | None) -> tuple[int, list[str]]:
    required = {"nome", "matricula"}
    normalized = {str(c).strip().lower(): c for c in frame.columns}
    if not required.issubset(normalized):
        raise ValueError("A planilha precisa ter as colunas nome e matricula.")
    count, errors = 0, []
    for idx, row in frame.iterrows():
        try:
            reg = str(row[normalized["matricula"]]).strip()
            existing = session.scalar(select(Employee).where(Employee.registration == reg))
            payload = {
                "name": str(row[normalized["nome"]]).strip(),
                "registration": reg,
                "role": str(row.get(normalized.get("cargo"), "") or ""),
                "department": str(row.get(normalized.get("setor"), "") or ""),
                "category": str(row.get(normalized.get("categoria"), "outros") or "outros").lower(),
                "active": True,
                "workdays": [0, 1, 2, 3, 4],
                "expected_lunch_minutes": int(row.get(normalized.get("intervalo_minutos"), 60) or 60),
                "work_schedule": str(row.get(normalized.get("jornada"), "08:00–18:00") or "08:00–18:00"),
            }
            upsert_employee(session, payload, user_id, existing.id if existing else None)
            count += 1
        except Exception as exc:
            session.rollback()
            errors.append(f"Linha {idx + 2}: {exc}")
    return count, errors


def record_map_for_date(session, on_date: date) -> dict[int, DailyRecord]:
    records = session.scalars(select(DailyRecord).where(DailyRecord.record_date == on_date)).all()
    return {r.employee_id: r for r in records}


def save_daily_records(session, on_date: date, rows: Iterable[dict], user_id: int | None) -> int:
    rule = current_score_rule(session, on_date)
    existing = record_map_for_date(session, on_date)
    count = 0
    try:
        for row in rows:
            employee_id = int(row["employee_id"])
            employee = session.get(Employee, employee_id)
            if not employee:
                continue
            status = str(row.get("status") or "inconsistente").lower()
            day_type = str(row.get("day_type") or "completa").lower()
            punches = [bool(row.get(field)) for field in PUNCH_FIELDS]
            lunch = row.get("lunch_minutes")
            lunch = None if lunch is None or pd.isna(lunch) else int(lunch)
            lunch_start = row.get("lunch_start")
            lunch_end = row.get("lunch_end")
            lunch_start = None if lunch_start is None or pd.isna(lunch_start) else normalize_time(lunch_start)
            lunch_end = None if lunch_end is None or pd.isna(lunch_end) else normalize_time(lunch_end)
            if lunch_start is not None or lunch_end is not None:
                lunch = calculate_lunch_minutes(lunch_start, lunch_end)
            approved = bool(row.get("justification_approved", False))
            result = calculate_score(
                punches,
                lunch,
                employee.expected_lunch_minutes,
                status,
                approved,
                rule.base_scores,
                rule.lunch_penalties,
                expected_punch_mask=expected_mask_for_day_type(day_type),
            )
            if status in {"regular", "inconsistente"}:
                status = "regular" if result.missing_punches == 0 and result.lunch_penalty == 0 else "inconsistente"
            record = existing.get(employee_id) or DailyRecord(employee_id=employee_id, record_date=on_date)
            for field, value in zip(PUNCH_FIELDS, punches):
                setattr(record, field, value)
            record.lunch_minutes = lunch
            record.lunch_start = lunch_start
            record.lunch_end = lunch_end
            record.day_type = day_type
            record.status = status
            record.notes = str(row.get("notes") or "")
            record.justification = str(row.get("justification") or "")
            record.justification_approved = approved
            record.score = result.final_score
            record.correct_punches = result.correct_punches
            record.missing_punches = result.missing_punches
            record.expected_punches = result.expected_punches
            record.evaluated = result.evaluated
            record.score_rule_id = rule.id
            record.scoring_snapshot = {
                "base_scores": rule.base_scores,
                "lunch_penalties": rule.lunch_penalties,
                "expected_lunch_minutes": employee.expected_lunch_minutes,
                "base_score": result.base_score,
                "lunch_penalty": result.lunch_penalty,
                "day_type": day_type,
                "expected_punches": result.expected_punches,
            }
            session.add(record)
            session.flush()
            audit(session, user_id, "editar" if employee_id in existing else "criar", "lancamento", record.id)
            count += 1
        session.commit()
    except Exception:
        session.rollback()
        raise
    return count


def delete_record(session, record_id: int, user_id: int | None):
    record = session.get(DailyRecord, record_id)
    if not record:
        return
    audit(session, user_id, "excluir", "lancamento", record_id, {"data": str(record.record_date), "colaborador_id": record.employee_id})
    session.delete(record)
    session.commit()


def query_records(
    session,
    start: date,
    end: date,
    employee_ids: list[int] | None = None,
    roles: list[str] | None = None,
    departments: list[str] | None = None,
    statuses: list[str] | None = None,
) -> list[DailyRecord]:
    query = (
        select(DailyRecord)
        .options(joinedload(DailyRecord.employee))
        .join(Employee)
        .where(DailyRecord.record_date.between(start, end))
        .order_by(DailyRecord.record_date.desc(), Employee.name)
    )
    if employee_ids:
        query = query.where(DailyRecord.employee_id.in_(employee_ids))
    if roles:
        query = query.where(Employee.role.in_(roles))
    if departments:
        query = query.where(Employee.department.in_(departments))
    if statuses:
        query = query.where(DailyRecord.status.in_(statuses))
    return list(session.scalars(query).unique())


def records_frame(records: list[DailyRecord]) -> pd.DataFrame:
    columns = [
        "id", "data", "colaborador_id", "colaborador", "matricula", "cargo", "setor", "categoria", "tipo_jornada",
        "entrada", "almoco_saida", "almoco_retorno", "saida", "almoco_inicio", "almoco_fim", "almoco_minutos", "intervalo_previsto",
        "situacao", "justificativa", "aprovada", "observacoes", "pontos", "batidas_corretas",
        "batidas_ausentes", "batidas_esperadas", "avaliado", "almoco_reduzido", "creditos_regularidade",
    ]
    rows = []
    for r in records:
        e = r.employee
        expected_mask = expected_mask_for_day_type(r.day_type)
        short_lunch = bool(
            r.evaluated and expected_mask[1] and expected_mask[2]
            and r.punch_lunch_out and r.punch_lunch_in
            and not r.justification_approved
            and r.lunch_minutes is not None and r.lunch_minutes < e.expected_lunch_minutes
        )
        rows.append({
            "id": r.id, "data": r.record_date, "colaborador_id": e.id, "colaborador": e.name,
            "matricula": e.registration, "cargo": e.role, "setor": e.department, "categoria": e.category,
            "tipo_jornada": r.day_type or "completa",
            "entrada": r.punch_entry, "almoco_saida": r.punch_lunch_out, "almoco_retorno": r.punch_lunch_in,
            "saida": r.punch_exit, "almoco_inicio": r.lunch_start, "almoco_fim": r.lunch_end,
            "almoco_minutos": r.lunch_minutes, "intervalo_previsto": e.expected_lunch_minutes,
            "situacao": r.status, "justificativa": r.justification, "aprovada": r.justification_approved,
            "observacoes": r.notes, "pontos": r.score, "batidas_corretas": r.correct_punches,
            "batidas_ausentes": r.missing_punches, "batidas_esperadas": r.expected_punches or 4, "avaliado": r.evaluated,
            "almoco_reduzido": short_lunch,
            "creditos_regularidade": max(float(r.correct_punches) - (0.5 if short_lunch else 0.0), 0.0),
        })
    return pd.DataFrame(rows, columns=columns)


def metrics(frame: pd.DataFrame) -> dict:
    valid = frame[frame["avaliado"] == True] if not frame.empty else frame  # noqa: E712
    if valid.empty:
        return {
            "employees": 0, "score": 0, "avg_score": 0.0, "punch_regularity": None,
            "fully_regular": None, "lunch_compliance": None, "inconsistencies": 0,
            "missing_punches": 0, "zero_punch_days": 0, "short_lunches": 0,
            "minutes_below": 0, "avg_lunch": None,
        }
    lunch_applicable = valid["tipo_jornada"].map(
        lambda value: expected_mask_for_day_type(value)[1] and expected_mask_for_day_type(value)[2]
    )
    lunch_known = valid[
        lunch_applicable & valid["almoco_minutos"].notna()
        & valid["almoco_saida"] & valid["almoco_retorno"]
    ]
    short = valid[valid["almoco_reduzido"]]
    expected_total = valid["batidas_esperadas"].sum()
    irregularities = float(valid["batidas_ausentes"].sum()) + len(short) * 0.5
    return {
        "employees": int(valid["colaborador_id"].nunique()),
        "score": round(float(valid["pontos"].sum()), 2),
        "avg_score": float(valid["pontos"].mean()),
        "punch_regularity": float(valid["creditos_regularidade"].sum() / expected_total * 100) if expected_total else None,
        "fully_regular": float(((valid["batidas_ausentes"] == 0) & ~valid["almoco_reduzido"]).mean() * 100),
        "lunch_compliance": float((lunch_known["almoco_minutos"] >= lunch_known["intervalo_previsto"]).mean() * 100) if len(lunch_known) else None,
        "inconsistencies": round(irregularities, 2),
        "missing_punches": int(valid["batidas_ausentes"].sum()),
        "zero_punch_days": int((valid["batidas_corretas"] == 0).sum()),
        "short_lunches": int(len(short)),
        "minutes_below": int((short["intervalo_previsto"] - short["almoco_minutos"]).sum()),
        "avg_lunch": float(lunch_known["almoco_minutos"].mean()) if len(lunch_known) else None,
    }


def ranking(frame: pd.DataFrame, ranges: dict) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame(columns=["Colaborador", "Dias", "Pontos", "Regularidade", "Classificação", "Inconsistências"])
    valid = frame[frame["avaliado"] == True].copy()  # noqa: E712
    if valid.empty:
        return pd.DataFrame()
    grouped = valid.groupby(["colaborador_id", "colaborador"], as_index=False).agg(
        Dias=("data", "count"), Pontos=("pontos", "sum"), Corretas=("creditos_regularidade", "sum"),
        Esperadas=("batidas_esperadas", "sum"),
    )
    grouped = grouped.rename(columns={"colaborador": "Colaborador"})
    grouped["Inconsistências"] = grouped["Esperadas"] - grouped["Corretas"]
    grouped["Regularidade"] = grouped["Corretas"] / grouped["Esperadas"] * 100
    grouped["Classificação"] = grouped["Regularidade"].map(lambda x: classification(x, ranges))
    return grouped.sort_values(["Regularidade", "Pontos"], ascending=False).reset_index(drop=True)


def punch_inconsistencies(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        labels = PUNCH_LABELS + ["Intervalo de almoço reduzido"]
        return pd.DataFrame({"Tipo": labels, "Total": [0] * len(labels)})
    valid = frame[frame["avaliado"] == True]  # noqa: E712
    cols = ["entrada", "almoco_saida", "almoco_retorno", "saida"]
    totals = []
    for index, column in enumerate(cols):
        expected = valid["tipo_jornada"].map(lambda value: expected_mask_for_day_type(value)[index])
        totals.append(int((expected & ~valid[column].astype(bool)).sum()))
    totals.append(int(valid["almoco_reduzido"].sum()))
    return pd.DataFrame({"Tipo": PUNCH_LABELS + ["Intervalo de almoço reduzido"], "Total": totals})


def recurrence(frame: pd.DataFrame, minimum: int = 3) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame()
    inc = frame[(frame["batidas_ausentes"] > 0) | frame["almoco_reduzido"]]
    grouped = inc.groupby("colaborador", as_index=False).agg(Ocorrências=("data", "count"), Última=("data", "max"))
    return grouped[grouped["Ocorrências"] >= minimum].sort_values("Ocorrências", ascending=False)
