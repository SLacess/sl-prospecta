"""Retomada automática e endurecimento dos catch-ups (ADR 0019): sem Redis nem APIs externas."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from slp_workers import cli
from slp_workers.db import eventos, registrar_evento
from slp_workers.llm import ErroIA
from slp_workers.orchestrator import catchup
from tests.conftest import inserir_empresa

AGORA = datetime.now(UTC)


def evento(engine, empresa_id, tipo, ha: timedelta) -> None:
    with engine.begin() as conn:
        conn.execute(
            eventos.insert().values(
                id=uuid.uuid4(),
                empresa_id=empresa_id,
                tipo=tipo,
                origem="sistema",
                dados_json={"mensagem": tipo},
                ocorrido_em=AGORA - ha,
            )
        )


class Fila:
    def __init__(self, vivos=()):
        self.vivos = set(vivos)
        self.enfileirados: list[uuid.UUID] = []

    async def job_vivo(self, empresa_id) -> bool:
        return empresa_id in self.vivos

    async def enfileirar(self, empresa_id) -> bool:
        self.enfileirados.append(empresa_id)
        return True


def retomar(engine, fila):
    return asyncio.run(catchup.retomar_travadas(engine, fila.job_vivo, fila.enfileirar, agora=AGORA))


def test_job_que_sumiu_no_meio_e_retomado_depois_de_uma_hora(engine):
    parada = inserir_empresa(engine, nome="parada.com.br", dominio="parada.com.br", estado="PESQUISANDO")
    evento(engine, parada, "lendo_pagina", timedelta(hours=2))
    recente = inserir_empresa(engine, nome="recente.com.br", dominio="recente.com.br", estado="PESQUISANDO")
    evento(engine, recente, "lendo_pagina", timedelta(minutes=20))
    fila = Fila()

    retomadas = retomar(engine, fila)

    assert [t.id for t in retomadas] == [parada] and fila.enfileirados == [parada]
    with engine.connect() as conn:
        ultimo = conn.execute(
            select(eventos).where(eventos.c.empresa_id == parada).order_by(eventos.c.ocorrido_em.desc())
        ).first()
    assert ultimo.tipo == "retomada_automatica" and ultimo.dados_json["motivo"] == "travada"


def test_nunca_mexe_em_quem_tem_job_vivo(engine):
    na_fila = inserir_empresa(engine, estado="AUDITANDO")
    evento(engine, na_fila, "auditoria_enfileirada", timedelta(hours=5))  # fila da auditoria longa
    fila = Fila(vivos={na_fila})
    assert retomar(engine, fila) == [] and fila.enfileirados == []


@pytest.mark.parametrize(
    "tipo", ["confirmacao_dominio", "dominio_ja_cadastrado", "auditoria_bloqueada", "teto_por_empresa"]
)
def test_nao_retoma_o_que_espera_uma_pessoa_ou_nao_se_resolve_repetindo(engine, tipo):
    eid = inserir_empresa(engine, estado="PESQUISANDO")
    evento(engine, eid, tipo, timedelta(days=3))
    assert retomar(engine, Fila()) == []


def test_falha_passageira_espera_seis_horas(engine):
    eid = inserir_empresa(engine, estado="PESQUISANDO")
    evento(engine, eid, "site_indisponivel", timedelta(hours=2))
    assert retomar(engine, Fila()) == []

    evento(engine, eid, "site_indisponivel", timedelta(hours=7))  # o mais recente ainda é o de 2 h
    assert retomar(engine, Fila()) == []


def test_falha_passageira_antiga_e_retomada(engine):
    eid = inserir_empresa(engine, estado="AUDITANDO")
    evento(engine, eid, "auditoria_falhou", timedelta(hours=7))
    [t] = retomar(engine, Fila())
    assert t.motivo == "falha_passageira"


def test_no_maximo_duas_retomadas_por_empresa(engine):
    eid = inserir_empresa(engine, estado="PESQUISANDO")
    evento(engine, eid, "retomada_automatica", timedelta(hours=30))
    evento(engine, eid, "retomada_automatica", timedelta(hours=20))
    evento(engine, eid, "pesquisa_falhou", timedelta(hours=10))
    assert retomar(engine, Fila()) == []


def test_estados_adiante_do_comeco_nao_entram(engine):
    eid = inserir_empresa(engine, estado="MAPEANDO_DECISORES")
    evento(engine, eid, "mapeando_decisores", timedelta(days=1))
    assert retomar(engine, Fila()) == []


class RedisFalso:
    def __init__(self, chaves):
        self.chaves = set(chaves)

    async def exists(self, *chaves):
        return sum(c in self.chaves for c in chaves)


def test_tem_job_vivo_olha_pipeline_e_auditoria():
    eid = uuid.uuid4()
    assert not asyncio.run(catchup.tem_job_vivo(RedisFalso([]), eid))
    assert asyncio.run(catchup.tem_job_vivo(RedisFalso([f"arq:job:processar_empresa:{eid}"]), eid))
    assert asyncio.run(catchup.tem_job_vivo(RedisFalso([f"arq:in-progress:auditar_empresa:{eid}"]), eid))


# --- laço de mapeamento do cron --------------------------------------------------------------------


class EngineSemDescarte:
    """O CLI cria e descarta o próprio engine; nos testes, todos usam o mesmo banco em memória."""

    def __init__(self, engine):
        self._engine = engine

    def __getattr__(self, nome):
        return getattr(self._engine, nome)

    def dispose(self):
        pass


@pytest.fixture
def banco_do_cli(engine, monkeypatch):
    monkeypatch.setattr(cli, "make_engine", lambda _url: EngineSemDescarte(engine))
    return engine


def test_para_mapear_pula_dominio_suprimido_e_quem_falhou_demais(banco_do_cli):
    engine = banco_do_cli
    ok = inserir_empresa(engine, nome="a-ok", dominio="ok.com.br", estado="MAPEANDO_DECISORES")
    suprimida = inserir_empresa(engine, nome="b-sup", dominio="sup.com.br", estado="MAPEANDO_DECISORES")
    registrar_evento(engine, suprimida, "dominio_suprimido", "suprimido")
    falhou = inserir_empresa(engine, nome="c-falha", dominio="falha.com.br", estado="MAPEANDO_DECISORES")
    for _ in range(cli.MAX_FALHAS_MAPEAMENTO):
        registrar_evento(engine, falhou, "mapeamento_falhou", "falhou")
    uma_falha = inserir_empresa(engine, nome="d-uma", dominio="uma.com.br", estado="MAPEANDO_DECISORES")
    registrar_evento(engine, uma_falha, "mapeamento_falhou", "falhou")

    assert [e.id for e in cli._para_mapear(None)] == [ok, uma_falha]
    # Pela ficha (empresa explícita) continua possível
    assert [e.id for e in cli._para_mapear(falhou)] == [falhou]


def test_erro_de_ia_numa_empresa_nao_segura_as_demais(banco_do_cli, monkeypatch):
    engine = banco_do_cli
    a = inserir_empresa(engine, nome="a", dominio="a.com.br", estado="MAPEANDO_DECISORES")
    b = inserir_empresa(engine, nome="b", dominio="b.com.br", estado="MAPEANDO_DECISORES")
    vistas = []

    class MapeamentoFalso:
        def __init__(self, deps, empresa_id):
            self.empresa_id = empresa_id

        async def executar(self):
            vistas.append(self.empresa_id)
            if self.empresa_id == a:
                raise ErroIA("busca web devolveu lixo")
            return "decisores_mapeados"

    import slp_workers.orchestrator.decisores as decisores

    monkeypatch.setattr(decisores, "Mapeamento", MapeamentoFalso)
    asyncio.run(cli._mapear(cli._para_mapear(None)))

    assert vistas == [a, b]
    with engine.connect() as conn:
        tipos = conn.scalars(select(eventos.c.tipo).where(eventos.c.empresa_id == a)).all()
    assert tipos == ["mapeamento_falhou"]


def test_prazo_esgotado_para_antes_de_pegar_a_proxima(banco_do_cli, monkeypatch):
    engine = banco_do_cli
    inserir_empresa(engine, nome="a", dominio="a.com.br", estado="MAPEANDO_DECISORES")
    chamadas = []

    class MapeamentoFalso:
        def __init__(self, deps, empresa_id):
            pass

        async def executar(self):
            chamadas.append(1)
            return "decisores_mapeados"

    import slp_workers.orchestrator.decisores as decisores

    monkeypatch.setattr(decisores, "Mapeamento", MapeamentoFalso)
    asyncio.run(cli._mapear(cli._para_mapear(None), prazo=0.0))
    assert chamadas == []
