"""Envio automático dos toques aprovados (ADR 0020, reabre o ponto da ADR 0016 sobre o disparo manual).

A ADR 0016 manteve o Mensageiro só manual "até a Tarefa 4 existir" — os disjuntores (bounce automático,
"Pausar tudo", reportar spam) ficaram prontos em 21/11/2026. Desde então, aprovar uma mensagem na Caixa de
Aprovação ficava parado até alguém rodar `slp_workers.cli enviar` por SSH.

Agora um cron do worker roda uma rodada a cada 15 min, mas **só com a chave "Envio automático" ligada**
(`config`, chave "envio_automatico"; começa desligada e só um admin liga, pelo painel de Caixas de envio).
Cada rodada:
1. não faz nada com a chave desligada, com a operação pausada ou fora da janela de horário do §9.1 —
   antes de tocar no banco dos toques ou gastar IA;
2. pega os toques aprovados e não enviados, os aprovados primeiro (fila na ordem da decisão humana);
3. entrega cada um ao Mensageiro, que mantém todas as travas de sempre (pausa, janela, Guardião,
   supressão/opt-out conferidos de novo na hora, limite diário e rodízio das caixas);
4. para depois de `envio_max_por_rodada` envios — espalha os envios pela janela em vez de mandar tudo de uma
   vez, melhor para a reputação do domínio — ou quando nenhuma caixa tem mais limite hoje.

Mesma chave nos dois lados (`app/operacao.py` na API), cada um com sua cópia, como "operacao" (§6).
"""

import asyncio
import uuid
from collections import Counter

from sqlalchemy import Engine, or_, select

from slp_workers.db import config, toques
from slp_workers.orchestrator.mensageiro import DependenciasMensageiro, Mensageiro, dentro_da_janela_de_envio
from slp_workers.orchestrator.operacao import esta_pausado

CHAVE_ENVIO_AUTOMATICO = "envio_automatico"
# Resultados que valem para todos os toques da rodada: não adianta tentar o próximo
PARA_A_RODADA = {"sem_caixa_disponivel", "operacao_pausada", "fora_da_janela_de_envio"}


def esta_ligado(engine: Engine) -> bool:
    with engine.connect() as conn:
        valor = conn.scalar(select(config.c.valor_json).where(config.c.chave == CHAVE_ENVIO_AUTOMATICO))
    return bool(valor and valor.get("ligado"))


def pendentes(engine: Engine) -> list[uuid.UUID]:
    with engine.connect() as conn:
        return list(
            conn.scalars(
                select(toques.c.id)
                .where(
                    toques.c.decisao_humana == "aprovado",
                    toques.c.enviado_em.is_(None),
                    toques.c.canal == "email",
                    or_(toques.c.guardiao_resultado.is_(None), toques.c.guardiao_resultado == "aprovado"),
                )
                .order_by(toques.c.decidido_em.asc().nulls_last(), toques.c.criado_em.asc())
            ).all()
        )


async def rodada(deps: DependenciasMensageiro, limite: int) -> tuple[str, Counter]:
    """Devolve (situação da rodada, contagem por resultado do Mensageiro)."""
    contagem: Counter = Counter()
    if not await asyncio.to_thread(esta_ligado, deps.engine):
        return "desligado", contagem
    if await asyncio.to_thread(esta_pausado, deps.engine):
        return "operacao_pausada", contagem
    if not dentro_da_janela_de_envio(deps.agora):
        return "fora_da_janela_de_envio", contagem
    for toque_id in await asyncio.to_thread(pendentes, deps.engine):
        if contagem["enviado"] >= limite:
            break
        resultado = await Mensageiro(deps, toque_id).executar() or "sem_pendencia"
        contagem[resultado] += 1
        if resultado in PARA_A_RODADA:
            break
    return "rodou", contagem
