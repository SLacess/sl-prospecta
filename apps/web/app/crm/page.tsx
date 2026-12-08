"use client";

import { AlertTriangle, Clock, Inbox, RefreshCw } from "lucide-react";
import { type DragEvent, type FormEvent, useCallback, useEffect, useRef, useState } from "react";

import {
  apiFetch,
  type CartaoCRM,
  type ColunaCRM,
  ErroApi,
  type EstadoProspect,
  lerToken,
  type QuadroCRM,
  ROTULO_SETOR,
  type UsuarioAtual,
} from "@/lib/api";

import { MoverEstado } from "../mover-estado";

interface Filtros {
  busca: string;
  setor: string;
  faixa: string;
  minhas: boolean;
  atencao: boolean;
}

type Ordem = "score" | "parado" | "nome";

interface Movimento {
  cartao: CartaoCRM;
  destino: EstadoProspect | null;
}

const FILTROS_VAZIOS: Filtros = { busca: "", setor: "", faixa: "", minhas: false, atencao: false };
const ATUALIZAR_A_CADA_MS = 60_000; // a automação avança o funil sozinha (ADR 0018/0019)
const ESPERA_BUSCA_MS = 350;
const DIAS_PARADO = 7;
// Etapas em que "parado há muitos dias" não é alerta: já terminaram ou não dependem de ação
const ESTADOS_FINAIS: EstadoProspect[] = ["GANHO", "PERDIDO", "ARQUIVADO", "NAO_INTERESSADO"];

function focarCartao(id: string) {
  // Depois de mover, o foco volta para o botão do cartão, já na coluna nova
  requestAnimationFrame(() => document.getElementById(`mover-${id}`)?.focus());
}

function filtrosAtivos(f: Filtros): number {
  return [f.busca.trim(), f.setor, f.faixa, f.minhas, f.atencao].filter(Boolean).length;
}

function diasDesde(iso: string | null | undefined, agora: number): number | null {
  if (!iso) return null;
  const quando = Date.parse(iso);
  return Number.isNaN(quando) ? null : Math.floor((agora - quando) / 86_400_000);
}

function tempoRelativo(iso: string, agora: number): string {
  const minutos = Math.max(0, Math.floor((agora - Date.parse(iso)) / 60_000));
  if (minutos < 2) return "agora há pouco";
  if (minutos < 60) return `há ${minutos} min`;
  const horas = Math.floor(minutos / 60);
  if (horas < 24) return `há ${horas} h`;
  const dias = Math.floor(horas / 24);
  return dias === 1 ? "há 1 dia" : `há ${dias} dias`;
}

function ordenar(cartoes: CartaoCRM[], ordem: Ordem): CartaoCRM[] {
  if (ordem === "score") return cartoes; // a API já devolve por score
  const copia = [...cartoes];
  if (ordem === "nome") return copia.sort((a, b) => a.nome.localeCompare(b.nome, "pt-BR"));
  // Parado há mais tempo primeiro; sem nenhuma atividade conta como o mais antigo
  const quando = (c: CartaoCRM) => (c.ultima_atividade ? Date.parse(c.ultima_atividade) : 0);
  return copia.sort((a, b) => quando(a) - quando(b));
}

/**
 * CRM Kanban (CONSTITUICAO §12.1, item 2): colunas = estados do §7.1. Arrastar com o mouse ou usar
 * "Mover…" (teclado e um clique) faz a mudança manual de estado, registrada na linha do tempo (ADR 0011).
 * ADR 0019: quadro na largura toda, filtros aplicados na hora, atalhos para as etapas, "precisa de atenção",
 * última atividade em cada cartão e atualização automática a cada minuto.
 */
export default function Crm() {
  const [quadro, setQuadro] = useState<QuadroCRM | null>(null);
  const [usuario, setUsuario] = useState<UsuarioAtual | null>(null);
  const [filtros, setFiltros] = useState<Filtros>(FILTROS_VAZIOS);
  const [aplicados, setAplicados] = useState<Filtros>(FILTROS_VAZIOS);
  const [ordem, setOrdem] = useState<Ordem>("score");
  const [movimento, setMovimento] = useState<Movimento | null>(null);
  const [arrastando, setArrastando] = useState<CartaoCRM | null>(null);
  // O cartão arrastado também fica numa ref: os eventos de arrastar chegam antes de o React redesenhar
  const arrastado = useRef<CartaoCRM | null>(null);
  const [sobre, setSobre] = useState<EstadoProspect | null>(null);
  const [anuncio, setAnuncio] = useState("");
  const [erro, setErro] = useState("");
  const [atualizadoEm, setAtualizadoEm] = useState<Date | null>(null);
  const [carregando, setCarregando] = useState(false);
  const [agora, setAgora] = useState(() => Date.now());
  const primeiraCarga = useRef(true);
  // A atualização automática não pode redesenhar o quadro no meio de um arraste ou com o diálogo aberto
  const ocupado = useRef(false);
  ocupado.current = movimento !== null || arrastando !== null;

  const carregar = useCallback(async (f: Filtros) => {
    const params = new URLSearchParams();
    if (f.busca.trim()) params.set("busca", f.busca.trim());
    if (f.setor) params.set("setor", f.setor);
    if (f.faixa) params.set("faixa", f.faixa);
    if (f.minhas) params.set("minhas", "true");
    if (f.atencao) params.set("atencao", "true");
    setCarregando(true);
    try {
      const q = await apiFetch<QuadroCRM>(`/crm/quadro${params.size ? `?${params}` : ""}`);
      setQuadro(q);
      setAtualizadoEm(new Date());
      setAgora(Date.now());
      return q;
    } catch (e) {
      setErro(e instanceof ErroApi ? e.message : "Não foi possível carregar o quadro.");
      return null;
    } finally {
      setCarregando(false);
    }
  }, []);

  useEffect(() => {
    if (!lerToken()) {
      window.location.replace("/login");
      return;
    }
    apiFetch<UsuarioAtual>("/auth/me")
      .then(setUsuario)
      .catch(() => setUsuario(null));
  }, []);

  // Cada mudança de filtro recarrega; o leitor de tela ouve quantas empresas ficaram (não na primeira carga)
  useEffect(() => {
    if (!lerToken()) return;
    void carregar(aplicados).then((q) => {
      if (q && !primeiraCarga.current) setAnuncio(`${q.total} empresa(s) no quadro com esses filtros.`);
      primeiraCarga.current = false;
    });
  }, [carregar, aplicados]);

  // Filtros entram sozinhos: seleção e caixas na hora, a busca depois de uma pausa na digitação
  useEffect(() => {
    if (JSON.stringify(filtros) === JSON.stringify(aplicados)) return;
    const soBusca = filtros.busca !== aplicados.busca;
    const t = window.setTimeout(() => setAplicados(filtros), soBusca ? ESPERA_BUSCA_MS : 0);
    return () => window.clearTimeout(t);
  }, [filtros, aplicados]);

  // Atualização automática silenciosa (sem anúncio, sem roubar o foco)
  useEffect(() => {
    const t = window.setInterval(() => {
      if (document.hidden || ocupado.current) return;
      void carregar(aplicados);
    }, ATUALIZAR_A_CADA_MS);
    return () => window.clearInterval(t);
  }, [carregar, aplicados]);

  const podeMover = usuario?.papel === "admin" || usuario?.papel === "vendedor";

  function aoFiltrar(e: FormEvent) {
    e.preventDefault();
    setAplicados(filtros);
  }

  function limparFiltros() {
    setFiltros(FILTROS_VAZIOS);
    setAplicados(FILTROS_VAZIOS);
    document.getElementById("filtro-busca")?.focus();
  }

  function irParaColuna(estado: EstadoProspect) {
    const titulo = document.getElementById(`coluna-${estado}`);
    titulo?.closest("section")?.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "start" });
    titulo?.focus({ preventScroll: true });
  }

  async function aoMover(cartao: CartaoCRM, nome: string, rotuloDestino: string) {
    setMovimento(null);
    setErro("");
    setAnuncio(`${nome} movido para ${rotuloDestino}.`);
    await carregar(aplicados);
    focarCartao(cartao.id);
  }

  async function moverDireto(cartao: CartaoCRM, destino: EstadoProspect) {
    const alvo = cartao.destinos.find((d) => d.estado === destino);
    if (!alvo) {
      setErro(`Não é possível mover ${cartao.nome} para essa coluna à mão.`);
      return;
    }
    if (alvo.motivo_obrigatorio) {
      setMovimento({ cartao, destino }); // pede o motivo no diálogo
      return;
    }
    try {
      const novo = await apiFetch<CartaoCRM>(`/empresas/${cartao.id}/estado`, {
        method: "POST",
        body: JSON.stringify({ origem: cartao.estado, destino, motivo: null }),
      });
      await aoMover(novo, cartao.nome, alvo.rotulo);
    } catch (e) {
      setErro(e instanceof ErroApi ? e.message : "Não foi possível mudar o estado.");
      void carregar(aplicados);
    }
  }

  function aoSoltar(e: DragEvent<HTMLElement>, coluna: ColunaCRM) {
    e.preventDefault();
    setSobre(null);
    const cartao = arrastado.current;
    arrastado.current = null;
    setArrastando(null);
    if (cartao && cartao.estado !== coluna.estado) void moverDireto(cartao, coluna.estado);
  }

  const todos = quadro?.colunas.flatMap((c) => c.cartoes) ?? [];
  const comAtencao = todos.filter((c) => c.problema).length;
  const aRevisar = todos.reduce((soma, c) => soma + (c.mensagens_a_revisar ?? 0), 0);
  const ativos = filtrosAtivos(aplicados);

  return (
    <div className="pagina-larga">
      <h1>CRM</h1>
      <p className="lead">
        Cada coluna é uma etapa do funil. Arraste um cartão ou use “Mover…” para mudar a etapa à mão; a mudança
        fica registrada na linha do tempo da empresa.
      </p>

      <form className="card filtros-crm" onSubmit={aoFiltrar} aria-label="Filtros do quadro">
        <div className="filtro-busca">
          <label htmlFor="filtro-busca">Buscar</label>
          <input
            id="filtro-busca"
            type="text"
            placeholder="nome ou site"
            aria-describedby="dica-filtros"
            value={filtros.busca}
            onChange={(e) => setFiltros({ ...filtros, busca: e.target.value })}
          />
        </div>
        <div>
          <label htmlFor="filtro-setor">Setor</label>
          <select
            id="filtro-setor"
            value={filtros.setor}
            onChange={(e) => setFiltros({ ...filtros, setor: e.target.value })}
          >
            <option value="">Todos</option>
            {Object.entries(ROTULO_SETOR).map(([valor, rotulo]) => (
              <option key={valor} value={valor}>
                {rotulo}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="filtro-faixa">Faixa do score</label>
          <select
            id="filtro-faixa"
            value={filtros.faixa}
            onChange={(e) => setFiltros({ ...filtros, faixa: e.target.value })}
          >
            <option value="">Todas</option>
            <option value="quente">Quente</option>
            <option value="morno">Morno</option>
            <option value="frio">Frio</option>
          </select>
        </div>
        <div>
          <label htmlFor="ordem-cartoes">Ordenar cartões</label>
          <select id="ordem-cartoes" value={ordem} onChange={(e) => setOrdem(e.target.value as Ordem)}>
            <option value="score">Maior score</option>
            <option value="parado">Parado há mais tempo</option>
            <option value="nome">Nome (A–Z)</option>
          </select>
        </div>
        <fieldset className="filtros-caixas">
          <legend className="visually-hidden">Mostrar só</legend>
          <div className="checagem-honestidade">
            <input
              id="filtro-minhas"
              type="checkbox"
              checked={filtros.minhas}
              onChange={(e) => setFiltros({ ...filtros, minhas: e.target.checked })}
            />
            <label htmlFor="filtro-minhas">Só as minhas</label>
          </div>
          <div className="checagem-honestidade">
            <input
              id="filtro-atencao"
              type="checkbox"
              checked={filtros.atencao}
              onChange={(e) => setFiltros({ ...filtros, atencao: e.target.checked })}
            />
            <label htmlFor="filtro-atencao">Só as que precisam de atenção</label>
          </div>
        </fieldset>
        {ativos > 0 && (
          <button type="button" className="secundario" onClick={limparFiltros}>
            Limpar filtros ({ativos})
          </button>
        )}
        <p id="dica-filtros" className="hint dica-filtros">
          Os filtros valem na hora, sem precisar confirmar.
        </p>
      </form>

      <div role="status" aria-live="polite" className={anuncio ? "status" : undefined}>
        {anuncio}
      </div>
      <div role="alert" className={erro ? "status error" : undefined}>
        {erro}
      </div>

      {quadro && (
        <>
          <div className="resumo-crm">
            <p>
              <strong>{quadro.total}</strong> empresa(s) no quadro
              {comAtencao > 0 && (
                <>
                  {" · "}
                  <span className="resumo-atencao">
                    <AlertTriangle size={16} aria-hidden="true" /> {comAtencao} precisa(m) de atenção
                  </span>
                </>
              )}
              {aRevisar > 0 && (
                <>
                  {" · "}
                  <a href="/caixa-aprovacao">
                    <Inbox size={16} aria-hidden="true" /> {aRevisar} mensagem(ns) para revisar
                  </a>
                </>
              )}
            </p>
            <p className="resumo-atualizacao">
              {atualizadoEm && (
                <span className="hint">
                  Atualizado às{" "}
                  {atualizadoEm.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}; atualiza
                  sozinho a cada minuto.
                </span>
              )}
              <button
                type="button"
                className="secundario compacto"
                onClick={() => void carregar(aplicados)}
                aria-disabled={carregando}
              >
                <RefreshCw size={16} aria-hidden="true" /> {carregando ? "Atualizando…" : "Atualizar"}
              </button>
            </p>
          </div>

          {/* Atalhos só para as etapas com empresas; as vazias ficam estreitas no quadro */}
          <nav className="etapas-crm" aria-label="Ir para a etapa">
            <ul>
              {quadro.colunas
                .filter((col) => col.total > 0)
                .map((col) => (
                <li key={col.estado}>
                  <a
                    href={`#coluna-${col.estado}`}
                    onClick={(e) => {
                      e.preventDefault();
                      irParaColuna(col.estado);
                    }}
                  >
                    {col.rotulo} <span className="contagem-etapa">{col.total}</span>
                  </a>
                </li>
                ))}
            </ul>
          </nav>

          <div className="quadro" role="region" aria-label="Quadro do funil" tabIndex={0}>
            {quadro.colunas.map((col) => {
              const vazia = col.total === 0;
              const aceita = arrastando?.destinos.some((d) => d.estado === col.estado) ?? false;
              return (
                <section
                  key={col.estado}
                  className={[
                    "coluna-crm",
                    vazia ? "recolhida" : "",
                    sobre === col.estado ? (aceita ? "alvo-ok" : "alvo-nao") : "",
                  ].join(" ")}
                  aria-labelledby={`coluna-${col.estado}`}
                  onDragOver={(e) => {
                    if (!arrastado.current) return;
                    e.preventDefault();
                    e.dataTransfer.dropEffect = "move";
                    if (sobre !== col.estado) setSobre(col.estado);
                  }}
                  onDragLeave={() => setSobre(null)}
                  onDrop={(e) => aoSoltar(e, col)}
                >
                  <h2 id={`coluna-${col.estado}`} tabIndex={-1}>
                    {col.rotulo} <span className="contagem">({col.total})</span>
                  </h2>
                  {vazia ? (
                    <p className="hint">Nenhuma empresa.</p>
                  ) : (
                    <ol className="cartoes">
                      {ordenar(col.cartoes, ordem).map((c) => (
                        <li key={c.id}>
                          <Cartao
                            cartao={c}
                            agora={agora}
                            podeMover={podeMover}
                            aoArrastar={(cartao) => {
                              arrastado.current = cartao;
                              setArrastando(cartao);
                            }}
                            aoSoltarCartao={() => {
                              arrastado.current = null;
                              setArrastando(null);
                              setSobre(null);
                            }}
                            aoPedirMover={(cartao) => setMovimento({ cartao, destino: null })}
                          />
                        </li>
                      ))}
                    </ol>
                  )}
                  {col.total > col.cartoes.length && (
                    <p className="hint">Mostrando {col.cartoes.length} de {col.total}. Use os filtros.</p>
                  )}
                </section>
              );
            })}
          </div>
        </>
      )}

      {movimento && (
        <MoverEstado
          empresa={movimento.cartao}
          destinos={movimento.cartao.destinos}
          destinoInicial={movimento.destino}
          aoMover={(novo) => {
            const rotulo = movimento.cartao.destinos.find((d) => d.estado === novo.estado)?.rotulo ?? novo.estado;
            void aoMover(novo, movimento.cartao.nome, rotulo);
          }}
          aoConflito={(mensagem) => {
            const id = movimento.cartao.id;
            setMovimento(null);
            setErro(mensagem);
            void carregar(aplicados).then(() => focarCartao(id));
          }}
          aoFechar={() => {
            const id = movimento.cartao.id;
            setMovimento(null);
            focarCartao(id);
          }}
        />
      )}
    </div>
  );
}

interface PropsCartao {
  cartao: CartaoCRM;
  agora: number;
  podeMover: boolean;
  aoArrastar: (c: CartaoCRM) => void;
  aoSoltarCartao: () => void;
  aoPedirMover: (c: CartaoCRM) => void;
}

function Cartao({ cartao: c, agora, podeMover, aoArrastar, aoSoltarCartao, aoPedirMover }: PropsCartao) {
  const dias = diasDesde(c.ultima_atividade, agora);
  const parado = dias !== null && dias >= DIAS_PARADO && !ESTADOS_FINAIS.includes(c.estado);
  const classes = ["cartao-crm", `faixa-${c.faixa ?? "sem"}`, c.problema ? "com-problema" : ""].join(" ");
  return (
    <article
      className={classes}
      aria-labelledby={`nome-${c.id}`}
      draggable={podeMover && c.destinos.length > 0}
      onDragStart={(e) => {
        e.dataTransfer.setData("text/plain", c.id);
        e.dataTransfer.effectAllowed = "move";
        aoArrastar(c);
      }}
      onDragEnd={aoSoltarCartao}
    >
      <h3 id={`nome-${c.id}`}>
        <a href={`/empresas/${c.id}`}>{c.nome}</a>
      </h3>
      {c.dominio && <p className="cartao-dominio">{c.dominio}</p>}
      {c.problema && (
        <p className="alerta-cartao">
          <AlertTriangle size={16} aria-hidden="true" /> Precisa de atenção: {c.problema}
        </p>
      )}
      <dl className="dados-cartao">
        <div className="par">
          <dt>Score</dt>
          <dd>
            {c.score !== null ? (
              <span className={`pill ${c.faixa ?? "neutro"}`}>
                {c.score} · {c.rotulo_faixa ?? "sem faixa"}
              </span>
            ) : (
              "—"
            )}
          </dd>
        </div>
        <div className="par">
          <dt>Acessibilidade</dt>
          <dd>{c.nota_acessibilidade !== null ? `${c.nota_acessibilidade}/100` : "—"}</dd>
        </div>
        <div className="linha-inteira">
          <dt>Próximo passo</dt>
          <dd>{c.proximo_passo}</dd>
        </div>
        <div>
          <dt>Responsável</dt>
          <dd>{c.responsavel ?? "—"}</dd>
        </div>
        {c.ultima_atividade && (
          <div className={parado ? "parado" : undefined}>
            <dt>Última atividade</dt>
            <dd>
              {parado && <Clock size={14} aria-hidden="true" />}
              <time dateTime={c.ultima_atividade}>{tempoRelativo(c.ultima_atividade, agora)}</time>
              {parado && <> (parado)</>}
            </dd>
          </div>
        )}
      </dl>
      <div className="acoes-cartao">
        {(c.mensagens_a_revisar ?? 0) > 0 && (
          <a href="/caixa-aprovacao" className="link-cartao">
            Revisar mensagens<span className="visually-hidden"> de {c.nome}</span>
          </a>
        )}
        {podeMover && c.destinos.length > 0 && (
          <button
            type="button"
            id={`mover-${c.id}`}
            className="secundario compacto"
            onClick={() => aoPedirMover(c)}
          >
            Mover…<span className="visually-hidden"> {c.nome}</span>
          </button>
        )}
      </div>
    </article>
  );
}
