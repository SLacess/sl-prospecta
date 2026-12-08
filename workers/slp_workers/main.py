"""Ponto de entrada dos workers (fila Redis via arq).

Todo job do pipeline passa pelo orquestrador (CONSTITUICAO §5 e §7). Fase 1:
`processar_empresa`, enfileirado pela API quando uma empresa entra (ou tem o site confirmado) e pelo
worker-audit quando a auditoria técnica termina: roda o Pesquisador e o Auditor com IA.
Fase 2: o mesmo job qualifica e mapeia decisores; `mapear_colunas_lote` identifica as colunas de uma planilha.
Fase 3: o disjuntor de bounce (ADR 0016, Tarefa 4) roda sozinho num cron; o Mensageiro dispara pelo CLI
(`slp_workers.cli enviar`) e, desde a ADR 0020, também num cron — só com a chave "Envio automático" ligada.

Catch-up jobs (ADR 0018): qualificar, mapear decisores, gerar sequência e gerar relatório faltante rodam
sozinhos num cron — antes, cada um só avançava se alguém entrasse por SSH e rodasse o comando do CLI
correspondente. ADR 0019 os endureceu (timeouts explícitos, prazo por rodada, uma falha não segura o lote)
e acrescentou a retomada automática de quem travou no começo do pipeline. Processam só o que nunca foi
tentado (idempotentes) e já param sozinhos nos tetos de crédito/custo existentes; nenhum manda e-mail.
"""

import asyncio
import logging
import time
from datetime import UTC, datetime

from arq import cron, func
from arq.connections import RedisSettings

from slp_workers.audit.artefatos import ArmazenamentoMinio
from slp_workers.db import make_engine
from slp_workers.llm import ClienteAnthropic
from slp_workers.orchestrator.bounce import DependenciasBounce, DisjuntorBounce
from slp_workers.orchestrator.budget import MAX_TENTATIVAS_JOB_IA
from slp_workers.orchestrator.catchup import JOB_PROCESSAR_EMPRESA, retomar_travadas, tem_job_vivo
from slp_workers.orchestrator.envio_automatico import rodada as rodada_envio_automatico
from slp_workers.orchestrator.lotes import mapear_colunas_lote
from slp_workers.orchestrator.mensageiro import DependenciasMensageiro
from slp_workers.orchestrator.pipeline import processar_empresa
from slp_workers.outreach.gmail import ClienteGmail
from slp_workers.settings import get_config
from slp_workers.web.ratelimit import LimitadorRedis

log = logging.getLogger("slp_workers")

# Timeouts explícitos (ADR 0019). O padrão do arq é 300 s: cortava o processar_empresa quando ele emendava
# Auditor com IA + Mapeador (só o Apify pode levar 150 s) e os catch-ups de vários prospects no meio.
TIMEOUT_PROCESSAR_S = 15 * 60
TIMEOUT_CRON_15MIN_S = 13 * 60  # sempre abaixo do intervalo: duas rodadas nunca se sobrepõem
TIMEOUT_CRON_30MIN_S = 27 * 60
FOLGA_PRAZO_S = 4 * 60  # para de pegar prospect novo antes do timeout, em vez de ser cortado no meio


def _prazo(timeout_s: int) -> float:
    return time.monotonic() + timeout_s - FOLGA_PRAZO_S


async def ping(ctx: dict) -> str:
    """Tarefa de teste: enfileire com `await redis.enqueue_job('ping')`."""
    return "pong"


async def heartbeat(ctx: dict) -> None:
    log.info("worker ativo — %s", datetime.now(UTC).isoformat())


async def verificar_bounce_job(ctx: dict) -> None:
    """Disjuntor de bounce (CONSTITUICAO §13; ADR 0016, Tarefa 4) — só lê e, na pior hipótese, pausa o
    envio; nunca manda e-mail, por isso é seguro automatizar (ao contrário do Mensageiro)."""
    config = ctx["config"]
    gmail = ClienteGmail(config.google_oauth_client_id, config.google_oauth_client_secret)
    deps = DependenciasBounce(engine=ctx["engine"], gmail=gmail)
    resultado = await asyncio.to_thread(DisjuntorBounce(deps).executar)
    if resultado.pausou:
        log.warning(
            "disjuntor de bounce pausou a operação: %s/%s devoluções em 24h",
            resultado.total_bounces, resultado.total_envios,
        )


# Catch-up jobs (ADR 0018): processam só o que nunca foi tentado (idempotentes), já param sozinhos nos
# tetos de crédito/custo existentes, e nenhum manda e-mail — antes, só rodavam via `slp_workers.cli`
# manual. Reaproveitam a lógica do CLI (consultas e laços já testados), trocando print() por log.info.
async def qualificar_faltantes_job(ctx: dict) -> None:
    """Dá o score a quem já foi analisado e ainda não tem (Qualificador, sem IA; §19) — catch-up de
    `qualificar --faltantes`."""
    from slp_workers.cli import _para_qualificar, qualificar

    alvo = await asyncio.to_thread(_para_qualificar, False)
    if alvo:
        log.info("catch-up: qualificando %s empresa(s)", len(alvo))
        await asyncio.to_thread(qualificar, False, False)


async def mapear_decisores_job(ctx: dict) -> None:
    """Busca decisores para quem ainda não tentou (Mapeador: Apollo + fontes públicas; §7.3) — catch-up de
    `decisores --pendentes`. Já para sozinho se faltar crédito do Apollo/orçamento do Apify."""
    from slp_workers.cli import _mapear, _para_mapear

    alvo = await asyncio.to_thread(_para_mapear, None)
    # Quem ainda tem processar_empresa vivo (rodando ou adiado por falta de crédito) é mapeado por ele —
    # sem este filtro, os dois buscariam os mesmos decisores e gastariam crédito do Apollo em dobro
    redis = ctx.get("redis")
    if redis is not None:
        alvo = [e for e in alvo if not await tem_job_vivo(redis, e.id)]
    if alvo:
        log.info("catch-up: mapeando decisores de %s empresa(s)", len(alvo))
        await _mapear(alvo, prazo=_prazo(TIMEOUT_CRON_30MIN_S))


async def gerar_sequencias_job(ctx: dict) -> None:
    """Gera a sequência de abordagem (Estrategista + Redator + Crítico; §7.3, Etapas 5-6) para quem está
    pronto — catch-up de `gerar-sequencia --pendentes`. Já para sozinho no teto diário de IA."""
    from slp_workers.cli import _gerar_sequencias, _para_gerar_sequencia

    alvo = await asyncio.to_thread(_para_gerar_sequencia, None)
    if alvo:
        log.info("catch-up: gerando sequência de %s empresa(s)", len(alvo))
        await _gerar_sequencias(alvo, prazo=_prazo(TIMEOUT_CRON_30MIN_S))


async def gerar_relatorios_job(ctx: dict) -> None:
    """Gera os mini-relatórios em PDF que faltam (§8.3; sem custo de IA) — catch-up de
    `relatorios --faltantes`."""
    from slp_workers.cli import _gerar_faltantes

    await _gerar_faltantes(listar=False)


async def retomar_travadas_job(ctx: dict) -> None:
    """Recoloca na fila quem travou em NOVO/PESQUISANDO/AUDITANDO (ADR 0019) — catch-up de `retomar`,
    com as travas de `orchestrator.catchup`: nunca mexe em job vivo nem no que espera uma pessoa."""
    redis = ctx["redis"]

    async def job_vivo(empresa_id) -> bool:
        return await tem_job_vivo(redis, empresa_id)

    async def enfileirar(empresa_id) -> bool:
        job = await redis.enqueue_job(
            JOB_PROCESSAR_EMPRESA, str(empresa_id), _job_id=f"{JOB_PROCESSAR_EMPRESA}:{empresa_id}"
        )
        return job is not None

    retomadas = await retomar_travadas(ctx["engine"], job_vivo, enfileirar)
    if retomadas:
        log.info("catch-up: %s empresa(s) travada(s) recolocada(s) na fila", len(retomadas))


async def enviar_aprovados_job(ctx: dict) -> None:
    """Envio automático dos toques aprovados (ADR 0020) — só roda com a chave "Envio automático" ligada no
    painel (começa desligada). Toda trava do Mensageiro continua valendo; com a chave desligada, o envio
    segue só manual (`slp_workers.cli enviar`), como na ADR 0016."""
    config = ctx["config"]
    deps = DependenciasMensageiro(
        engine=ctx["engine"],
        ia=ctx["ia"],
        config=config,
        gmail=ClienteGmail(config.google_oauth_client_id, config.google_oauth_client_secret),
    )
    situacao, contagem = await rodada_envio_automatico(deps, config.envio_max_por_rodada)
    if contagem:
        log.info("envio automático: %s", dict(contagem))
    elif situacao not in ("desligado", "fora_da_janela_de_envio"):
        log.info("envio automático: nada enviado (%s)", situacao)


async def startup(ctx: dict) -> None:
    config = get_config()
    ctx["config"] = config
    ctx["engine"] = make_engine(config.database_url)
    ctx["ia"] = ClienteAnthropic(config)
    ctx["limitador"] = LimitadorRedis(ctx["redis"])  # 1 req/s por domínio entre todos os workers
    # O Auditor com IA lê os prints salvos pelo worker-audit
    ctx["armazenamento"] = ArmazenamentoMinio(
        config.minio_endpoint, config.minio_root_user, config.minio_root_password, config.minio_bucket
    )
    log.info("SL Prospecta worker iniciado")


async def shutdown(ctx: dict) -> None:
    engine = ctx.get("engine")
    if engine is not None:
        engine.dispose()


class WorkerSettings:
    # keep_result=0: o job_id fixo evita duplicata só enquanto o job existe; terminado, a empresa pode voltar
    functions = [
        ping,
        func(
            processar_empresa, max_tries=MAX_TENTATIVAS_JOB_IA, keep_result=0, timeout=TIMEOUT_PROCESSAR_S
        ),
        func(mapear_colunas_lote, max_tries=1, keep_result=0),
    ]
    cron_jobs = [
        cron(heartbeat, minute={0, 15, 30, 45}),
        cron(verificar_bounce_job, minute={5, 20, 35, 50}, timeout=TIMEOUT_CRON_15MIN_S),
        # Sem custo de IA: a cada 15 min.
        cron(qualificar_faltantes_job, minute={10, 25, 40, 55}, timeout=TIMEOUT_CRON_15MIN_S),
        cron(gerar_relatorios_job, minute={12, 27, 42, 57}, timeout=TIMEOUT_CRON_15MIN_S),
        # Gastam crédito do Apollo/Apify ou orçamento de IA: a cada 30 min, para dar tempo dos tetos
        # diários refletirem e não martelar as APIs externas.
        cron(mapear_decisores_job, minute={3, 33}, timeout=TIMEOUT_CRON_30MIN_S),
        cron(gerar_sequencias_job, minute={18, 48}, timeout=TIMEOUT_CRON_30MIN_S),
        # Só enfileira (o custo é o do próprio processar_empresa, sob os mesmos tetos)
        cron(retomar_travadas_job, minute={7, 37}, timeout=120),
        # Manda e-mail de verdade: só com a chave "Envio automático" ligada no painel (ADR 0020)
        cron(enviar_aprovados_job, minute={2, 17, 32, 47}, timeout=TIMEOUT_CRON_15MIN_S),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_config().redis_url)
    max_jobs = get_config().max_jobs
