"""Envio automático dos aprovados (ADR 0020): Gmail e Claude simulados, sem chamada externa."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from slp_workers.db import config as tabela_config
from slp_workers.db import contatos, eventos, supressao, toques
from slp_workers.orchestrator.envio_automatico import CHAVE_ENVIO_AUTOMATICO, esta_ligado, pendentes, rodada
from slp_workers.orchestrator.mensageiro import Mensageiro
from slp_workers.orchestrator.operacao import pausar
from tests.conftest import inserir_empresa
from tests.test_mensageiro import (
    FORA_DA_JANELA,
    GmailFalso,
    _deps,
    _inserir_caixa,
    _inserir_contato,
    _inserir_toque,
    config,  # noqa: F401 — fixture
)


def ligar(engine, ligado=True):
    with engine.begin() as conn:
        conn.execute(
            tabela_config.insert().values(chave=CHAVE_ENVIO_AUTOMATICO, valor_json={"ligado": ligado})
        )


def cenario(engine, n=1):
    empresa_id = inserir_empresa(engine, estado="PREPARANDO_ABORDAGEM")
    _inserir_caixa(engine)
    ids = []
    for i in range(n):
        contato = _inserir_contato(engine, empresa_id, email=f"pessoa{i}@exemplo.com.br")
        ids.append(_inserir_toque(engine, empresa_id, contato))
    return empresa_id, ids


def test_desligado_por_padrao_nao_envia_nada(engine, config):  # noqa: F811
    cenario(engine)
    gmail = GmailFalso()
    assert esta_ligado(engine) is False
    situacao, contagem = asyncio.run(rodada(_deps(engine, config, gmail=gmail), limite=5))
    assert situacao == "desligado" and not contagem and gmail.envios == []


def test_ligado_envia_os_aprovados(engine, config):  # noqa: F811
    _, [toque_id] = cenario(engine)
    ligar(engine)
    gmail = GmailFalso()
    situacao, contagem = asyncio.run(rodada(_deps(engine, config, gmail=gmail), limite=5))
    assert situacao == "rodou" and contagem["enviado"] == 1
    assert gmail.envios[0]["destinatario"] == "pessoa0@exemplo.com.br"
    with engine.connect() as conn:
        assert conn.scalar(select(toques.c.enviado_em).where(toques.c.id == toque_id)) is not None


def test_respeita_o_limite_por_rodada(engine, config):  # noqa: F811
    cenario(engine, n=4)
    ligar(engine)
    gmail = GmailFalso()
    _, contagem = asyncio.run(rodada(_deps(engine, config, gmail=gmail), limite=2))
    assert contagem["enviado"] == 2 and len(gmail.envios) == 2
    # A próxima rodada continua de onde parou
    _, contagem = asyncio.run(rodada(_deps(engine, config, gmail=gmail), limite=2))
    assert contagem["enviado"] == 2 and len(gmail.envios) == 4


def test_fora_da_janela_e_pausado_nao_enviam(engine, config):  # noqa: F811
    cenario(engine)
    ligar(engine)
    gmail = GmailFalso()
    situacao, _ = asyncio.run(rodada(_deps(engine, config, gmail=gmail, agora=FORA_DA_JANELA), limite=5))
    assert situacao == "fora_da_janela_de_envio"
    pausar(engine, motivo="teste", origem="manual")
    situacao, _ = asyncio.run(rodada(_deps(engine, config, gmail=gmail), limite=5))
    assert situacao == "operacao_pausada" and gmail.envios == []


def test_para_quando_nenhuma_caixa_tem_limite(engine, config):  # noqa: F811
    empresa_id = inserir_empresa(engine, estado="PREPARANDO_ABORDAGEM")
    _inserir_caixa(engine, limite_diario=1)
    for i in range(3):
        _inserir_toque(engine, empresa_id, _inserir_contato(engine, empresa_id, email=f"p{i}@exemplo.com.br"))
    ligar(engine)
    _, contagem = asyncio.run(rodada(_deps(engine, config), limite=5))
    assert contagem == {"enviado": 1, "sem_caixa_disponivel": 1}


def test_fila_na_ordem_da_aprovacao(engine, config):  # noqa: F811
    _, [primeiro, segundo] = cenario(engine, n=2)
    agora = datetime.now(UTC)
    with engine.begin() as conn:
        conn.execute(update(toques).where(toques.c.id == primeiro).values(decidido_em=agora))
        conn.execute(
            update(toques).where(toques.c.id == segundo).values(decidido_em=agora - timedelta(hours=1))
        )
    assert pendentes(engine) == [segundo, primeiro]


def test_supressao_chegada_depois_do_guardiao_bloqueia_o_envio(engine, config):  # noqa: F811
    """Regra 3: o Guardião liberou dias antes; um bounce/descadastro posterior ainda bloqueia."""
    empresa_id, [toque_id] = cenario(engine)
    with engine.begin() as conn:
        conn.execute(
            supressao.insert().values(id=uuid.uuid4(), email="pessoa0@exemplo.com.br", motivo="bounce")
        )
    gmail = GmailFalso()
    r = asyncio.run(Mensageiro(_deps(engine, config, gmail=gmail), toque_id).executar())
    assert r == "bloqueado_pelo_guardiao" and gmail.envios == []
    with engine.connect() as conn:
        t = conn.execute(select(toques).where(toques.c.id == toque_id)).one()
        assert t.guardiao_resultado == "bloqueado" and "supressão" in t.guardiao_motivo
        assert (
            conn.scalar(select(eventos.c.tipo).where(eventos.c.empresa_id == empresa_id)) == "envio_bloqueado"
        )
    # E sai da fila do envio automático
    assert pendentes(engine) == []


def test_opt_out_do_contato_bloqueia_o_envio(engine, config):  # noqa: F811
    _, [toque_id] = cenario(engine)
    with engine.begin() as conn:
        conn.execute(update(contatos).values(opt_out=True))
    gmail = GmailFalso()
    r = asyncio.run(Mensageiro(_deps(engine, config, gmail=gmail), toque_id).executar())
    assert r == "bloqueado_pelo_guardiao" and gmail.envios == []
