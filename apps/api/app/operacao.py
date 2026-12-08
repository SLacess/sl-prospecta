"""Estado de pausa da operação de envio (CONSTITUICAO §13; ADR 0016, Tarefa 4).

Guardado em `config` (chave "operacao") em vez de uma tabela nova: é só um estado, sem histórico a
consultar. O worker (Mensageiro, disjuntor de bounce) lê e escreve a mesma chave direto no banco, com sua
própria cópia desta lógica (`workers/slp_workers/orchestrator/operacao.py`) — cada lado só fala com o
próprio banco (CONSTITUICAO §6), como já acontece com o disjuntor de custo de IA
(`app/budget.py`/`orchestrator/budget.py`).
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Config

CHAVE_OPERACAO = "operacao"


@dataclass(frozen=True)
class EstadoOperacao:
    pausado: bool
    motivo: str | None = None
    pausado_em: datetime | None = None
    pausado_por: uuid.UUID | None = None
    origem: str | None = None


def _ler_valor(db: Session) -> dict:
    linha = db.get(Config, CHAVE_OPERACAO)
    return linha.valor_json if linha and linha.valor_json else {}


def _gravar_valor(db: Session, valores: dict) -> None:
    linha = db.get(Config, CHAVE_OPERACAO)
    if linha is None:
        db.add(Config(chave=CHAVE_OPERACAO, valor_json=valores))
    else:
        linha.valor_json = valores
    db.commit()


def ler_estado(db: Session) -> EstadoOperacao:
    v = _ler_valor(db)
    return EstadoOperacao(
        pausado=bool(v.get("pausado")),
        motivo=v.get("motivo"),
        pausado_em=datetime.fromisoformat(v["pausado_em"]) if v.get("pausado_em") else None,
        pausado_por=uuid.UUID(v["pausado_por"]) if v.get("pausado_por") else None,
        origem=v.get("origem"),
    )


def pausar(db: Session, *, motivo: str, user_id: uuid.UUID, origem: str) -> EstadoOperacao:
    _gravar_valor(
        db,
        {
            "pausado": True,
            "motivo": motivo,
            "pausado_em": datetime.now(UTC).isoformat(),
            "pausado_por": str(user_id),
            "origem": origem,
        },
    )
    return ler_estado(db)


def retomar(db: Session) -> EstadoOperacao:
    _gravar_valor(db, {"pausado": False})
    return ler_estado(db)


# --- Envio automático (ADR 0020) ---------------------------------------------------------------------
# Chave própria: "retomar" grava {"pausado": False} por cima da chave "operacao", o que apagaria a escolha.

CHAVE_ENVIO_AUTOMATICO = "envio_automatico"

# Janela de horário do §9.1 — a mesma de workers/slp_workers/orchestrator/mensageiro.py (cópia, §6)
DIAS_DE_ENVIO = {1, 2, 3}  # terça, quarta, quinta (segunda = 0)
JANELAS_DE_ENVIO_MINUTOS = ((8 * 60, 10 * 60 + 30), (14 * 60, 16 * 60))


@dataclass(frozen=True)
class EstadoEnvioAutomatico:
    ligado: bool
    alterado_em: datetime | None = None
    alterado_por: uuid.UUID | None = None


def ler_envio_automatico(db: Session) -> EstadoEnvioAutomatico:
    linha = db.get(Config, CHAVE_ENVIO_AUTOMATICO)
    v = linha.valor_json if linha and linha.valor_json else {}
    return EstadoEnvioAutomatico(
        ligado=bool(v.get("ligado")),
        alterado_em=datetime.fromisoformat(v["alterado_em"]) if v.get("alterado_em") else None,
        alterado_por=uuid.UUID(v["alterado_por"]) if v.get("alterado_por") else None,
    )


def definir_envio_automatico(db: Session, *, ligado: bool, user_id: uuid.UUID) -> EstadoEnvioAutomatico:
    valores = {"ligado": ligado, "alterado_em": datetime.now(UTC).isoformat(), "alterado_por": str(user_id)}
    linha = db.get(Config, CHAVE_ENVIO_AUTOMATICO)
    if linha is None:
        db.add(Config(chave=CHAVE_ENVIO_AUTOMATICO, valor_json=valores))
    else:
        linha.valor_json = valores
    db.commit()
    return ler_envio_automatico(db)


def _local(agora: datetime) -> datetime:
    return agora.astimezone(ZoneInfo(get_settings().business_timezone))


def dentro_da_janela(agora: datetime | None = None) -> bool:
    local = _local(agora or datetime.now(UTC))
    minutos = local.hour * 60 + local.minute
    return local.weekday() in DIAS_DE_ENVIO and any(a <= minutos < b for a, b in JANELAS_DE_ENVIO_MINUTOS)


def proxima_janela(agora: datetime | None = None) -> datetime:
    """Início da próxima janela de envio (ou o momento atual, se já estiver dentro de uma)."""
    agora = agora or datetime.now(UTC)
    if dentro_da_janela(agora):
        return agora
    local = _local(agora)
    for dias in range(8):
        dia = (local + timedelta(days=dias)).replace(hour=0, minute=0, second=0, microsecond=0)
        if dia.weekday() not in DIAS_DE_ENVIO:
            continue
        for inicio, _ in JANELAS_DE_ENVIO_MINUTOS:
            candidato = dia + timedelta(minutes=inicio)
            if candidato > local:
                return candidato
    raise AssertionError("sempre há uma janela em até uma semana")
