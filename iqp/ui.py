from __future__ import annotations

import hashlib
import io
from datetime import date, datetime, timedelta

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import func, select

from iqp.auth import create_user, hash_password
from iqp.database import get_session
from iqp.models import AuditLog, ClassificationRule, CompanySettings, DailyRecord, Employee, ScoreRule, User
from iqp.reports import automatic_analysis, build_excel, build_pdf, build_png_zip
from iqp.scoring import calculate_score, classification
from iqp.services import (
    PUNCH_FIELDS,
    STATUS_OPTIONS,
    audit,
    current_classification_ranges,
    current_score_rule,
    delete_record,
    employees_for_date,
    import_employees,
    list_employees,
    metrics,
    punch_inconsistencies,
    query_records,
    ranking,
    record_map_for_date,
    records_frame,
    recurrence,
    save_daily_records,
    upsert_employee,
)


WEEKDAYS = {0: "Seg", 1: "Ter", 2: "Qua", 3: "Qui", 4: "Sex", 5: "Sáb", 6: "Dom"}
STATUS_LABELS = {
    "regular": "Regular", "inconsistente": "Inconsistente", "justificado": "Justificado",
    "falta": "Falta", "folga": "Folga", "ferias": "Férias", "afastamento": "Afastamento",
}


@st.cache_data(ttl=180, max_entries=64, show_spinner=False)
def cached_records_frame(
    start: date,
    end: date,
    employee_ids: tuple[int, ...] = (),
    roles: tuple[str, ...] = (),
    departments: tuple[str, ...] = (),
    statuses: tuple[str, ...] = (),
) -> pd.DataFrame:
    """Cache curto para leituras; gravações invalidam explicitamente este cache."""
    cached_session = get_session()
    try:
        records = query_records(
            cached_session,
            start,
            end,
            list(employee_ids),
            list(roles),
            list(departments),
            list(statuses),
        )
        return records_frame(records)
    finally:
        cached_session.close()


@st.cache_data(ttl=180, max_entries=31, show_spinner=False)
def cached_daily_context(on_date: date) -> dict:
    """Carrega a grade diária inteira em uma ida ao pool e a reutiliza nos cliques."""
    cached_session = get_session()
    try:
        employees = employees_for_date(cached_session, on_date)
        existing = record_map_for_date(cached_session, on_date)
        rule = current_score_rule(cached_session, on_date)
        return {
            "employees": [
                {
                    "id": employee.id,
                    "name": employee.name,
                    "registration": employee.registration,
                    "expected_lunch_minutes": employee.expected_lunch_minutes,
                }
                for employee in employees
            ],
            "records": {
                employee_id: {
                    "punch_entry": record.punch_entry,
                    "punch_lunch_out": record.punch_lunch_out,
                    "punch_lunch_in": record.punch_lunch_in,
                    "punch_exit": record.punch_exit,
                    "lunch_minutes": record.lunch_minutes,
                    "status": record.status,
                    "justification": record.justification,
                    "justification_approved": record.justification_approved,
                    "notes": record.notes,
                }
                for employee_id, record in existing.items()
            },
            "base_scores": rule.base_scores,
            "lunch_penalties": rule.lunch_penalties,
        }
    finally:
        cached_session.close()


@st.cache_data(ttl=900, max_entries=12, show_spinner=False)
def cached_pdf(frame, ranges, company_name, start, end, logo):
    return build_pdf(frame, ranges, company_name, start, end, logo)


@st.cache_data(ttl=900, max_entries=12, show_spinner=False)
def cached_excel(frame, ranges):
    return build_excel(frame, ranges)


@st.cache_data(ttl=900, max_entries=12, show_spinner=False)
def cached_png(frame, ranges, company_name, period):
    return build_png_zip(frame, ranges, company_name, period)


def invalidate_data_cache():
    """Chamado somente depois de uma alteração persistida."""
    cached_records_frame.clear()
    cached_daily_context.clear()
    cached_pdf.clear()
    cached_excel.clear()
    cached_png.clear()


def inject_css():
    st.markdown("""
    <style>
    :root { --iqp-green:#08783e; --iqp-red:#ff4b4b; --iqp-blue:#4c8df6; --iqp-border:#e5e7eb; }
    .stApp { background:#ffffff; color:#161616; }
    [data-testid="stSidebar"] { background:#fbfbfb; border-right:1px solid var(--iqp-border); }
    [data-testid="stSidebar"] > div:first-child { padding-top:1.15rem; }
    [data-testid="stSidebar"] [data-testid="stRadio"] label {
        padding:.58rem .65rem; border-radius:8px; margin:.08rem 0; font-size:.94rem;
    }
    [data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked) { background:#f3f4f6; font-weight:600; }
    [data-testid="stMetric"] { background:white; border:1px solid var(--iqp-border); border-radius:12px; padding:14px 16px; }
    div[data-testid="stVerticalBlockBorderWrapper"] { border-color:var(--iqp-border)!important; border-radius:14px!important; }
    .iqp-brand { display:flex; gap:11px; align-items:center; padding:2px 2px 15px; border-bottom:1px solid #ddd; margin-bottom:12px; }
    .iqp-logo { width:22px; height:22px; border:2px solid #151515; border-radius:50%; display:grid; place-items:center; font-size:12px; }
    .iqp-brand strong { font-size:17px; display:block; } .iqp-brand small { color:#666; }
    .iqp-db { color:#6b6b6b; font-size:12px; border-top:1px solid #ddd; padding-top:18px; margin-top:22px; }
    .iqp-pill { display:inline-block; background:#f1f2f4; border-radius:999px; padding:3px 9px; font-size:11px; }
    .regular { color:var(--iqp-green); } .inconsistent { color:var(--iqp-red); }
    h1 { font-size:1.75rem!important; letter-spacing:-.02em; } h2 { font-size:1.25rem!important; }
    .block-container { max-width:1440px; padding-top:1.6rem; padding-bottom:3rem; }
    button[kind="primary"] { background:var(--iqp-green)!important; border-color:var(--iqp-green)!important; }
    </style>
    """, unsafe_allow_html=True)


def sidebar(user: User) -> str:
    with st.sidebar:
        st.markdown("""
        <div class="iqp-brand"><span class="iqp-logo">◔</span><div><strong>IQP</strong><small>Indicador de Qualidade de Ponto</small></div></div>
        """, unsafe_allow_html=True)
        labels = [
            "▦  Dashboard", "▣  Lançamento diário", "♙  Colaboradores", "↗  Análise individual",
            "◴  Histórico", "▤  Gerador de relatórios", "⚙  Configurações",
        ]
        choice = st.radio("Navegação", labels, label_visibility="collapsed")
        st.markdown(f'<div class="iqp-db">▱ &nbsp; Neon PostgreSQL<br><small>{user.username} · {user.profile}</small></div>', unsafe_allow_html=True)
        if st.button("Sair", use_container_width=True):
            st.session_state.pop("user_id", None)
            st.rerun()
    return choice.split("  ", 1)[-1]


def admin_required(user: User) -> bool:
    if user.profile != "administrador":
        st.warning("Seu perfil é somente de visualização.")
        return False
    return True


def period_filters(session, key: str = "global"):
    today = date.today()
    c1, c2, c3, c4, c5 = st.columns([1.1, 1.1, 2, 1.5, 1.5])
    start = c1.date_input("De", today.replace(day=1), key=f"{key}_start")
    end = c2.date_input("Até", today, key=f"{key}_end")
    employees = list_employees(session)
    selected_names = c3.multiselect("Colaboradores", [e.name for e in employees], key=f"{key}_employees")
    selected_ids = [e.id for e in employees if e.name in selected_names]
    departments = sorted({e.department for e in employees if e.department})
    selected_departments = c4.multiselect("Setores", departments, key=f"{key}_departments")
    roles = sorted({e.role for e in employees if e.role})
    selected_roles = c5.multiselect("Cargos", roles, key=f"{key}_roles")
    if start > end:
        st.error("A data inicial deve ser anterior à data final.")
        st.stop()
    return start, end, selected_ids, selected_departments, selected_roles


def _pct(value):
    return "—" if value is None else f"{value:.1f}%".replace(".", ",")


def dashboard_page(session):
    st.title("Dashboard")
    st.caption("Visão gerencial baseada exclusivamente nos lançamentos confirmados.")
    start, end, employee_ids, departments, roles = period_filters(session, "dash")
    period_days = (end - start).days + 1
    previous_end = start - timedelta(days=1)
    previous_start = previous_end - timedelta(days=period_days - 1)
    combined = cached_records_frame(
        previous_start, end, tuple(employee_ids), tuple(roles), tuple(departments)
    )
    if combined.empty:
        frame = combined.copy()
        previous_frame = combined.copy()
    else:
        record_dates = pd.to_datetime(combined["data"]).dt.date
        frame = combined.loc[(record_dates >= start) & (record_dates <= end)].copy()
        previous_frame = combined.loc[(record_dates >= previous_start) & (record_dates <= previous_end)].copy()
    m = metrics(frame)
    previous = metrics(previous_frame)
    ranges = current_classification_ranges(session, end)
    with st.container(border=True):
        st.subheader("Indicadores do período")
        cols = st.columns(4)
        cols[0].metric("Colaboradores avaliados", m["employees"])
        cols[1].metric("Pontuação acumulada", m["score"], delta=m["score"] - previous["score"] if previous["employees"] else None, help="Variação sobre o período anterior de mesma duração")
        cols[2].metric("Média diária", f"{m['avg_score']:.2f}".replace(".", ","), delta=f"{m['avg_score'] - previous['avg_score']:.2f}" if previous["employees"] else None)
        regularity_delta = (m["punch_regularity"] - previous["punch_regularity"]) if m["punch_regularity"] is not None and previous["punch_regularity"] is not None else None
        cols[3].metric("Regularidade das batidas", _pct(m["punch_regularity"]), delta=None if regularity_delta is None else f"{regularity_delta:.1f} p.p.")
        cols = st.columns(4)
        cols[0].metric("Dias totalmente regulares", _pct(m["fully_regular"]))
        cols[1].metric("Conformidade do almoço", _pct(m["lunch_compliance"]))
        cols[2].metric("Inconsistências", m["inconsistencies"])
        cols[3].metric("Batidas ausentes", m["missing_punches"])
        cols = st.columns(4)
        cols[0].metric("Dias sem nenhuma batida", m["zero_punch_days"])
        cols[1].metric("Almoços reduzidos", m["short_lunches"])
        cols[2].metric("Minutos abaixo do previsto", m["minutes_below"])
        cols[3].metric("Média do almoço", "—" if m["avg_lunch"] is None else f"{m['avg_lunch']:.0f} min")

    if frame.empty:
        st.info("Nenhum lançamento confirmado no período selecionado.")
        return
    c1, c2 = st.columns(2)
    inc = punch_inconsistencies(frame)
    with c1, st.container(border=True):
        st.subheader("Inconsistências por tipo")
        fig = px.bar(inc, x="Total", y="Tipo", orientation="h", color_discrete_sequence=["#7197c3"])
        fig.update_layout(height=310, margin=dict(l=0, r=10, t=10, b=0), yaxis={"categoryorder": "total ascending"})
        st.plotly_chart(fig, use_container_width=True)
    with c2, st.container(border=True):
        st.subheader("Inconsistências por dia da semana")
        weekdays = frame.copy()
        weekdays["Dia"] = pd.to_datetime(weekdays["data"]).dt.day_name().map({
            "Monday": "Segunda", "Tuesday": "Terça", "Wednesday": "Quarta", "Thursday": "Quinta",
            "Friday": "Sexta", "Saturday": "Sábado", "Sunday": "Domingo",
        })
        weekdays = weekdays.groupby("Dia", as_index=False)["batidas_ausentes"].sum()
        fig = px.bar(weekdays, x="Dia", y="batidas_ausentes", color_discrete_sequence=["#d8a33e"])
        fig.update_layout(height=310, margin=dict(l=0, r=10, t=10, b=0), yaxis_title="Ausências", xaxis_title="")
        st.plotly_chart(fig, use_container_width=True)
    with st.container(border=True):
        st.subheader("Evolução da regularidade")
        granularity = st.segmented_control("Agrupar", ["Diário", "Semanal", "Mensal", "Anual"], default="Mensal")
        evo = frame[frame["avaliado"] == True].copy()  # noqa: E712
        evo["data"] = pd.to_datetime(evo["data"])
        freq = {"Diário": "D", "Semanal": "W", "Mensal": "ME", "Anual": "YE"}[granularity]
        evo = evo.set_index("data").resample(freq).agg(corretas=("batidas_corretas", "sum"), dias=("colaborador_id", "count"))
        evo["Regularidade"] = evo["corretas"] / (evo["dias"] * 4) * 100
        fig = px.line(evo.reset_index(), x="data", y="Regularidade", markers=True, color_discrete_sequence=["#4c8df6"])
        fig.update_yaxes(range=[0, 100], ticksuffix="%")
        fig.update_layout(height=380, margin=dict(l=0, r=10, t=10, b=0), xaxis_title="", hovermode="x unified")
        st.plotly_chart(fig, use_container_width=True)
    c1, c2 = st.columns([1.6, 1])
    with c1, st.container(border=True):
        st.subheader("Ranking de regularidade")
        rank = ranking(frame, ranges)
        if not rank.empty:
            shown = rank[["Colaborador", "Dias", "Pontos", "Regularidade", "Classificação"]].copy()
            shown["Regularidade"] = shown["Regularidade"].map(_pct)
            st.dataframe(shown, hide_index=True, use_container_width=True)
    with c2, st.container(border=True):
        st.subheader("Reincidências")
        recurrent = recurrence(frame)
        st.dataframe(recurrent, hide_index=True, use_container_width=True) if not recurrent.empty else st.caption("Nenhuma reincidência (3+ ocorrências).")
        st.subheader("Comparativo por categoria")
        cat = frame[frame["avaliado"] == True].groupby("categoria", as_index=False).agg(Corretas=("batidas_corretas", "sum"), Dias=("data", "count"))  # noqa: E712
        cat["Regularidade"] = cat["Corretas"] / (cat["Dias"] * 4) * 100
        st.dataframe(cat[["categoria", "Regularidade"]], hide_index=True, use_container_width=True)


def daily_page(session, user: User):
    st.title("Lançamento diário")
    st.caption("Marque somente as batidas conferidas. Dias não salvos permanecem pendentes.")
    selected_date = st.date_input("Data do controle", date.today(), format="DD/MM/YYYY")
    context = cached_daily_context(selected_date)
    employees = context["employees"]
    existing = context["records"]
    if not employees:
        st.info("Nenhum colaborador ativo está previsto para trabalhar nesta data.")
        return
    state_key = f"daily_regular_{selected_date.isoformat()}"
    nonce_key = f"daily_nonce_{selected_date.isoformat()}"
    mark_all = st.button("✓ Marcar todos como regulares", disabled=user.profile != "administrador")
    if mark_all:
        st.session_state[state_key] = True
        st.session_state[nonce_key] = st.session_state.get(nonce_key, 0) + 1
    rows = []
    for e in employees:
        r = existing.get(e["id"])
        mark = bool(st.session_state.get(state_key)) and not r
        rows.append({
            "employee_id": e["id"], "Colaborador": e["name"], "Confirmar": bool(r) or mark,
            "Matrícula": e["registration"],
            "Entrada": r["punch_entry"] if r else mark, "Almoço": r["punch_lunch_out"] if r else mark,
            "Retorno": r["punch_lunch_in"] if r else mark, "Saída": r["punch_exit"] if r else mark,
            "Almoço (min)": r["lunch_minutes"] if r else (e["expected_lunch_minutes"] if mark else None),
            "Situação": r["status"] if r else ("regular" if mark else "inconsistente"),
            "Justificativa": r["justification"] if r else "", "Aprovada": r["justification_approved"] if r else False,
            "Observações": r["notes"] if r else "",
        })
    source = pd.DataFrame(rows)
    with st.container(border=True):
        st.subheader("Controle diário de ponto")
        st.caption(f"{selected_date:%d/%m/%Y} · {len(employees)} colaboradores previstos")
        st.info("Marque as batidas normalmente: a linha será incluída automaticamente. Use **Incluir** manualmente apenas para salvar falta ou nenhuma batida.")
        edited = st.data_editor(
            source,
            hide_index=True,
            use_container_width=True,
            disabled=["employee_id", "Colaborador", "Matrícula"] if user.profile == "administrador" else list(source.columns),
            column_config={
                "employee_id": None,
                "Entrada": st.column_config.CheckboxColumn("Entrada"),
                "Almoço": st.column_config.CheckboxColumn("Almoço"),
                "Retorno": st.column_config.CheckboxColumn("Retorno"),
                "Saída": st.column_config.CheckboxColumn("Saída"),
                "Almoço (min)": st.column_config.NumberColumn("Almoço (min)", min_value=0, max_value=1440, step=1),
                "Situação": st.column_config.SelectboxColumn("Situação", options=STATUS_OPTIONS),
                "Aprovada": st.column_config.CheckboxColumn("Justif. aprovada"),
                "Confirmar": st.column_config.CheckboxColumn("Incluir", help="Inclui manualmente a linha no salvamento"),
            },
            key=f"daily_editor_{selected_date}_{st.session_state.get(nonce_key, 0)}",
        )
        # Qualquer preenchimento feito pelo usuário inclui automaticamente a linha.
        started = edited[["Entrada", "Almoço", "Retorno", "Saída"]].fillna(False).astype(bool).any(axis=1)
        started |= edited["Almoço (min)"].notna()
        started |= edited["Situação"].fillna("inconsistente").ne("inconsistente")
        started |= edited["Justificativa"].fillna("").astype(str).str.strip().ne("")
        started |= edited["Observações"].fillna("").astype(str).str.strip().ne("")
        started |= edited["Aprovada"].fillna(False).astype(bool)
        edited["Confirmar"] = edited["Confirmar"].fillna(False).astype(bool) | started
        preview = []
        employee_index = {employee["id"]: employee for employee in employees}
        for _, row in edited.iterrows():
            employee = employee_index[int(row["employee_id"])]
            result = calculate_score(
                [row["Entrada"], row["Almoço"], row["Retorno"], row["Saída"]],
                None if pd.isna(row["Almoço (min)"]) else int(row["Almoço (min)"]),
                employee["expected_lunch_minutes"], row["Situação"], bool(row["Aprovada"]),
                context["base_scores"], context["lunch_penalties"],
            )
            preview.append(result.final_score if row["Confirmar"] else None)
        edited["Pontos calculados"] = preview
        st.caption("Prévia da pontuação — atualizada conforme as marcações acima")
        points_preview = edited.loc[edited["Confirmar"] == True, ["Colaborador", "Pontos calculados"]]  # noqa: E712
        if not points_preview.empty:
            st.dataframe(points_preview, hide_index=True, use_container_width=True, height=min(210, 38 + len(points_preview) * 35))
        a, b, c = st.columns(3)
        confirmed = edited[edited["Confirmar"] == True]  # noqa: E712
        a.metric("Confirmados", len(confirmed))
        b.metric("Com inconsistências", int(((confirmed[["Entrada", "Almoço", "Retorno", "Saída"]].sum(axis=1) < 4)).sum()) if len(confirmed) else 0)
        c.metric("Batidas ausentes", int((4 - confirmed[["Entrada", "Almoço", "Retorno", "Saída"]].sum(axis=1)).sum()) if len(confirmed) else 0)
        if st.button("Salvar lançamentos confirmados", type="primary", use_container_width=True, disabled=user.profile != "administrador"):
            payload = []
            for _, row in confirmed.iterrows():
                payload.append({
                    "employee_id": row["employee_id"], "punch_entry": row["Entrada"], "punch_lunch_out": row["Almoço"],
                    "punch_lunch_in": row["Retorno"], "punch_exit": row["Saída"], "lunch_minutes": row["Almoço (min)"],
                    "status": row["Situação"], "justification": row["Justificativa"], "justification_approved": row["Aprovada"],
                    "notes": row["Observações"],
                })
            if not payload:
                st.warning("Marque uma batida ou selecione Incluir em pelo menos uma linha.")
            else:
                count = save_daily_records(session, selected_date, payload, user.id)
                invalidate_data_cache()
                st.session_state.pop(state_key, None)
                st.session_state[nonce_key] = st.session_state.get(nonce_key, 0) + 1
                st.success(f"{count} lançamentos salvos com sucesso.")
                st.rerun()


def employees_page(session, user: User):
    st.title("Colaboradores")
    st.caption("Cadastro, jornada, situação e importação por Excel.")
    employees = list_employees(session)
    tabs = st.tabs(["Lista", "Cadastrar / editar", "Importar Excel"])
    with tabs[0]:
        if not employees:
            st.info("Nenhum colaborador cadastrado.")
        else:
            data = pd.DataFrame([{
                "ID": e.id, "Nome": e.name, "Matrícula": e.registration, "Cargo": e.role, "Setor": e.department,
                "Categoria": e.category, "Ativo": e.active, "Jornada": e.work_schedule,
                "Intervalo": e.expected_lunch_minutes, "Dias": ", ".join(WEEKDAYS.get(d, str(d)) for d in e.workdays or []),
            } for e in employees])
            st.dataframe(data, hide_index=True, use_container_width=True)
    with tabs[1]:
        selected = st.selectbox("Colaborador para editar", [None] + employees, format_func=lambda e: "Novo colaborador" if e is None else f"{e.name} · {e.registration}")
        with st.form("employee_form", clear_on_submit=selected is None):
            c1, c2 = st.columns(2)
            name = c1.text_input("Nome *", value=selected.name if selected else "")
            registration = c2.text_input("Matrícula *", value=selected.registration if selected else "")
            role = c1.text_input("Cargo", value=selected.role if selected else "")
            department = c2.text_input("Setor", value=selected.department if selected else "")
            category = c1.selectbox("Categoria", ["motorista", "ajudante", "outros"], index=["motorista", "ajudante", "outros"].index(selected.category) if selected and selected.category in ["motorista", "ajudante", "outros"] else 2)
            active = c2.toggle("Ativo", value=selected.active if selected else True)
            schedule = c1.text_input("Jornada", value=selected.work_schedule if selected else "08:00–18:00")
            lunch = c2.number_input("Intervalo previsto (min)", min_value=1, max_value=300, value=selected.expected_lunch_minutes if selected else 60)
            workdays = st.multiselect("Dias de trabalho", list(WEEKDAYS), default=selected.workdays if selected else [0, 1, 2, 3, 4], format_func=lambda d: WEEKDAYS[d])
            submitted = st.form_submit_button("Salvar colaborador", type="primary", disabled=user.profile != "administrador")
        if submitted:
            if not name.strip() or not registration.strip():
                st.error("Preencha nome e matrícula.")
            else:
                upsert_employee(session, {
                    "name": name.strip(), "registration": registration.strip(), "role": role.strip(), "department": department.strip(),
                    "category": category, "active": active, "workdays": workdays, "expected_lunch_minutes": lunch, "work_schedule": schedule,
                }, user.id, selected.id if selected else None)
                invalidate_data_cache()
                st.success("Colaborador salvo."); st.rerun()
        if selected and admin_required(user):
            count = session.scalar(select(func.count(DailyRecord.id)).where(DailyRecord.employee_id == selected.id)) or 0
            if count:
                st.caption("Exclusão bloqueada porque há lançamentos. Use a situação inativa para preservar o histórico.")
            elif st.button("Excluir colaborador sem histórico", type="secondary"):
                audit(session, user.id, "excluir", "colaborador", selected.id)
                session.delete(selected); session.commit(); invalidate_data_cache(); st.success("Colaborador excluído."); st.rerun()
    with tabs[2]:
        st.caption("Colunas obrigatórias: nome, matricula. Opcionais: cargo, setor, categoria, intervalo_minutos, jornada.")
        file = st.file_uploader("Planilha XLSX", type=["xlsx"], disabled=user.profile != "administrador")
        if file and st.button("Importar colaboradores", type="primary"):
            count, errors = import_employees(session, pd.read_excel(file), user.id)
            invalidate_data_cache()
            st.success(f"{count} colaboradores importados/atualizados.")
            if errors: st.warning("\n".join(errors))


def individual_page(session):
    st.title("Análise individual")
    employees = list_employees(session)
    if not employees:
        st.info("Cadastre colaboradores para iniciar."); return
    employee = st.selectbox("Colaborador", employees, format_func=lambda e: f"{e.name} · {e.registration}")
    today = date.today(); c1, c2 = st.columns(2)
    start = c1.date_input("De", today - timedelta(days=180), key="ind_start")
    end = c2.date_input("Até", today, key="ind_end")
    frame = cached_records_frame(start, end, (employee.id,))
    if frame.empty:
        st.info("Sem lançamentos no período."); return
    m = metrics(frame); ranges = current_classification_ranges(session, end)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Pontos acumulados", m["score"]); c2.metric("Média diária", f"{m['avg_score']:.2f}".replace(".", ","))
    c3.metric("Regularidade", _pct(m["punch_regularity"])); c4.metric("Classificação", classification(m["punch_regularity"], ranges))
    # Sequência atual de dias completamente regulares.
    streak = 0
    for _, row in frame.sort_values("data", ascending=False).iterrows():
        if row["batidas_corretas"] == 4 and row["avaliado"]: streak += 1
        else: break
    st.metric("Sequência de dias regulares", streak)
    c1, c2 = st.columns(2)
    with c1, st.container(border=True):
        monthly = frame.copy(); monthly["Mês"] = pd.to_datetime(monthly["data"]).dt.to_period("M").astype(str)
        monthly = monthly.groupby("Mês", as_index=False).agg(Corretas=("batidas_corretas", "sum"), Dias=("data", "count"))
        monthly["Regularidade"] = monthly["Corretas"] / (monthly["Dias"] * 4) * 100
        st.plotly_chart(px.line(monthly, x="Mês", y="Regularidade", markers=True, title="Evolução mensal", color_discrete_sequence=["#4c8df6"]), use_container_width=True)
    with c2, st.container(border=True):
        inc = punch_inconsistencies(frame)
        st.plotly_chart(px.bar(inc, x="Tipo", y="Total", title="Inconsistências mais frequentes", color_discrete_sequence=["#ff6b6b"]), use_container_width=True)
    st.subheader("Calendário de ocorrências")
    calendar = frame[["data", "situacao", "pontos", "batidas_ausentes", "justificativa"]].copy()
    calendar["data"] = pd.to_datetime(calendar["data"]).dt.strftime("%d/%m/%Y")
    st.dataframe(calendar, hide_index=True, use_container_width=True)
    if employee.department:
        department_frame = cached_records_frame(start, end, departments=(employee.department,))
        dm = metrics(department_frame)
        st.caption(f"Média do setor {employee.department}: {_pct(dm['punch_regularity'])} de regularidade.")


def history_page(session, user: User):
    st.title("Histórico")
    start, end, employee_ids, departments, roles = period_filters(session, "hist")
    status = st.multiselect("Situações", STATUS_OPTIONS, format_func=lambda s: STATUS_LABELS[s])
    only_inconsistent = st.checkbox("Somente registros com batidas ausentes")
    records = query_records(session, start, end, employee_ids, roles=roles, departments=departments, statuses=status)
    if only_inconsistent:
        records = [r for r in records if r.missing_punches > 0]
    frame = records_frame(records)
    if frame.empty:
        st.info("Nenhum lançamento encontrado."); return
    shown = frame.rename(columns={"data": "Data", "colaborador": "Colaborador", "situacao": "Situação", "pontos": "Pontos", "batidas_ausentes": "Ausentes", "observacoes": "Observações"})
    st.dataframe(shown[["id", "Data", "Colaborador", "Situação", "Ausentes", "Pontos", "Observações"]], hide_index=True, use_container_width=True)
    if admin_required(user):
        options = {f"#{r.id} · {r.record_date:%d/%m/%Y} · {r.employee.name}": r for r in records}
        selected_label = st.selectbox("Editar ou excluir lançamento", list(options))
        r = options[selected_label]
        with st.form("history_edit"):
            checks = st.columns(4)
            entry = checks[0].checkbox("Entrada", r.punch_entry); lunch_out = checks[1].checkbox("Almoço", r.punch_lunch_out)
            lunch_in = checks[2].checkbox("Retorno", r.punch_lunch_in); exit_ = checks[3].checkbox("Saída", r.punch_exit)
            c1, c2 = st.columns(2)
            lunch = c1.number_input("Almoço (min)", min_value=0, value=int(r.lunch_minutes or 0))
            situation = c2.selectbox("Situação", STATUS_OPTIONS, index=STATUS_OPTIONS.index(r.status))
            justification = st.text_area("Justificativa", r.justification); approved = st.checkbox("Justificativa aprovada", r.justification_approved)
            notes = st.text_area("Observações", r.notes)
            save = st.form_submit_button("Salvar alterações", type="primary")
        if save:
            save_daily_records(session, r.record_date, [{
                "employee_id": r.employee_id, "punch_entry": entry, "punch_lunch_out": lunch_out, "punch_lunch_in": lunch_in,
                "punch_exit": exit_, "lunch_minutes": lunch, "status": situation, "justification": justification,
                "justification_approved": approved, "notes": notes,
            }], user.id); invalidate_data_cache(); st.success("Lançamento atualizado."); st.rerun()
        if st.button("Excluir lançamento", type="secondary"):
            delete_record(session, r.id, user.id); invalidate_data_cache(); st.success("Lançamento excluído e registrado na auditoria."); st.rerun()


def reports_page(session):
    st.title("Gerador de relatórios")
    st.caption("Visualize os dados antes de exportar em PDF, PNG de 300 DPI ou Excel.")
    report_type = st.selectbox("Tipo", ["Geral da empresa", "Individual", "Por cargo", "Por setor", "Período personalizado", "Comparativo mensal"])
    start, end, employee_ids, departments, filter_roles = period_filters(session, "report")
    employees = list_employees(session)
    roles = filter_roles
    if report_type == "Individual":
        chosen = st.selectbox("Colaborador do relatório", employees, format_func=lambda e: e.name)
        employee_ids = [chosen.id]
    elif report_type == "Por cargo":
        roles = st.multiselect("Cargos", sorted({e.role for e in employees if e.role}))
    elif report_type == "Por setor" and not departments:
        departments = st.multiselect("Setores do relatório", sorted({e.department for e in employees if e.department}), key="report_extra_dept")
    frame = cached_records_frame(start, end, tuple(employee_ids), tuple(roles), tuple(departments))
    ranges = current_classification_ranges(session, end)
    settings = session.get(CompanySettings, 1)
    st.subheader("Pré-visualização")
    if frame.empty:
        st.info("Sem dados válidos para gerar o relatório."); return
    m = metrics(frame); cols = st.columns(4)
    cols[0].metric("Colaboradores", m["employees"]); cols[1].metric("Pontos", m["score"])
    cols[2].metric("Regularidade", _pct(m["punch_regularity"])); cols[3].metric("Inconsistências", m["inconsistencies"])
    st.write(automatic_analysis(frame, ranges))
    rank = ranking(frame, ranges)
    st.dataframe(rank, hide_index=True, use_container_width=True)
    frame_digest = pd.util.hash_pandas_object(frame, index=True).values.tobytes()
    signature_source = f"{report_type}|{start}|{end}|{settings.company_name}".encode() + frame_digest
    signature = hashlib.sha256(signature_source).hexdigest()
    if st.button("Preparar arquivos para download", type="primary", use_container_width=True):
        st.session_state.report_ready_signature = signature
    if st.session_state.get("report_ready_signature") == signature:
        with st.spinner("Gerando arquivos somente na primeira vez..."):
            pdf = cached_pdf(frame, ranges, settings.company_name, start, end, settings.logo)
            excel = cached_excel(frame, ranges)
            png = cached_png(frame, ranges, settings.company_name, f"{start:%d/%m/%Y} a {end:%d/%m/%Y}")
        c1, c2, c3 = st.columns(3)
        c1.download_button("Baixar PDF", pdf, f"IQP_{start}_{end}.pdf", "application/pdf", use_container_width=True)
        c2.download_button("Baixar Excel", excel, f"IQP_{start}_{end}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
        png_is_zip = png[:2] == b"PK"
        c3.download_button("Baixar PNG" + ("s (ZIP)" if png_is_zip else ""), png, f"IQP_{start}_{end}.{'zip' if png_is_zip else 'png'}", "application/zip" if png_is_zip else "image/png", use_container_width=True)


def settings_page(session, user: User):
    st.title("Configurações")
    if not admin_required(user): return
    settings = session.get(CompanySettings, 1)
    tabs = st.tabs(["Empresa", "Pontuação", "Classificação", "Usuários", "Backup e auditoria"])
    with tabs[0]:
        with st.form("company_settings"):
            name = st.text_input("Nome da empresa", settings.company_name)
            c1, c2 = st.columns(2)
            schedule = c1.text_input("Jornada padrão", settings.default_schedule)
            lunch = c2.number_input("Intervalo padrão (min)", 1, 300, settings.default_lunch_minutes)
            logo = st.file_uploader("Logotipo", type=["png", "jpg", "jpeg"])
            submitted = st.form_submit_button("Salvar empresa", type="primary")
        if submitted:
            settings.company_name = name.strip(); settings.default_schedule = schedule; settings.default_lunch_minutes = lunch
            if logo: settings.logo = logo.getvalue(); settings.logo_mime = logo.type
            audit(session, user.id, "editar", "configuracao_empresa", 1); session.commit(); invalidate_data_cache(); st.success("Configurações salvas.")
    with tabs[1]:
        rule = current_score_rule(session, date.today())
        st.caption(f"Regra vigente desde {rule.effective_from:%d/%m/%Y}. Nova vigência preserva o histórico já calculado.")
        with st.form("score_rule"):
            effective = st.date_input("Nova vigência", date.today())
            st.markdown("**Pontuação por quantidade de batidas corretas**")
            cols = st.columns(5); bases = {}
            for i, correct in enumerate([4, 3, 2, 1, 0]):
                bases[str(correct)] = cols[i].number_input(f"{correct} corretas", value=int(rule.base_scores.get(str(correct), 0)), key=f"base_{correct}")
            st.markdown("**Penalidade do intervalo — percentual do tempo previsto**")
            labels = [("100", "100%+"), ("83", "83–99%"), ("50", "50–82%"), ("25", "25–49%"), ("1", "1–24%"), ("0", "0%")]
            cols = st.columns(6); penalties = {}
            for i, (key, label) in enumerate(labels):
                penalties[key] = cols[i].number_input(label, value=int(rule.lunch_penalties.get(key, 0)), key=f"pen_{key}")
            submit = st.form_submit_button("Criar nova regra", type="primary")
        if submit:
            existing = session.scalar(select(ScoreRule).where(ScoreRule.effective_from == effective))
            if existing: existing.base_scores = bases; existing.lunch_penalties = penalties
            else: session.add(ScoreRule(effective_from=effective, base_scores=bases, lunch_penalties=penalties))
            audit(session, user.id, "criar", "regra_pontuacao", str(effective)); session.commit(); st.success("Regra salva.")
            invalidate_data_cache()
    with tabs[2]:
        ranges = current_classification_ranges(session)
        with st.form("class_rules"):
            effective = st.date_input("Vigência da classificação", date.today(), key="class_date")
            c1, c2, c3 = st.columns(3)
            excellent = c1.number_input("Excelente a partir de (%)", 0.0, 100.0, float(ranges["excelente"]))
            good = c2.number_input("Bom a partir de (%)", 0.0, 100.0, float(ranges["bom"]))
            attention = c3.number_input("Atenção a partir de (%)", 0.0, 100.0, float(ranges["atencao"]))
            submit = st.form_submit_button("Salvar faixas", type="primary")
        if submit:
            if not excellent > good > attention:
                st.error("Use limites decrescentes: Excelente > Bom > Atenção.")
            else:
                existing = session.scalar(select(ClassificationRule).where(ClassificationRule.effective_from == effective))
                data = {"excelente": excellent, "bom": good, "atencao": attention}
                if existing: existing.ranges = data
                else: session.add(ClassificationRule(effective_from=effective, ranges=data))
                audit(session, user.id, "criar", "regra_classificacao", str(effective)); session.commit(); st.success("Faixas salvas.")
                invalidate_data_cache()
    with tabs[3]:
        users = list(session.scalars(select(User).order_by(User.username)))
        st.dataframe(pd.DataFrame([{"Usuário": u.username, "Perfil": u.profile, "Ativo": u.active} for u in users]), hide_index=True, use_container_width=True)
        with st.form("new_user"):
            c1, c2, c3 = st.columns(3)
            username = c1.text_input("Novo usuário"); password = c2.text_input("Senha", type="password")
            profile = c3.selectbox("Perfil", ["visualizador", "administrador"])
            submit = st.form_submit_button("Criar usuário", type="primary")
        if submit:
            try: create_user(session, username, password, profile); st.success("Usuário criado."); st.rerun()
            except ValueError as exc: st.error(str(exc))
    with tabs[4]:
        if st.button("Preparar backup XLSX"):
            st.session_state.backup_ready = True
        if st.session_state.get("backup_ready"):
            all_records = cached_records_frame(date(2000, 1, 1), date.today() + timedelta(days=3650))
            backup = cached_excel(all_records, current_classification_ranges(session))
            st.download_button("Exportar backup XLSX", backup, f"backup_iqp_{date.today()}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        logs = session.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(500)).all()
        log_frame = pd.DataFrame([{"Data": l.created_at, "Usuário ID": l.user_id, "Ação": l.action, "Entidade": l.entity, "ID": l.entity_id, "Detalhes": l.details} for l in logs])
        st.subheader("Auditoria — últimos 500 eventos"); st.dataframe(log_frame, hide_index=True, use_container_width=True)

