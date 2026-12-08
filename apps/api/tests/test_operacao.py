"""Disjuntores de envio e "Pausar tudo" (CONSTITUICAO §13; ADR 0016, Tarefa 4)."""


def test_estado_inicial_nao_pausado(client, vendedor_headers):
    r = client.get("/operacao", headers=vendedor_headers)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "pausado": False,
        "motivo": None,
        "pausado_em": None,
        "pausado_por_nome": None,
        "origem": None,
    }


def test_vendedor_pode_pausar(client, vendedor_headers):
    r = client.post(
        "/operacao/pausar", json={"motivo": "Caixa recebeu reclamação."}, headers=vendedor_headers
    )
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["pausado"] is True
    assert corpo["motivo"] == "Caixa recebeu reclamação."
    assert corpo["origem"] == "manual"
    assert corpo["pausado_por_nome"] == "vendedor"
    assert corpo["pausado_em"] is not None


def test_leitura_nao_pode_pausar(client, leitura_headers):
    r = client.post("/operacao/pausar", json={"motivo": "x"}, headers=leitura_headers)
    assert r.status_code == 403


def test_pausar_com_motivo_vazio_e_422(client, vendedor_headers):
    r = client.post("/operacao/pausar", json={"motivo": "  "}, headers=vendedor_headers)
    assert r.status_code == 422


def test_reportar_spam_pausa_com_origem_propria(client, vendedor_headers):
    r = client.post("/operacao/reportar-spam", headers=vendedor_headers)
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["pausado"] is True
    assert corpo["origem"] == "spam_reportado"


def test_vendedor_nao_pode_retomar(client, vendedor_headers):
    client.post("/operacao/pausar", json={"motivo": "x"}, headers=vendedor_headers)
    r = client.post("/operacao/retomar", headers=vendedor_headers)
    assert r.status_code == 403


def test_admin_retoma(client, vendedor_headers, admin_headers):
    client.post("/operacao/pausar", json={"motivo": "x"}, headers=vendedor_headers)
    r = client.post("/operacao/retomar", headers=admin_headers)
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["pausado"] is False
    assert corpo["motivo"] is None

    r2 = client.get("/operacao", headers=vendedor_headers)
    assert r2.json()["pausado"] is False


# --- Envio automático (ADR 0020) ---------------------------------------------------------------------


def test_envio_automatico_comeca_desligado(client, vendedor_headers):
    r = client.get("/operacao/envio-automatico", headers=vendedor_headers)
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["ligado"] is False and corpo["alterado_por_nome"] is None
    assert corpo["aprovadas_aguardando"] == 0 and corpo["proxima_janela"]


def test_so_admin_liga_e_desliga(client, vendedor_headers, admin_headers):
    assert (
        client.put("/operacao/envio-automatico", json={"ligado": True}, headers=vendedor_headers).status_code
        == 403
    )
    r = client.put("/operacao/envio-automatico", json={"ligado": True}, headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json()["ligado"] is True and r.json()["alterado_por_nome"]
    assert client.get("/operacao/envio-automatico", headers=vendedor_headers).json()["ligado"] is True
    r = client.put("/operacao/envio-automatico", json={"ligado": False}, headers=admin_headers)
    assert r.json()["ligado"] is False


def test_retomar_a_operacao_nao_apaga_a_escolha(client, vendedor_headers, admin_headers):
    client.put("/operacao/envio-automatico", json={"ligado": True}, headers=admin_headers)
    client.post("/operacao/pausar", json={"motivo": "x"}, headers=vendedor_headers)
    client.post("/operacao/retomar", headers=admin_headers)
    assert client.get("/operacao/envio-automatico", headers=vendedor_headers).json()["ligado"] is True


def test_janela_de_envio():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.operacao import dentro_da_janela, proxima_janela

    sp = ZoneInfo("America/Sao_Paulo")
    terca_9h = datetime(2026, 1, 13, 9, 0, tzinfo=sp)
    assert dentro_da_janela(terca_9h) and proxima_janela(terca_9h) == terca_9h
    terca_11h = datetime(2026, 1, 13, 11, 0, tzinfo=sp)
    assert not dentro_da_janela(terca_11h)
    assert proxima_janela(terca_11h).astimezone(sp).strftime("%a %H:%M") == "Tue 14:00"
    sexta = datetime(2026, 1, 16, 9, 0, tzinfo=sp)
    assert proxima_janela(sexta).astimezone(sp).strftime("%Y-%m-%d %H:%M") == "2026-01-20 08:00"
