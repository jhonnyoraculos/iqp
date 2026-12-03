from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import streamlit as st
from streamlit_cookies_controller import CookieController, RemoveEmptyElementContainer

from iqp.auth import (
    REMEMBER_LOGIN_DAYS,
    authenticate,
    authenticate_remember_token,
    create_remember_token,
    create_user,
    revoke_remember_token,
    user_count,
)
from iqp.database import DATABASE_SCHEMA_VERSION, database_url, get_session, initialize_database
from iqp.models import User
from iqp.services import (
    apply_normalized_scale_v5,
    apply_partial_day_v2,
    apply_short_lunch_v6,
    apply_unit_scoring_rules,
    ensure_defaults,
    seed_initial_employees,
)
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
RemoveEmptyElementContainer()
cookie_controller = CookieController(key="iqp_browser_cookies")
AUTH_COOKIE_NAME = "iqp_remember_token"
inject_css()


@st.cache_resource(show_spinner=False)
def prepare_database(schema_version: int) -> bool:
    """Executa DDL e carga de regras padrão uma única vez por processo."""
    initialize_database(schema_version)
    bootstrap_session = get_session()
    try:
        ensure_defaults(bootstrap_session)
        seed_initial_employees(bootstrap_session)
        apply_unit_scoring_rules(bootstrap_session)
        apply_partial_day_v2(bootstrap_session)
        apply_normalized_scale_v5(bootstrap_session)
        apply_short_lunch_v6(bootstrap_session)
        st.cache_data.clear()
    finally:
        bootstrap_session.close()
    return True


@st.cache_data(ttl=60, max_entries=64, show_spinner=False)
def load_user_snapshot(user_id: int | None) -> dict | None:
    if not user_id:
        return None
    auth_session = get_session()
    try:
        user = auth_session.get(User, user_id)
        if not user:
            return None
        return {
            "id": user.id,
            "username": user.username,
            "profile": user.profile,
            "active": user.active,
        }
    finally:
        auth_session.close()


def remember_login(auth_session, user_id: int) -> None:
    token = create_remember_token(auth_session, user_id)
    max_age = REMEMBER_LOGIN_DAYS * 24 * 60 * 60
    cookie_controller.set(
        AUTH_COOKIE_NAME,
        token,
        expires=datetime.now(timezone.utc) + timedelta(days=REMEMBER_LOGIN_DAYS),
        max_age=max_age,
        secure=True,
        same_site="lax",
    )
    st.session_state.user_id = user_id
    load_user_snapshot.clear()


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
    prepare_database(DATABASE_SCHEMA_VERSION)
    session = get_session()
except Exception as exc:
    st.error("Não foi possível conectar ao Neon PostgreSQL.")
    st.caption("Confira a DATABASE_URL, o acesso de rede e o parâmetro sslmode=require.")
    with st.expander("Detalhes técnicos"):
        st.code(str(exc))
    st.stop()


if "users_exist" not in st.session_state:
    st.session_state.users_exist = user_count(session) > 0

if not st.session_state.users_exist:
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
                st.session_state.users_exist = True
                remember_login(session, user.id)
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    st.stop()


remember_token = cookie_controller.get(AUTH_COOKIE_NAME)
if not st.session_state.get("user_id") and remember_token:
    remembered_user = authenticate_remember_token(session, remember_token)
    if remembered_user:
        st.session_state.user_id = remembered_user.id
    else:
        cookie_controller.remove(AUTH_COOKIE_NAME, secure=True, same_site="lax")

user_data = load_user_snapshot(st.session_state.get("user_id"))
user = SimpleNamespace(**user_data) if user_data else None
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
            remember_login(session, user.id)
            st.rerun()
        else:
            st.error("Usuário ou senha inválidos.")
    st.stop()


page = sidebar(user)
if page == "__logout__":
    revoke_remember_token(session, cookie_controller.get(AUTH_COOKIE_NAME))
    if cookie_controller.get(AUTH_COOKIE_NAME):
        cookie_controller.remove(AUTH_COOKIE_NAME, secure=True, same_site="lax")
    st.session_state.pop("user_id", None)
    load_user_snapshot.clear()
    session.close()
    st.rerun()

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

