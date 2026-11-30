from __future__ import annotations

import streamlit as st

from iqp.auth import authenticate, create_user, user_count
from iqp.database import database_url, get_session, initialize_database
from iqp.models import User
from iqp.services import ensure_defaults
from iqp.ui import (
    daily_page,
    dashboard_page,
    employees_page,
    history_page,
    individual_page,
    inject_css,
    reports_page,
    settings_page,
    sidebar,
)


st.set_page_config(
    page_title="IQP — Indicador de Qualidade de Ponto",
    page_icon="◔",
    layout="wide",
    initial_sidebar_state="expanded",
)
inject_css()


def connection_screen():
    st.title("IQP")
    st.subheader("Conecte o banco Neon PostgreSQL")
    st.info("Configure `DATABASE_URL` no arquivo `.env` ou em `.streamlit/secrets.toml` e reinicie o aplicativo.")
    st.code('DATABASE_URL="postgresql+psycopg://usuario:senha@host.neon.tech/neondb?sslmode=require"', language="toml")
    st.caption("O IQP não cria banco local e nunca exibe a credencial configurada.")
    st.stop()


if not database_url():
    connection_screen()

try:
    initialize_database()
    session = get_session()
    ensure_defaults(session)
except Exception as exc:
    st.error("Não foi possível conectar ao Neon PostgreSQL.")
    st.caption("Confira a DATABASE_URL, o acesso de rede e o parâmetro sslmode=require.")
    with st.expander("Detalhes técnicos"):
        st.code(str(exc))
    st.stop()


if user_count(session) == 0:
    st.title("Primeiro acesso")
    st.write("Crie o administrador inicial. A senha será armazenada somente como hash bcrypt.")
    with st.form("bootstrap_admin"):
        username = st.text_input("Usuário administrador")
        password = st.text_input("Senha", type="password", help="Mínimo de 8 caracteres")
        confirmation = st.text_input("Confirme a senha", type="password")
        submit = st.form_submit_button("Criar administrador", type="primary")
    if submit:
        if password != confirmation:
            st.error("As senhas não coincidem.")
        else:
            try:
                user = create_user(session, username, password, "administrador")
                st.session_state.user_id = user.id
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    st.stop()


user = session.get(User, st.session_state.get("user_id")) if st.session_state.get("user_id") else None
if not user or not user.active:
    st.title("IQP")
    st.caption("Indicador de Qualidade de Ponto")
    with st.form("login"):
        username = st.text_input("Usuário")
        password = st.text_input("Senha", type="password")
        submit = st.form_submit_button("Entrar", type="primary", use_container_width=True)
    if submit:
        user = authenticate(session, username, password)
        if user:
            st.session_state.user_id = user.id
            st.rerun()
        else:
            st.error("Usuário ou senha inválidos.")
    st.stop()


page = sidebar(user)
pages = {
    "Dashboard": dashboard_page,
    "Lançamento diário": daily_page,
    "Colaboradores": employees_page,
    "Análise individual": individual_page,
    "Histórico": history_page,
    "Gerador de relatórios": reports_page,
    "Configurações": settings_page,
}

try:
    handler = pages[page]
    if page in {"Lançamento diário", "Colaboradores", "Histórico", "Configurações"}:
        handler(session, user)
    else:
        handler(session)
except Exception as exc:
    session.rollback()
    st.error("Não foi possível concluir esta operação.")
    with st.expander("Detalhes técnicos"):
        st.code(str(exc))
finally:
    session.close()

