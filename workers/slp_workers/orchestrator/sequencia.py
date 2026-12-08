"""Geração da sequência de abordagem (CONSTITUICAO §7.3, Etapas 5-6; §9.3; §9.4).

Para uma empresa em PREPARANDO_ABORDAGEM:
1. supressão do domínio e disjuntor diário de custo de IA (§13, mesmo teto global de `orchestrator.budget`);
2. para cada contato com e-mail válido, sem opt-out e que ainda não tem `sequencias`:
   a. supressão do e-mail;
   b. Estrategista decide persona, ângulo, gancho de evidência e a cadência de toques (§9.3);
   c. grava `sequencias` e um `toques` por item da cadência (status "planejada");
   d. Redator escreve e Crítico avalia o toque de dia 0, com até 3 ciclos de reescrita — abaixo de 8 em
      qualquer critério, volta para o Redator com o motivo como pedido de revisão (§7.3 Etapa 6);
   e. grava o resultado final no toque de dia 0 (status "rascunho"), aprovado ou não — mesmo sem
      aprovação depois de 3 tentativas, o rascunho fica salvo para o vendedor revisar.

A empresa nunca muda de estado aqui: o §7.1 reserva a caixa de aprovação (Tarefa 3, ainda não construída)
entre PREPARANDO_ABORDAGEM e EM_SEQUENCIA.

O link do relatório que o Redator inclui no e-mail (ADR 0017, CONSTITUICAO §9.1/§17/§21.1) é gerado (ou
reaproveitado, se já existir um para esta auditoria) antes de chamar o Redator — um por empresa, não por
contato, já que é o mesmo relatório. Sem `API_PUBLIC_BASE_URL` configurada, fica `None` e o Redator
escreve sem link, como já era.

Limitação conhecida desta tarefa, citada no plano: `ja_interagiu` é sempre False — sem sinal real de
interação prévia antes da Fase 4 — então o toque de LinkedIn do dia 5 nunca entra na cadência planejada.

Só este módulo grava; os agentes devolvem dados validados (§6).
"""

import asyncio
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, func, select, update

from slp_workers.agents import copywriter, reviewer, strategist
from slp_workers.db import (
    acoes_agentes,
    auditorias,
    contatos,
    dossies,
    empresas,
    eventos,
    microsites,
    registrar_acao,
    registrar_evento,
    sequencias,
    supressao,
    toques,
)
from slp_workers.llm import ClienteIA, Consumo, ErroIA
from slp_workers.orchestrator.budget import verificar_disjuntor
from slp_workers.settings import WorkerConfig

PREPARANDO_ABORDAGEM = "PREPARANDO_ABORDAGEM"
MAX_TENTATIVAS = 3
ASSINATURA_PADRAO = "Equipe Sinal Link Acessibilidade"
EXPIRACAO_MICROSITE = timedelta(days=120)  # CONSTITUICAO §17
# Uma falha de IA num contato não derruba o lote (ADR 0019): a sequência parcial é desfeita e o contato volta
# a ser tentado na rodada seguinte do cron — até este limite, para não queimar orçamento num erro permanente.
MAX_FALHAS_POR_CONTATO = 3
# Sequência sem o texto do dia 0 há mais que isso é sobra de uma geração interrompida (worker reiniciado,
# tempo esgotado): é desfeita e gerada de novo. Bem acima do timeout do job, para não pegar uma em andamento.
ORFA_DEPOIS_DE = timedelta(hours=1)


class CustoDiarioEsgotado(Exception):
    def __init__(self, gasto_brl: Decimal, teto_brl: Decimal) -> None:
        super().__init__(f"teto diário de IA atingido (R$ {gasto_brl} de R$ {teto_brl})")
        self.gasto_brl = gasto_brl
        self.teto_brl = teto_brl


def custo_estimado_por_contato(config: WorkerConfig) -> tuple[Decimal, Decimal]:
    """Estimativa (não medição real) do custo de 1 contato: melhor caso (1 tentativa) e pior caso (3
    ciclos de reescrita), a partir dos preços já cadastrados em `config.ai_prices_usd_per_mtok`."""
    tabela = config.ai_prices_usd_per_mtok
    opus_in, opus_out = tabela.get("claude-opus-5-5", (Decimal("4.00"), Decimal("20.00")))
    sonnet_in, sonnet_out = tabela.get("claude-sonnet-5-5", (Decimal("2.00"), Decimal("10.00")))
    mtok = Decimal(1_000_000)
    taxa = config.usd_brl_rate

    def custo(tokens_in: int, tokens_out: int, preco_in: Decimal, preco_out: Decimal) -> Decimal:
        usd = (Decimal(tokens_in) * preco_in + Decimal(tokens_out) * preco_out) / mtok
        return (usd * taxa).quantize(Decimal("0.01"))

    estrategista = custo(4000, 800, opus_in, opus_out)
    redator_tentativa = custo(4000, 500, opus_in, opus_out)
    critico_tentativa = custo(3500, 400, sonnet_in, sonnet_out)
    melhor = estrategista + redator_tentativa + critico_tentativa
    pior = estrategista + MAX_TENTATIVAS * (redator_tentativa + critico_tentativa)
    return melhor, pior


@dataclass
class DependenciasSequencia:
    engine: Engine
    ia: ClienteIA
    config: WorkerConfig


@dataclass
class Sequencia:
    deps: DependenciasSequencia
    empresa_id: uuid.UUID
    _sequencia_em_andamento: uuid.UUID | None = None

    # --- registro -----------------------------------------------------------

    async def evento(
        self, tipo: str, mensagem: str, *, contato_id: uuid.UUID | None = None, **dados: Any
    ) -> None:
        await asyncio.to_thread(
            registrar_evento,
            self.deps.engine,
            self.empresa_id,
            tipo,
            mensagem,
            contato_id=contato_id,
            **dados,
        )

    async def acao(
        self,
        agente: str,
        entrada_hash: str,
        saida: dict,
        raciocinio: str | None,
        *,
        consumo: Consumo,
        contato_id: uuid.UUID,
    ) -> None:
        await asyncio.to_thread(
            registrar_acao,
            self.deps.engine,
            agente=agente,
            empresa_id=self.empresa_id,
            contato_id=contato_id,
            entrada_hash=entrada_hash,
            saida=saida,
            raciocinio=raciocinio,
            modelo=consumo.modelo,
            tokens_in=consumo.tokens_in,
            tokens_out=consumo.tokens_out,
            custo_brl=consumo.custo_brl,
            duracao_ms=consumo.duracao_ms,
        )

    # --- banco ----------------------------------------------------------------

    def _empresa(self) -> Any:
        with self.deps.engine.connect() as conn:
            return conn.execute(select(empresas).where(empresas.c.id == self.empresa_id)).first()

    def _dominio_suprimido(self, dominio: str) -> bool:
        with self.deps.engine.connect() as conn:
            return (
                conn.scalar(select(supressao.c.id).where(supressao.c.dominio == dominio).limit(1)) is not None
            )

    def _email_suprimido(self, email: str) -> bool:
        with self.deps.engine.connect() as conn:
            return conn.scalar(select(supressao.c.id).where(supressao.c.email == email).limit(1)) is not None

    def _contatos_validos(self) -> list:
        with self.deps.engine.connect() as conn:
            return conn.execute(
                select(contatos).where(
                    contatos.c.empresa_id == self.empresa_id,
                    contatos.c.email_status == "valido",
                    contatos.c.opt_out.is_(False),
                )
            ).all()

    def _ja_tem_sequencia(self, contato_id: uuid.UUID) -> bool:
        """True se o contato já tem uma sequência completa. Uma sequência órfã (o toque do dia 0 nunca
        recebeu texto, há mais de `ORFA_DEPOIS_DE`) é desfeita aqui, para ser gerada de novo."""
        with self.deps.engine.connect() as conn:
            seq = conn.execute(
                select(sequencias.c.id, sequencias.c.criado_em).where(sequencias.c.contato_id == contato_id)
            ).first()
            if seq is None:
                return False
            dia0 = conn.scalar(
                select(toques.c.status).where(toques.c.sequencia_id == seq.id, toques.c.dia == 0).limit(1)
            )
        criado = seq.criado_em
        if criado is not None and criado.tzinfo is None:
            criado = criado.replace(tzinfo=UTC)  # SQLite devolve sem fuso
        if dia0 in (None, "planejada") and criado is not None and datetime.now(UTC) - criado > ORFA_DEPOIS_DE:
            self._desfazer_sequencia(seq.id)
            return False
        return True

    def _desfazer_sequencia(self, sequencia_id: uuid.UUID) -> None:
        with self.deps.engine.begin() as conn:
            conn.execute(toques.delete().where(toques.c.sequencia_id == sequencia_id))
            conn.execute(sequencias.delete().where(sequencias.c.id == sequencia_id))

    def _contar_eventos(self, tipo: str, contato_id: uuid.UUID | None = None) -> int:
        with self.deps.engine.connect() as conn:
            consulta = select(func.count()).where(
                eventos.c.empresa_id == self.empresa_id, eventos.c.tipo == tipo
            )
            if contato_id is not None:
                consulta = consulta.where(eventos.c.contato_id == contato_id)
            return int(conn.scalar(consulta) or 0)

    def _ultimo_dossie(self) -> Any:
        with self.deps.engine.connect() as conn:
            return conn.execute(
                select(dossies)
                .where(dossies.c.empresa_id == self.empresa_id)
                .order_by(dossies.c.versao.desc())
                .limit(1)
            ).first()

    def _ultima_auditoria_analisada(self) -> Any:
        with self.deps.engine.connect() as conn:
            return conn.execute(
                select(auditorias)
                .where(auditorias.c.empresa_id == self.empresa_id, auditorias.c.nota.is_not(None))
                .order_by(auditorias.c.criado_em.desc())
                .limit(1)
            ).first()

    def _link_diagnostico(self, auditoria_id: uuid.UUID) -> str | None:
        """Um microsite por relatório (ADR 0017) — reaproveita se já existir e ainda não tiver expirado;
        sem `api_public_base_url` configurada, não cria nada e devolve `None`."""
        base = self.deps.config.api_public_base_url
        if not base:
            return None
        with self.deps.engine.connect() as conn:
            existente = conn.scalar(
                select(microsites.c.slug).where(
                    microsites.c.empresa_id == self.empresa_id,
                    microsites.c.auditoria_id == auditoria_id,
                    microsites.c.expira_em >= datetime.now(UTC),
                )
            )
        slug = existente or secrets.token_urlsafe(24)
        if existente is None:
            with self.deps.engine.begin() as conn:
                conn.execute(
                    microsites.insert().values(
                        id=uuid.uuid4(), empresa_id=self.empresa_id, auditoria_id=auditoria_id, slug=slug,
                        expira_em=datetime.now(UTC) + EXPIRACAO_MICROSITE,
                    )
                )
        return f"{base.rstrip('/')}/diagnostico/{slug}"

    def _gasto_do_contato(self, contato_id: uuid.UUID) -> Decimal:
        with self.deps.engine.connect() as conn:
            total = conn.scalar(
                select(func.coalesce(func.sum(acoes_agentes.c.custo), 0)).where(
                    acoes_agentes.c.contato_id == contato_id
                )
            )
        return Decimal(str(total or 0)).quantize(Decimal("0.0001"))

    def _gravar_sequencia(self, contato_id: uuid.UUID, estrategia: strategist.Estrategia) -> uuid.UUID:
        sequencia_id = uuid.uuid4()
        with self.deps.engine.begin() as conn:
            conn.execute(
                sequencias.insert().values(
                    id=sequencia_id,
                    empresa_id=self.empresa_id,
                    contato_id=contato_id,
                    persona=estrategia.persona,
                    angulo=estrategia.angulo,
                    achado_titulo=estrategia.achado_titulo[:300],
                    achado_pagina_url=estrategia.achado_pagina_url[:500],
                    gancho_justificativa=estrategia.gancho_justificativa,
                    criado_em=datetime.now(UTC),
                )
            )
        return sequencia_id

    def _gravar_toques_planejados(self, sequencia_id: uuid.UUID, toques_plano: list) -> None:
        with self.deps.engine.begin() as conn:
            for t in toques_plano:
                conn.execute(
                    toques.insert().values(
                        id=uuid.uuid4(),
                        sequencia_id=sequencia_id,
                        dia=t.dia,
                        canal=t.canal,
                        status="planejada",
                        conteudo_sugerido=t.conteudo_sugerido,
                        criado_em=datetime.now(UTC),
                    )
                )

    def _atualizar_toque_dia0(self, sequencia_id: uuid.UUID, valores: dict) -> None:
        with self.deps.engine.begin() as conn:
            conn.execute(
                update(toques)
                .where(toques.c.sequencia_id == sequencia_id, toques.c.dia == 0)
                .values(**valores)
            )

    # --- fluxo ------------------------------------------------------------

    async def _gerar_para_contato(
        self, empresa: Any, contato: Any, achados: list[dict], resumo: list[str],
        link_diagnostico: str | None,
    ) -> str:
        estrategia, consumo, hash_e = await strategist.criar_estrategia(
            self.deps.ia,
            self.deps.config,
            empresa_nome=empresa.nome,
            resumo_dossie=resumo,
            achados=achados,
            decisor_nome=contato.nome,
            decisor_cargo=contato.cargo or "",
            decisor_area=contato.area,
            ja_interagiu=False,
        )
        await self.acao(
            strategist.AGENTE,
            hash_e,
            estrategia.model_dump(),
            estrategia.raciocinio_resumido,
            consumo=consumo,
            contato_id=contato.id,
        )
        sequencia_id = await asyncio.to_thread(self._gravar_sequencia, contato.id, estrategia)
        self._sequencia_em_andamento = sequencia_id
        await asyncio.to_thread(self._gravar_toques_planejados, sequencia_id, estrategia.canal_e_cadencia)

        feedback: str | None = None
        redacao = critica = None
        tentativa = 0
        for tentativa in range(1, MAX_TENTATIVAS + 1):  # noqa: B007 — usado depois do laço
            redacao, consumo, hash_r = await copywriter.redigir(
                self.deps.ia,
                self.deps.config,
                decisor_nome=contato.nome,
                decisor_cargo=contato.cargo or "",
                empresa_nome=empresa.nome,
                resumo_dossie=resumo,
                estrategia=estrategia,
                assinatura=ASSINATURA_PADRAO,
                link_diagnostico=link_diagnostico,
                feedback_revisao=feedback,
            )
            await self.acao(
                copywriter.AGENTE,
                hash_r,
                redacao.model_dump(),
                redacao.raciocinio_resumido,
                consumo=consumo,
                contato_id=contato.id,
            )
            critica, consumo, hash_c = await reviewer.avaliar(
                self.deps.ia,
                self.deps.config,
                redacao=redacao,
                achados=achados,
                empresa_nome=empresa.nome,
                resumo_dossie=resumo,
            )
            await self.acao(
                reviewer.AGENTE,
                hash_c,
                critica.model_dump(),
                critica.raciocinio_resumido,
                consumo=consumo,
                contato_id=contato.id,
            )
            gasto = await asyncio.to_thread(self._gasto_do_contato, contato.id)
            if critica.aprovado or gasto > self.deps.config.sequencia_cost_cap_brl:
                break
            feedback = critica.motivo

        await asyncio.to_thread(
            self._atualizar_toque_dia0,
            sequencia_id,
            {
                "status": "rascunho",
                "assunto": redacao.assunto[:200],
                "corpo": redacao.corpo,
                "fatos_usados": redacao.fatos_usados,
                "criterios_json": critica.criterios.model_dump(),
                "nota": critica.nota,
                "aprovado": critica.aprovado,
                "motivo_critico": critica.motivo,
                "tentativas": tentativa,
            },
        )
        await self.evento(
            "sequencia_gerada",
            f"Sequência para {contato.nome} ({contato.area}): ângulo {estrategia.angulo}, "
            f"nota {critica.nota}/10{' (aprovado)' if critica.aprovado else ''}.",
            contato_id=contato.id,
            persona=estrategia.persona,
            angulo=estrategia.angulo,
            nota=critica.nota,
            aprovado=critica.aprovado,
            tentativas=tentativa,
        )
        if not critica.aprovado:
            await self.evento(
                "sequencia_sem_aprovacao",
                f"A mensagem de {contato.nome} não passou no Crítico depois de {tentativa} tentativa(s): "
                f"{critica.motivo} Vai para o vendedor revisar manualmente.",
                contato_id=contato.id,
            )
        return "sequencia_gerada"

    async def executar(self) -> dict[str, str]:
        empresa = await asyncio.to_thread(self._empresa)
        if empresa is None or empresa.estado != PREPARANDO_ABORDAGEM or not empresa.dominio:
            return {}
        if await asyncio.to_thread(self._dominio_suprimido, empresa.dominio):
            # Uma vez basta: o cron passa por aqui a cada 30 min e não deve encher a linha do tempo
            if not await asyncio.to_thread(self._contar_eventos, "dominio_suprimido"):
                await self.evento(
                    "dominio_suprimido", "O domínio está na lista de supressão: nenhuma sequência gerada."
                )
            return {}

        disjuntor = await asyncio.to_thread(verificar_disjuntor, self.deps.engine)
        if disjuntor.atingido:
            raise CustoDiarioEsgotado(disjuntor.custo_hoje_brl, disjuntor.teto_brl)

        dossie = await asyncio.to_thread(self._ultimo_dossie)
        auditoria = await asyncio.to_thread(self._ultima_auditoria_analisada)
        resumo = dossie.resumo.splitlines() if dossie and dossie.resumo else []
        achados = (auditoria.achados_json or {}).get("top3_para_leigos", []) if auditoria else []
        link_diagnostico = (
            await asyncio.to_thread(self._link_diagnostico, auditoria.id) if auditoria else None
        )

        resultados: dict[str, str] = {}
        for contato in await asyncio.to_thread(self._contatos_validos):
            if await asyncio.to_thread(self._ja_tem_sequencia, contato.id):
                resultados[str(contato.id)] = "ja_tem_sequencia"
                continue
            if contato.email and await asyncio.to_thread(self._email_suprimido, contato.email):
                if not await asyncio.to_thread(self._contar_eventos, "contato_suprimido", contato.id):
                    await self.evento(
                        "contato_suprimido",
                        f"O e-mail de {contato.nome} está na lista de supressão.",
                        contato_id=contato.id,
                    )
                resultados[str(contato.id)] = "contato_suprimido"
                continue
            if (
                await asyncio.to_thread(self._contar_eventos, "sequencia_falhou", contato.id)
                >= MAX_FALHAS_POR_CONTATO
            ):
                resultados[str(contato.id)] = "falhas_demais"
                continue
            resultados[str(contato.id)] = await self._gerar_com_protecao(
                empresa, contato, achados, resumo, link_diagnostico
            )
        return resultados

    async def _gerar_com_protecao(
        self, empresa: Any, contato: Any, achados: list[dict], resumo: list[str],
        link_diagnostico: str | None,
    ) -> str:
        """Isola a falha num contato (ADR 0019): desfaz a sequência parcial — senão ela ficaria para sempre
        sem o texto do dia 0, invisível na Caixa de Aprovação — e registra na linha do tempo."""
        self._sequencia_em_andamento = None
        try:
            return await self._gerar_para_contato(empresa, contato, achados, resumo, link_diagnostico)
        except ErroIA as exc:
            self._desfazer_parcial()
            if exc.consumo is not None:
                await self.acao(
                    "sequencia", "", {"erro": str(exc)}, None, consumo=exc.consumo, contato_id=contato.id
                )
            falhas = await asyncio.to_thread(self._contar_eventos, "sequencia_falhou", contato.id) + 1
            proxima = (
                "Uma nova tentativa acontece sozinha em até 30 minutos."
                if falhas < MAX_FALHAS_POR_CONTATO
                else "Depois de várias tentativas, a geração automática parou para este contato."
            )
            await self.evento(
                "sequencia_falhou",
                f"A geração da sequência para {contato.nome} falhou: {exc}. {proxima}",
                contato_id=contato.id,
                tentativa=falhas,
            )
            return "falhou"
        except BaseException:
            # Tempo esgotado ou worker parando: síncrono, porque a tarefa já foi cancelada
            self._desfazer_parcial()
            raise

    def _desfazer_parcial(self) -> None:
        if self._sequencia_em_andamento is not None:
            self._desfazer_sequencia(self._sequencia_em_andamento)
            self._sequencia_em_andamento = None
