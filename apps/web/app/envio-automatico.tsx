"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch, type EnvioAutomatico as Estado, ErroApi } from "@/lib/api";

function quando(iso: string): string {
  return new Date(iso).toLocaleString("pt-BR", {
    weekday: "long",
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * Chave "Envio automático" (ADR 0020). Ligada, o worker envia sozinho as mensagens aprovadas na janela de
 * horário do §9.1, com todas as travas do Mensageiro. Desligada (padrão), o envio continua manual.
 * `compacto` mostra só a situação, com link para a tela onde um admin liga ou desliga.
 */
export function EnvioAutomatico({ podeAlterar, compacto = false }: { podeAlterar: boolean; compacto?: boolean }) {
  const [estado, setEstado] = useState<Estado | null>(null);
  const [confirmando, setConfirmando] = useState(false);
  const [salvando, setSalvando] = useState(false);
  const [erro, setErro] = useState("");
  const [anuncio, setAnuncio] = useState("");
  const botaoPrincipal = useRef<HTMLButtonElement>(null);
  const botaoConfirmar = useRef<HTMLButtonElement>(null);

  const carregar = useCallback(async () => {
    try {
      setEstado(await apiFetch<Estado>("/operacao/envio-automatico"));
    } catch (e) {
      setErro(e instanceof ErroApi ? e.message : "Não foi possível ler o envio automático.");
    }
  }, []);

  useEffect(() => {
    void carregar();
  }, [carregar]);

  useEffect(() => {
    if (confirmando) botaoConfirmar.current?.focus();
  }, [confirmando]);

  async function definir(ligado: boolean) {
    if (salvando) return;
    setSalvando(true);
    setErro("");
    try {
      const novo = await apiFetch<Estado>("/operacao/envio-automatico", {
        method: "PUT",
        body: JSON.stringify({ ligado }),
      });
      setEstado(novo);
      setConfirmando(false);
      setAnuncio(ligado ? "Envio automático ligado." : "Envio automático desligado.");
      requestAnimationFrame(() => botaoPrincipal.current?.focus());
    } catch (e) {
      setErro(e instanceof ErroApi ? e.message : "Não foi possível alterar o envio automático.");
    } finally {
      setSalvando(false);
    }
  }

  if (!estado) {
    return erro ? <p role="alert" className="status error">{erro}</p> : null;
  }

  const situacao = estado.ligado ? "Ligado" : "Desligado";
  const janela = estado.dentro_da_janela
    ? "Estamos dentro da janela de envio agora."
    : `Próxima janela de envio: ${quando(estado.proxima_janela)}.`;

  if (compacto) {
    return (
      <p className={`status envio-automatico-resumo ${estado.ligado ? "ligado" : ""}`}>
        <strong>Envio automático: {situacao}.</strong>{" "}
        {estado.ligado
          ? `Aprovadas saem sozinhas, até 5 a cada 15 minutos, na janela de terça a quinta. ${janela}`
          : "Aprovar não envia: o envio depende de alguém rodar o comando no worker ou de “Marcar como enviada”."}{" "}
        {estado.aprovadas_aguardando > 0 && <>{estado.aprovadas_aguardando} aprovada(s) aguardando envio. </>}
        <a href="/caixas-envio#envio-automatico">Ver envio automático</a>
      </p>
    );
  }

  return (
    <section className="card" id="envio-automatico" aria-labelledby="titulo-envio-automatico">
      <h2 id="titulo-envio-automatico" style={{ marginTop: 0 }}>
        Envio automático
      </h2>
      <p>
        Ligado, o worker envia sozinho as mensagens aprovadas na Caixa de Aprovação, a cada 15 minutos (no
        máximo 5 por vez), só de terça a quinta, das 8h às 10h30 e das 14h às 16h. Toda trava continua valendo:
        “Pausar tudo”, Guardião, lista de supressão conferida na hora do envio e limite diário de cada caixa.
      </p>
      <dl className="totais-auditoria">
        <div>
          <dt>Situação</dt>
          <dd>
            <span className={`pill ${estado.ligado ? "verde" : "neutro"}`}>{situacao}</span>
          </dd>
        </div>
        <div>
          <dt>Aprovadas aguardando envio</dt>
          <dd>{estado.aprovadas_aguardando}</dd>
        </div>
        <div>
          <dt>Janela</dt>
          <dd className="texto">{janela}</dd>
        </div>
        {estado.alterado_em && (
          <div>
            <dt>Última alteração</dt>
            <dd className="texto">
              {quando(estado.alterado_em)}
              {estado.alterado_por_nome ? ` por ${estado.alterado_por_nome}` : ""}
            </dd>
          </div>
        )}
      </dl>

      <div role="status" aria-live="polite">
        {anuncio}
      </div>
      <div role="alert" className={erro ? "status error" : undefined}>
        {erro}
      </div>

      {!podeAlterar && <p className="hint">Só administradores ligam ou desligam o envio automático.</p>}

      {podeAlterar && !confirmando && (
        <button
          type="button"
          ref={botaoPrincipal}
          className={estado.ligado ? "secundario" : undefined}
          aria-disabled={salvando}
          onClick={() => (estado.ligado ? void definir(false) : setConfirmando(true))}
        >
          {estado.ligado ? "Desligar envio automático" : "Ligar envio automático"}
        </button>
      )}

      {podeAlterar && confirmando && (
        <div className="confirmacao-envio" role="group" aria-labelledby="pergunta-envio-automatico">
          <p id="pergunta-envio-automatico">
            <strong>
              Ligar o envio automático? {estado.aprovadas_aguardando} mensagem(ns) já aprovada(s) começam a sair
              para os clientes na {estado.dentro_da_janela ? "próxima rodada (em até 15 minutos)" : "próxima janela"}.
            </strong>
          </p>
          <div className="row">
            <button type="button" ref={botaoConfirmar} aria-disabled={salvando} onClick={() => void definir(true)}>
              Sim, ligar
            </button>
            <button
              type="button"
              className="secundario"
              onClick={() => {
                setConfirmando(false);
                requestAnimationFrame(() => botaoPrincipal.current?.focus());
              }}
            >
              Cancelar
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
