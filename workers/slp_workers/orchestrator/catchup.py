"""Retomada automática de empresas travadas no começo do pipeline (ADR 0019).

O `slp_workers.cli retomar` já existia, mas só rodava se alguém entrasse por SSH. Uma empresa trava em
NOVO/PESQUISANDO/AUDITANDO quando o job some no meio do caminho (worker reiniciado, tempo esgotado, Redis
sem persistência) ou quando bate numa falha passageira (site fora do ar, erro da API de IA). Este módulo
recoloca essas empresas na fila sozinho, com três travas:

1. nunca mexe em quem tem job vivo no Redis (na fila, adiado ou rodando) — nem do pipeline nem da auditoria;
2. nunca retoma o que depende de uma pessoa (confirmar o site, domínio de outra empresa), nem o que repetir
   não resolve (auditoria bloqueada — respeita o robots.txt, CLAUDE.md regra 7 — e teto de custo atingido);
3. no máximo `MAX_RETOMADAS` vezes por empresa; depois disso fica para o "Tentar novamente" da ficha.

Só enfileira `processar_empresa`, que já decide a próxima etapa pelo estado (pipeline.py); nada é enviado.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from arq.constants import in_progress_key_prefix, job_key_prefix
from sqlalchemy import Engine, func, select

from slp_workers.db import empresas, eventos, registrar_evento
from slp_workers.filas import JOB_AUDITAR_EMPRESA

JOB_PROCESSAR_EMPRESA = "processar_empresa"
ESTADOS_INICIAIS = ("NOVO", "PESQUISANDO", "AUDITANDO")
MAX_RETOMADAS = 2
EVENTO_RETOMADA = "retomada_automatica"

# Falhas passageiras: vale tentar de novo sozinho, mas com folga para a causa passar.
FALHAS_PASSAGEIRAS = frozenset(
    {"site_indisponivel", "pesquisa_falhou", "analise_falhou", "auditoria_falhou", "falha_enfileirar"}
)
# Esperam uma pessoa ou não se resolvem repetindo: a retomada automática nunca mexe nelas.
NAO_RETOMAR = frozenset(
    {
        "confirmacao_dominio",
        "dominio_ja_cadastrado",
        "auditoria_bloqueada",
        "teto_por_empresa",
        "qualificacao_falhou",
    }
)
ESPERA_TRAVADA = timedelta(hours=1)  # job sumiu no meio: nenhum evento novo há 1 h
ESPERA_FALHA = timedelta(hours=6)  # falha passageira: dá tempo do site/da API voltar


def job_ids(empresa_id: object) -> tuple[str, str]:
    return f"{JOB_PROCESSAR_EMPRESA}:{empresa_id}", f"{JOB_AUDITAR_EMPRESA}:{empresa_id}"


async def tem_job_vivo(redis: Any, empresa_id: object) -> bool:
    """Na fila, adiado (Retry) ou rodando — no pipeline principal ou na auditoria."""
    chaves = [p + j for j in job_ids(empresa_id) for p in (job_key_prefix, in_progress_key_prefix)]
    return bool(await redis.exists(*chaves))


@dataclass(frozen=True)
class Travada:
    id: uuid.UUID
    nome: str
    estado: str
    ultimo_evento: str | None
    motivo: str  # "travada" ou "falha_passageira"


def _como_utc(momento: datetime | None) -> datetime | None:
    if momento is not None and momento.tzinfo is None:
        return momento.replace(tzinfo=UTC)  # SQLite devolve sem fuso
    return momento


def candidatas(engine: Engine, agora: datetime | None = None) -> list[Travada]:
    """Empresas paradas no começo do pipeline que podem ser retomadas (sem olhar o Redis)."""
    agora = agora or datetime.now(UTC)
    with engine.connect() as conn:
        linhas = conn.execute(
            select(empresas.c.id, empresas.c.nome, empresas.c.estado, empresas.c.criado_em)
            .where(empresas.c.estado.in_(ESTADOS_INICIAIS))
            .order_by(empresas.c.criado_em)
        ).all()
        resultado: list[Travada] = []
        for e in linhas:
            ultimo = conn.execute(
                select(eventos.c.tipo, eventos.c.ocorrido_em)
                .where(eventos.c.empresa_id == e.id)
                .order_by(eventos.c.ocorrido_em.desc())
                .limit(1)
            ).first()
            tipo = ultimo.tipo if ultimo else None
            quando = _como_utc(ultimo.ocorrido_em if ultimo else e.criado_em)
            if tipo in NAO_RETOMAR or quando is None:
                continue
            passageira = tipo in FALHAS_PASSAGEIRAS
            if agora - quando < (ESPERA_FALHA if passageira else ESPERA_TRAVADA):
                continue
            retomadas = conn.scalar(
                select(func.count()).where(eventos.c.empresa_id == e.id, eventos.c.tipo == EVENTO_RETOMADA)
            )
            if (retomadas or 0) >= MAX_RETOMADAS:
                continue
            resultado.append(
                Travada(e.id, e.nome, e.estado, tipo, "falha_passageira" if passageira else "travada")
            )
    return resultado


Enfileirar = Callable[[uuid.UUID], Awaitable[bool]]
JobVivo = Callable[[uuid.UUID], Awaitable[bool]]


async def retomar_travadas(
    engine: Engine, job_vivo: JobVivo, enfileirar: Enfileirar, agora: datetime | None = None
) -> list[Travada]:
    """Recoloca na fila as candidatas sem job vivo; registra na linha do tempo. Devolve as retomadas."""
    retomadas: list[Travada] = []
    for t in await asyncio.to_thread(candidatas, engine, agora):
        if await job_vivo(t.id):
            continue
        mensagem = (
            "Nova tentativa automática depois de uma falha passageira."
            if t.motivo == "falha_passageira"
            else "O processamento estava parado sem avançar; retomado automaticamente."
        )
        # Registra antes de enfileirar: o evento fica antes dos que o job vai gravar na linha do tempo
        await asyncio.to_thread(
            registrar_evento,
            engine,
            t.id,
            EVENTO_RETOMADA,
            mensagem,
            motivo=t.motivo,
            ultimo_evento=t.ultimo_evento,
        )
        if await enfileirar(t.id):
            retomadas.append(t)
    return retomadas
