# IQP — Indicador de Qualidade de Ponto

Aplicativo Streamlit para avaliar a qualidade dos registros de ponto. Os dados são persistidos exclusivamente em Neon PostgreSQL; não há dados fictícios nem fallback local.

## Recursos

- colaboradores, jornadas, dias de trabalho, inativação e importação XLSX;
- lançamento diário em grade, salvamento em lote e pendência explícita;
- pontuação configurável com regras históricas versionadas;
- dashboard, ranking normalizado, reincidências e análise individual;
- histórico editável com auditoria;
- relatórios PDF paginado, PNG A4 em 300 DPI e Excel;
- autenticação com hash bcrypt, perfis administrador/visualizador e login lembrado por 30 dias no navegador;
- criação automática de tabelas e migrações somente aditivas.

Pontuação, regularidade das batidas e conformidade do almoço são indicadores independentes. Folgas, férias e afastamentos não entram na avaliação. O sistema não realiza descontos nem punições automáticas.

## Instalação

1. Crie um projeto no [Neon](https://neon.tech/) e copie a connection string.
2. Copie `.env.example` para `.env` e preencha `DATABASE_URL`.
3. Execute `iniciar.bat` no Windows.
4. No primeiro acesso, crie o usuário administrador.

Alternativamente:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py
```

## Streamlit Cloud

Defina a conexão em **Settings → Secrets**:

```toml
DATABASE_URL = "postgresql+psycopg://usuario:senha@host.neon.tech/neondb?sslmode=require"
```

Não envie `.env` nem `.streamlit/secrets.toml` ao repositório.

## Importação de colaboradores

A planilha `.xlsx` deve conter `nome` e `matricula`. Colunas opcionais: `cargo`, `setor`, `categoria`, `intervalo_minutos` e `jornada`. Matrículas existentes são atualizadas, não duplicadas.

## Testes

Os testes são puros e não alteram o banco:

```powershell
pytest -q
```

## Estrutura

```text
app.py                 entrada, conexão e autenticação
iqp/models.py          modelos SQLAlchemy
iqp/database.py        engine, pool e migrações aditivas
iqp/scoring.py         regras puras de pontuação
iqp/services.py        transações, consultas e indicadores
iqp/reports.py         exportações PDF/PNG/XLSX
iqp/ui.py              páginas Streamlit
tests/                 testes automatizados
```
