/**
 * Cliente da API do painel. O token fica em sessionStorage (ADR 0002); 401 leva de volta ao login.
 */

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const CHAVE_TOKEN = "slp_token";

export function lerToken(): string | null {
  try {
    return sessionStorage.getItem(CHAVE_TOKEN);
  } catch {
    return null;
  }
}

export function guardarToken(token: string): void {
  try {
    sessionStorage.setItem(CHAVE_TOKEN, token);
  } catch {
    /* armazenamento indisponível */
  }
}

export function sair(): void {
  try {
    sessionStorage.removeItem(CHAVE_TOKEN);
  } catch {
    /* armazenamento indisponível */
  }
  window.location.href = "/login";
}

export class ErroApi extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function apiFetch<T>(caminho: string, init: RequestInit = {}): Promise<T> {
  const token = lerToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");

  let r: Response;
  try {
    r = await fetch(`${API_URL}${caminho}`, { ...init, headers });
  } catch {
    throw new ErroApi(0, "Não foi possível conectar à API. Verifique a conexão e tente novamente.");
  }

  if (r.status === 401) {
    sair();
    throw new ErroApi(401, "Sua sessão expirou. Entre novamente.");
  }
  if (!r.ok) {
    let detalhe: string | undefined;
    try {
      const corpo = await r.json();
      if (typeof corpo?.detail === "string") detalhe = corpo.detail;
    } catch {
      /* resposta sem JSON */
    }
    throw new ErroApi(r.status, detalhe ?? "Não foi possível concluir a ação. Tente novamente.");
  }
  return (await r.json()) as T;
}

// --- Tipos das respostas (espelham apps/api/app/routers) ---

export type EstadoProspect =
  | "NOVO" | "PESQUISANDO" | "AUDITANDO" | "QUALIFICANDO" | "ARQUIVADO" | "MAPEANDO_DECISORES"
  | "PREPARANDO_ABORDAGEM" | "EM_SEQUENCIA" | "SEM_RESPOSTA" | "RESPONDEU" | "NAO_INTERESSADO"
  | "REUNIAO_AGENDADA" | "PROPOSTA_ENVIADA" | "NEGOCIACAO" | "GANHO" | "PERDIDO";

export const ROTULO_ESTADO: Record<EstadoProspect, string> = {
  NOVO: "Novo",
  PESQUISANDO: "Pesquisando",
  AUDITANDO: "Auditando",
  QUALIFICANDO: "Qualificando",
  ARQUIVADO: "Arquivado",
  MAPEANDO_DECISORES: "Mapeando decisores",
  PREPARANDO_ABORDAGEM: "Preparando abordagem",
  EM_SEQUENCIA: "Em sequência",
  SEM_RESPOSTA: "Sem resposta",
  RESPONDEU: "Respondeu",
  NAO_INTERESSADO: "Não interessado",
  REUNIAO_AGENDADA: "Reunião agendada",
  PROPOSTA_ENVIADA: "Proposta enviada",
  NEGOCIACAO: "Negociação",
  GANHO: "Ganho",
  PERDIDO: "Perdido",
};

export interface Empresa {
  id: string;
  nome: string;
  dominio: string | null;
  estado: EstadoProspect;
  fonte: string;
  criado_em: string;
}

export interface Evento {
  id: string;
  tipo: string;
  origem: string;
  mensagem: string;
  ocorrido_em: string;
}

export const ROTULO_SETOR: Record<string, string> = {
  saude: "Saúde",
  educacao: "Educação",
  utilities: "Utilities e concessões",
  ecommerce: "E-commerce e varejo",
  financeiro: "Financeiro",
  outro: "Outro",
};

export interface DossieResumo {
  versao: number;
  setor: string | null;
  resumo: string[];
  criado_em: string;
}

export interface ConfirmacaoDominio {
  mensagem: string;
  candidatos: CandidatoDominio[];
}

export interface CandidatoDominio {
  dominio: string;
  nome_oficial: string;
  evidencia_url: string;
}

export interface PaginaAuditada {
  url: string;
  status: "ok" | "bloqueada" | "tempo_esgotado" | string;
  erro: string | null;
  problemas: number;
  armadilha_de_foco: boolean;
  link_pular_conteudo: boolean | null;
  sem_indicador_de_foco: number;
  rolagem_horizontal_320: boolean | null;
}

export interface AchadoParaLeigos {
  titulo: string;
  impacto_humano: string;
  quem_e_afetado: string[];
  criterio_wcag: string;
  pagina: string;
  trecho_html: string | null;
}

export interface AnaliseAuditoria {
  top3_para_leigos: AchadoParaLeigos[];
  plugin_resolve_parcialmente: string[];
  exige_ajuste_no_codigo: string[];
  indicios_visuais: { tipo: string; descricao: string; pagina: string }[];
  observacao_honestidade: string;
}

export interface AuditoriaResumo {
  id: string;
  criado_em: string;
  nota: number | null;
  totais: Record<string, number>;
  plugins: string[];
  paginas: PaginaAuditada[];
  analise: AnaliseAuditoria | null;
}

export interface EmpresaDetalhe extends Empresa {
  eventos: Evento[];
  dossie: DossieResumo | null;
  auditoria: AuditoriaResumo | null;
  confirmacao_dominio: ConfirmacaoDominio | null;
}

export interface ProspeccaoResposta {
  empresa: Empresa;
  duplicada: boolean;
  na_fila: boolean;
  fila_pausada: boolean;
  mensagem: string;
}

export interface Disjuntores {
  custo: { custo_hoje_brl: string; teto_brl: string; atingido: boolean; mensagem: string };
  apollo?: { creditos_hoje: number; teto: number; atingido: boolean; mensagem: string };
  apify?: { gasto_hoje_usd: string; teto_usd: string; atingido: boolean; mensagem: string };
}

// --- Ficha do Prospect (Tarefa 5) ---

export interface DossieCompleto {
  versao: number;
  criado_em: string;
  resumo: string[];
  descricao: string | null;
  missao: string | null;
  produtos_servicos: string[];
  publicos_atendidos: string[];
  cidade: string | null;
  uf: string | null;
  porte_indicios: string | null;
  mencoes_inclusao: { tema: string; trecho: string; url: string }[];
  sinais: { tipo: string; descricao: string; url: string }[];
  lacunas: string[];
  paginas_lidas: string[];
  tecnologias_site: string[];
  raciocinio_resumido: string | null;
}

export interface Evidencia {
  numero: number;
  titulo: string;
  pagina: string;
  print_indice: number | null;
  caixa: { left: number; top: number; width: number; height: number } | null;
  alt: string;
}

// --- Qualificação (Fase 2, §7.3 Etapa 3) ---

export type FaixaScore = "quente" | "morno" | "frio";

export interface ComponenteScore {
  chave: string;
  rotulo: string;
  valor: number;
  peso: number;
  contribuicao: number;
  justificativa: string;
}

export interface Qualificacao {
  score: number;
  faixa: FaixaScore;
  rotulo_faixa: string;
  proximo_passo: string;
  componentes: ComponenteScore[];
  regra_versao: string;
  criado_em: string;
}

export const COMPONENTES_SCORE = [
  "fit_icp",
  "intencao",
  "gravidade_barreiras",
  "pressao_regulatoria",
  "acessibilidade_decisor",
] as const;

export type ChaveComponente = (typeof COMPONENTES_SCORE)[number];

export const ROTULO_COMPONENTE: Record<ChaveComponente, string> = {
  fit_icp: "Aderência ao perfil de cliente (ICP)",
  intencao: "Sinais de interesse",
  gravidade_barreiras: "Gravidade das barreiras",
  pressao_regulatoria: "Pressão regulatória do setor",
  acessibilidade_decisor: "Acesso ao decisor",
};

export interface ConfigScore {
  pesos: Record<ChaveComponente, number>;
  faixas: { quente: number; morno: number };
}

// --- Decisores (Fase 2, §7.3 Etapa 4) ---

export interface Decisor {
  id: string;
  nome: string;
  cargo: string | null;
  area: string;
  email: string | null;
  email_status: "valido" | "nao_verificado" | "sem_email";
  rotulo_email: string;
  linkedin_url: string | null;
  fonte: string;
  fonte_url: string | null;
}

// --- Sequência (Fase 3, Tarefa 2 — CONSTITUICAO §7.3, Etapas 5-6) ---

export interface Toque {
  dia: number;
  canal: string;
  status: "planejada" | "rascunho";
  conteudo_sugerido: string;
  assunto: string | null;
  corpo: string | null;
  fatos_usados: string[] | null;
  criterios_json: Record<string, number> | null;
  nota: number | null;
  aprovado: boolean | null;
  motivo_critico: string | null;
  tentativas: number | null;
}

export interface Sequencia {
  id: string;
  contato_nome: string;
  contato_area: string;
  persona: string;
  angulo: string;
  achado_titulo: string;
  achado_pagina_url: string;
  gancho_justificativa: string;
  toques: Toque[];
}

export type FunilDetalhado = Record<EstadoProspect, number>;

// --- Caixa de Aprovação (Fase 3, Tarefa 3 — CONSTITUICAO §12.1, item 4; ADR 0014) ---

export type FiltroCaixa = "pendentes" | "aprovados" | "rejeitados" | "enviados";

export interface ItemCaixaAprovacao {
  toque_id: string;
  sequencia_id: string;
  empresa_id: string;
  empresa_nome: string;
  contato_nome: string;
  contato_area: string;
  persona: string;
  angulo: string;
  achado_titulo: string;
  achado_pagina_url: string;
  gancho_justificativa: string;
  dia: number;
  canal: string;
  nota: number | null;
  aprovado_critico: boolean | null;
  motivo_critico: string | null;
  tentativas: number | null;
  assunto: string;
  corpo: string;
  decisao_humana: "aprovado" | "rejeitado" | null;
  assunto_final: string | null;
  corpo_final: string | null;
  percentual_editado: number | null;
  motivo_rejeicao: string | null;
  decidido_por_nome: string | null;
  decidido_em: string | null;
  enviado_em: string | null;
  enviado_por_nome: string | null;
  guardiao_resultado: "aprovado" | "bloqueado" | null;
  guardiao_motivo: string | null;
  guardiao_avaliado_em: string | null;
}

export interface PlacarCaixa {
  meta: number;
  aprovados: number;
  aprovados_dentro_da_meta: number;
  percentual_medio_editado: number | null;
  atingido: boolean;
  pendencias: string[];
}

export interface Ficha {
  empresa: Empresa & { setor: string | null; cidade: string | null; uf: string | null };
  dossie: DossieCompleto | null;
  auditoria: AuditoriaResumo | null;
  evidencias: Evidencia[];
  qualificacao: Qualificacao | null;
  decisores: Decisor[];
  sequencias: Sequencia[];
  destinos?: DestinoEstado[];
  relatorio_disponivel: boolean;
  eventos: Evento[];
  permite_decisor_manual: boolean;
  confirmacao_dominio: ConfirmacaoDominio | null;
  permite_tentar_novamente: boolean;
}

/** Baixa um arquivo protegido por login (o navegador não manda o token em links e imagens comuns). */
export async function baixarArquivo(caminho: string): Promise<Blob> {
  const token = lerToken();
  let r: Response;
  try {
    r = await fetch(`${API_URL}${caminho}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  } catch {
    throw new ErroApi(0, "Não foi possível conectar à API. Verifique a conexão e tente novamente.");
  }
  if (r.status === 401) {
    sair();
    throw new ErroApi(401, "Sua sessão expirou. Entre novamente.");
  }
  if (!r.ok) {
    let detalhe: string | undefined;
    try {
      const corpo = await r.json();
      if (typeof corpo?.detail === "string") detalhe = corpo.detail;
    } catch {
      /* resposta sem JSON */
    }
    throw new ErroApi(r.status, detalhe ?? "Não foi possível baixar o arquivo.");
  }
  return r.blob();
}

// --- Revisão da Fase 1 (critério do §19) ---

export type Veredito = "correto" | "parcial" | "incorreto";

export interface ItemRevisao {
  chave: string;
  rotulo: string;
  pagina: string | null;
  veredito: Veredito | null;
  motivo: string | null;
}

export interface Revisao {
  auditoria_id: string;
  empresa_id: string;
  achados: ItemRevisao[];
  tecnicos: ItemRevisao[];
  textos_honestos: boolean | null;
  completa: boolean;
  atualizado_em: string | null;
}

export interface Placar {
  meta_auditorias: number;
  meta_setores: number;
  meta_percentual: number;
  auditorias_revisadas: number;
  setores: number;
  percentual_correto: number | null;
  promessas_encontradas: number;
  atingido: boolean;
  pendencias: string[];
  lista: {
    empresa_id: string;
    nome: string;
    setor: string | null;
    nota: number | null;
    revisada: boolean;
    percentual: number | null;
  }[];
}

export interface UsuarioAtual {
  id: string;
  nome: string;
  email: string;
  papel: "admin" | "vendedor" | "leitura";
}

// --- Lotes por planilha (Fase 2, §7.2 entrada 2) ---

export type StatusLote = "mapeando" | "aguardando_confirmacao" | "processando" | "concluido" | "cancelado";
export type SituacaoLinha = "nova" | "ja_cadastrada" | "repetida" | "invalida";

export interface LoteResumo {
  id: string;
  nome_arquivo: string;
  status: StatusLote;
  rotulo_status: string;
  total_linhas: number;
  criado_em: string;
  confirmado_em: string | null;
}

export interface LoteDetalhe extends LoteResumo {
  colunas: { indice: number; cabecalho: string }[];
  campos: { campo: string; rotulo: string; coluna: number | null }[];
  mapeamento_origem: "regras" | "ia" | "humano";
  aviso_mapeamento: string | null;
  resumo: {
    total: number;
    novas: number;
    ja_cadastradas: number;
    repetidas: number;
    invalidas: number;
    com_avisos: number;
  } | null;
  previa: {
    numero: number;
    empresa: string | null;
    site: string | null;
    cnpj: string | null;
    situacao: SituacaoLinha;
    rotulo_situacao: string;
    motivo: string | null;
    avisos: string[];
  }[];
  estimativa: { custo_ia_brl: string; creditos_apollo: number; dias_pelos_tetos: number; texto: string } | null;
  progresso: {
    total: number;
    finalizadas: number;
    percentual: number;
    etapas: { chave: string; rotulo: string; quantidade: number }[];
    texto: string;
  } | null;
  empresas: {
    id: string;
    nome: string;
    dominio: string | null;
    estado: EstadoProspect;
    score: number | null;
    problema: string | null;
  }[];
  linhas_ignoradas: { linha: number; motivo: string | null }[];
}

/** Envia um arquivo (multipart). O navegador define o Content-Type com o boundary. */
export async function enviarArquivo<T>(caminho: string, campo: string, arquivo: File): Promise<T> {
  const token = lerToken();
  const corpo = new FormData();
  corpo.append(campo, arquivo);
  let r: Response;
  try {
    r = await fetch(`${API_URL}${caminho}`, {
      method: "POST",
      body: corpo,
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  } catch {
    throw new ErroApi(0, "Não foi possível conectar à API. Verifique a conexão e tente novamente.");
  }
  if (r.status === 401) {
    sair();
    throw new ErroApi(401, "Sua sessão expirou. Entre novamente.");
  }
  if (!r.ok) {
    let detalhe: string | undefined;
    try {
      const j = await r.json();
      if (typeof j?.detail === "string") detalhe = j.detail;
    } catch {
      /* resposta sem JSON */
    }
    throw new ErroApi(r.status, detalhe ?? "Não foi possível enviar o arquivo.");
  }
  return (await r.json()) as T;
}

// --- CRM Kanban (Fase 2, §12.1 item 2) ---

export interface DestinoEstado {
  estado: EstadoProspect;
  rotulo: string;
  motivo_obrigatorio: boolean;
}

export interface CartaoCRM {
  id: string;
  nome: string;
  dominio: string | null;
  estado: EstadoProspect;
  setor: string | null;
  score: number | null;
  faixa: FaixaScore | null;
  rotulo_faixa: string | null;
  nota_acessibilidade: number | null;
  proximo_passo: string;
  responsavel: string | null;
  problema: string | null;
  /** Último evento na linha do tempo (ISO 8601) — para achar quem está parado (ADR 0019). */
  ultima_atividade?: string | null;
  /** Mensagens de dia 0 esperando revisão na Caixa de Aprovação. */
  mensagens_a_revisar?: number;
  destinos: DestinoEstado[];
}

export interface ColunaCRM {
  estado: EstadoProspect;
  rotulo: string;
  total: number;
  fase_3: boolean;
  cartoes: CartaoCRM[];
}

export interface QuadroCRM {
  colunas: ColunaCRM[];
  total: number;
}

export interface Funil {
  prospects: number;
  qualificados: number;
  com_decisores: number;
  reunioes: number;
}

// --- Caixas de envio conectadas (Mensageiro/Guardião — ADR 0016, retomada da Fase 3, Tarefa 4) ---

export interface CaixaEnvio {
  id: string;
  email: string;
  nome_remetente: string;
  ativa: boolean;
  limite_diario: number;
  conectada_em: string;
  erro_verificacao: string | null;
}

// --- Disjuntores de envio e "Pausar tudo" (CONSTITUICAO §13; ADR 0016, Tarefa 4) ---

/** Chave "Envio automático" (ADR 0020): ligada, o worker envia sozinho as mensagens aprovadas. */
export interface EnvioAutomatico {
  ligado: boolean;
  alterado_em: string | null;
  alterado_por_nome: string | null;
  dentro_da_janela: boolean;
  proxima_janela: string;
  aprovadas_aguardando: number;
}

export interface EstadoOperacao {
  pausado: boolean;
  motivo: string | null;
  pausado_em: string | null;
  pausado_por_nome: string | null;
  origem: "manual" | "spam_reportado" | "disjuntor_bounce" | null;
}
