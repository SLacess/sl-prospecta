from decimal import Decimal
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerConfig(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", protected_namespaces=("settings_",))

    redis_url: str = "redis://localhost:6379/0"
    database_url: str = ""
    max_jobs: int = 4  # auditorias com navegador consomem memória — ajuste à VPS

    # Disjuntor de custo (CONSTITUICAO §13) — mesma variável lida pela API
    daily_ai_budget_brl: Decimal = Decimal("30")
    business_timezone: str = "America/Sao_Paulo"
    # Envio automático (ADR 0020): no máximo isto por rodada de 15 min, para espalhar os envios pela janela
    envio_max_por_rodada: int = 5

    # IA — modelos nunca fixos no código de negócio (CONSTITUICAO §6). A chave vem de ANTHROPIC_API_KEY.
    model_analysis: str = "claude-sonnet-5-5"
    model_strategy: str = "claude-opus-5-5"  # Estrategista e Redator (CONSTITUICAO §6, a partir da Fase 3)
    ai_refusal_fallback: bool = True
    usd_brl_rate: Decimal = Decimal("5.50")
    # Preço por milhão de tokens em US$ (entrada, saída). Sobrescreva com AI_PRICES_USD_PER_MTOK em JSON.
    ai_prices_usd_per_mtok: dict[str, tuple[Decimal, Decimal]] = {
        "claude-sonnet-5-5": (Decimal("2.00"), Decimal("10.00")),
        "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
        "claude-opus-5-5": (Decimal("4.00"), Decimal("20.00")),
    }
    web_search_usd_per_request: Decimal = Decimal("0.01")

    # Pesquisador (CONSTITUICAO §7.3 e §8.4)
    research_max_pages: int = 6  # home + até 5 páginas institucionais
    research_page_timeout_s: float = 15.0
    research_max_bytes: int = 2_000_000
    research_chars_per_page: int = 12_000
    research_max_web_searches: int = 3
    research_cost_cap_brl: Decimal = Decimal("2.00")  # teto por empresa pesquisada
    crawler_user_agent: str = "SinalLinkA11yAudit/1.0 (+https://sinallink.com.br/auditoria)"
    # Só para testes locais: permite ler sites em 127.0.0.1/rede privada
    web_allow_private_hosts: bool = False

    # Auditor técnico (CONSTITUICAO §8.1 e §8.4) — roda no serviço worker-audit
    audit_max_jobs: int = 2  # Chromium consome memória: no máximo 2 auditorias ao mesmo tempo
    audit_max_pages: int = 5  # home + até 4 páginas-chave
    audit_page_timeout_s: float = 45.0
    audit_total_timeout_s: float = 360.0
    audit_tab_presses: int = 40
    audit_axe_path: str = "/app/vendor/axe.min.js"

    # Mapeador de decisores (CONSTITUICAO §7.3, Etapa 4). Chave em APOLLO_API_KEY (.env, nunca no código)
    model_triage: str = "claude-haiku-5-5"
    apollo_api_key: str = ""
    apollo_base_url: str = "https://api.apollo.io/api/v1"
    apollo_timeout_s: float = 20.0
    apollo_daily_credit_cap: int = 60  # disjuntor de créditos do Apollo por dia (Brasília); igual na API
    apollo_enrich_org: bool = True  # 1 crédito: porte, UF e cidade da empresa
    apollo_max_candidatos: int = 25  # pessoas trazidas da busca (sem crédito) para o Mapeador escolher
    decisores_max_web_searches: int = 3  # busca web em fontes públicas quando o Apollo não cobre as áreas
    # Modelo que lê os resultados da busca web do Mapeador (~37 mil tokens por chamada; ADR 0013)
    model_web_search: str = "claude-haiku-5-5"
    # Caminho alternativo sem Apollo (ADR 0012): nomes pela busca web, e-mail inferido e verificado no Apify
    apify_token: str = ""
    apify_base_url: str = "https://api.apify.com/v2"
    apify_verificador: str = "bounceverify~bounceverify-email-verifier"
    apify_timeout_s: float = 150.0
    apify_preco_por_email_usd: Decimal = Decimal("0.00089")
    apify_daily_budget_usd: Decimal = Decimal("2")  # disjuntor diário do Apify (Brasília); igual na API

    # Geração da sequência (CONSTITUICAO §7.3, Etapas 5-6, a partir da Fase 3). Estimativa, não medição
    # real: ajuste depois do primeiro uso (ver custo_estimado_por_contato em orchestrator/sequencia.py)
    sequencia_cost_cap_brl: Decimal = Decimal("1.00")  # teto de IA por contato (Estrategista + até 3 ciclos)

    # Mensageiro (CONSTITUICAO §9, §15.2, a partir da Fase 3 — ADR 0016, Tarefa 3). Mesma chave de OAuth da
    # API, e mesma FIELD_ENCRYPTION_KEY para descriptografar o refresh_token das caixas conectadas.
    google_oauth_client_id: str = ""
    google_oauth_client_secret: str = ""
    field_encryption_key: str = ""

    # Link do relatório no e-mail (CONSTITUICAO §9.1, §17, §21.1). URL pública da API (não a do painel) —
    # vazio desativa a feature sem quebrar nada: o Redator só escreve sem link, como já era (ADR 0017).
    api_public_base_url: str = ""

    # Prints das páginas (MinIO, compatível com S3)
    minio_endpoint: str = "http://minio:9000"
    minio_root_user: str = ""
    minio_root_password: str = ""
    minio_bucket: str = "artefatos"


@lru_cache
def get_config() -> WorkerConfig:
    return WorkerConfig()
