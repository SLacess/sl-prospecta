"use client";

import { useCallback, useEffect, useState } from "react";

import { apiFetch, type CaixaEnvio, ErroApi, lerToken, type UsuarioAtual } from "@/lib/api";

import { EnvioAutomatico } from "../envio-automatico";
import { RemoverCaixa } from "./remover-caixa";

/**
 * Caixas de envio conectadas (CONSTITUICAO §9, §15.2; ADR 0016 — retomada da Fase 3, Tarefa 4): conectar
 * uma caixa pelo Google (OAuth), ver status, ativar/desativar/remover. O Mensageiro usa as caixas ativas
 * em rodízio quando alguém roda `python -m slp_workers.cli enviar` no worker (Tarefa 3) ou, com a chave
 * "Envio automático" ligada, sozinho a cada 15 minutos (ADR 0020).
 */
export default function CaixasEnvio() {
  const [usuario, setUsuario] = useState<UsuarioAtual | null>(null);
  const [caixas, setCaixas] = useState<CaixaEnvio[] | null>(null);
  const [erro, setErro] = useState("");
  const [anuncio, setAnuncio] = useState("");
  const [conectando, setConectando] = useState(false);
  const [paraRemover, setParaRemover] = useState<CaixaEnvio | null>(null);
  const [editandoLimite, setEditandoLimite] = useState<string | null>(null);
  const [novoLimite, setNovoLimite] = useState("");

  const carregar = useCallback(async () => {
    try {
      setCaixas(await apiFetch<CaixaEnvio[]>("/caixas-envio"));
    } catch (e) {
      setErro(e instanceof ErroApi ? e.message : "Não foi possível carregar as caixas de envio.");
    }
  }, []);

  useEffect(() => {
    if (!lerToken()) {
      window.location.replace("/login");
      return;
    }
    apiFetch<UsuarioAtual>("/auth/me")
      .then(setUsuario)
      .catch(() => {});
    void carregar();

    const params = new URLSearchParams(window.location.search);
    if (params.get("conectado")) setAnuncio("Caixa conectada.");
    if (params.get("erro")) setErro(params.get("erro")!);
    if (params.has("conectado") || params.has("erro")) {
      window.history.replaceState(null, "", window.location.pathname);
    }
  }, [carregar]);

  const admin = usuario?.papel === "admin";

  async function conectar() {
    if (conectando) return;
    setConectando(true);
    setErro("");
    try {
      const { url_autorizacao } = await apiFetch<{ url_autorizacao: string }>("/caixas-envio/conectar");
      window.location.href = url_autorizacao;
    } catch (e) {
      setErro(e instanceof ErroApi ? e.message : "Não foi possível iniciar a conexão com o Google.");
      setConectando(false);
    }
  }

  async function alternarAtiva(caixa: CaixaEnvio) {
    try {
      const atualizada = await apiFetch<CaixaEnvio>(
        `/caixas-envio/${caixa.id}/${caixa.ativa ? "desativar" : "ativar"}`,
        { method: "POST" },
      );
      setAnuncio(`${atualizada.email} ${atualizada.ativa ? "ativada" : "desativada"}.`);
      setCaixas((atual) => atual?.map((c) => (c.id === atualizada.id ? atualizada : c)) ?? atual);
    } catch (e) {
      setErro(e instanceof ErroApi ? e.message : "Não foi possível atualizar a caixa.");
    }
  }

  function iniciarEdicaoLimite(caixa: CaixaEnvio) {
    setEditandoLimite(caixa.id);
    setNovoLimite(String(caixa.limite_diario));
  }

  async function salvarLimite(caixaId: string) {
    const valor = Number(novoLimite);
    if (!Number.isInteger(valor) || valor <= 0) {
      setErro("O limite diário precisa ser um número inteiro maior que zero.");
      return;
    }
    setErro("");
    try {
      const atualizada = await apiFetch<CaixaEnvio>(`/caixas-envio/${caixaId}/limite`, {
        method: "POST",
        body: JSON.stringify({ limite_diario: valor }),
      });
      setAnuncio(`Limite diário de ${atualizada.email} atualizado para ${atualizada.limite_diario}.`);
      setCaixas((atual) => atual?.map((c) => (c.id === atualizada.id ? atualizada : c)) ?? atual);
      setEditandoLimite(null);
    } catch (e) {
      setErro(e instanceof ErroApi ? e.message : "Não foi possível atualizar o limite diário.");
    }
  }

  function aoRemover(id: string) {
    setAnuncio("Caixa removida.");
    setParaRemover(null);
    setCaixas((atual) => atual?.filter((c) => c.id !== id) ?? atual);
  }

  return (
    <>
      <h1>Caixas de envio</h1>
      <p className="lead">
        Conecte uma caixa do Gmail para o Mensageiro usar no rodízio de envio. Conectar não envia nada por si
        só: o Mensageiro envia pelas caixas ativas listadas abaixo, respeitando o limite diário de cada uma,
        quando alguém roda o comando no worker ou, com o envio automático ligado, sozinho.
      </p>

      {usuario && <EnvioAutomatico podeAlterar={usuario.papel === "admin"} />}

      <div role="status" aria-live="polite" className={anuncio ? "status" : undefined}>
        {anuncio}
      </div>
      <div role="alert" className={erro ? "status error" : undefined}>
        {erro}
      </div>

      {!admin && usuario && (
        <p className="hint">Só administradores podem conectar, ativar, desativar ou remover caixas.</p>
      )}

      {admin && (
        <div className="row" style={{ margin: "1rem 0" }}>
          <button type="button" aria-disabled={conectando} onClick={conectar}>
            {conectando ? "Abrindo o Google…" : "Conectar nova caixa"}
          </button>
        </div>
      )}

      {caixas && caixas.length === 0 && <p className="hint">Nenhuma caixa conectada ainda.</p>}

      {caixas?.map((caixa) => (
        <section key={caixa.id} className="card" aria-labelledby={`titulo-caixa-${caixa.id}`}>
          <h2 id={`titulo-caixa-${caixa.id}`} style={{ marginTop: 0 }}>
            {caixa.email}
          </h2>
          <dl className="totais-auditoria">
            <div>
              <dt>Remetente</dt>
              <dd>{caixa.nome_remetente}</dd>
            </div>
            <div>
              <dt>Status</dt>
              <dd>{caixa.ativa ? "Ativa" : "Desativada"}</dd>
            </div>
            <div>
              <dt>Limite diário</dt>
              <dd>
                {editandoLimite === caixa.id ? (
                  <span className="row" style={{ alignItems: "center", gap: "0.4rem" }}>
                    <label htmlFor={`limite-${caixa.id}`} className="visually-hidden">
                      Novo limite diário para {caixa.email}
                    </label>
                    <input
                      id={`limite-${caixa.id}`}
                      type="number"
                      min={1}
                      value={novoLimite}
                      onChange={(e) => setNovoLimite(e.target.value)}
                      style={{ width: "5rem" }}
                    />
                    <button type="button" onClick={() => salvarLimite(caixa.id)}>
                      Salvar
                    </button>
                    <button type="button" className="secundario" onClick={() => setEditandoLimite(null)}>
                      Cancelar
                    </button>
                  </span>
                ) : (
                  <>
                    {caixa.limite_diario} e-mails
                    {admin && (
                      <button
                        type="button"
                        className="link"
                        style={{ marginLeft: "0.5rem" }}
                        onClick={() => iniciarEdicaoLimite(caixa)}
                      >
                        Editar
                      </button>
                    )}
                  </>
                )}
              </dd>
            </div>
          </dl>
          {caixa.erro_verificacao && (
            <p role="alert" className="status error">
              {caixa.erro_verificacao}
            </p>
          )}
          {admin && (
            <div className="row">
              <button type="button" className="secundario" onClick={() => alternarAtiva(caixa)}>
                {caixa.ativa ? "Desativar" : "Ativar"}
              </button>
              <button type="button" className="secundario" onClick={() => setParaRemover(caixa)}>
                Remover
              </button>
            </div>
          )}
        </section>
      ))}

      {paraRemover && (
        <RemoverCaixa caixa={paraRemover} aoRemover={aoRemover} aoFechar={() => setParaRemover(null)} />
      )}
    </>
  );
}
