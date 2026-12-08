# CLAUDE.md — Instruções para agentes de código

Você está trabalhando na **SL Prospecta**, o departamento de SDR autônomo da Sinal Link Acessibilidade.
A fonte da verdade é o arquivo `CONSTITUICAO.md`. Leia as seções relevantes antes de implementar algo novo.
Em caso de conflito, a Constituição vence este arquivo.

## O produto em uma frase
Recebe o nome ou o site de uma empresa (ou uma planilha), pesquisa, audita a acessibilidade real do site,
qualifica pelo ICP, encontra decisores, escreve uma abordagem humana baseada em evidência, conversa,
agenda e gera proposta — com o vendedor acompanhando tudo num CRM visual.

## Regras que você nunca quebra
1. **Honestidade técnica (§2.2):** nenhum texto gerado pode dizer que o plugin torna um site "100% acessível"
   ou garante conformidade legal. Auditorias automáticas detectam apenas parte das barreiras.
2. **Evidência antes de argumento (§2.1):** nenhuma mensagem é enviada sem um achado real da auditoria.
3. **Nada sai sem Crítico + supressão (§9.4, §15):** todo envio passa pelo agente Crítico e pela lista de supressão.
4. **Agentes não escrevem no banco (§6):** devolvem JSON validado ao orquestrador, que persiste.
5. **Toda ação de IA é registrada** em `acoes_agentes` (modelo, tokens, custo, raciocínio resumido).
6. **Acessibilidade em casa (§2.8):** toda interface segue WCAG 2.2 AA — rótulos, foco visível, contraste,
   navegação por teclado, status nunca indicado só por cor.
7. **Sem raspagem que viole termos de uso:** nada de automação no LinkedIn. Respeite `robots.txt` e 1 req/s por domínio.
8. **A IA nunca inventa preço:** propostas usam só a tabela de preços em `config`.
9. **Segredos nunca no repositório.** Use `.env` (local/VPS) e GitHub Secrets (CI).

## Mapa do repositório
| Caminho | O que é |
|---|---|
| `apps/api` | FastAPI (Python 3.12): rotas, autenticação, governança, webhooks. Migrações Alembic em `migrations/` |
| `apps/web` | Next.js (App Router, TypeScript): painel, CRM, microsite, proposta web |
| `workers/` | Workers Python com fila Redis (arq): orquestrador, agentes, auditoria, envio, documentos |
| `packages/prompts` | Prompts versionados por agente (`<agente>.md`) — prompts são código |
| `packages/schemas` | Esquemas JSON de entrada/saída dos agentes |
| `packages/knowledge` | Base regulatória e biblioteca de objeções (resumos próprios) |
| `templates/` | Modelos HTML de relatório, microsite e proposta |
| `infra/` | Caddyfile, scripts de setup da VPS, deploy com rollback, backup |
| `docs/decisoes` | ADRs — registre toda decisão arquitetural relevante |

## Comandos
```bash
cp .env.example .env                      # preencha os valores
docker compose up -d --build              # sobe tudo localmente
docker compose exec api alembic upgrade head
docker compose exec api python -m app.cli create-admin --email voce@exemplo.com --name "Seu Nome"

# testes da API (sem Docker)
cd apps/api && pip install -r requirements-dev.txt && pytest
# web
cd apps/web && npm install && npm run dev
```

## Convenções
- Código, nomes de variáveis e commits técnicos em **inglês**; interface, prompts de cliente e documentação em **português**.
- Conventional Commits (`feat:`, `fix:`, `chore:`...). PRs pequenos. `main` protegida.
- Toda saída de agente: modelo Pydantic + campo `raciocinio_resumido`.
- Modelos padrão: `claude-haiku-5-5` (triagem), `claude-sonnet-5-5` (análise), `claude-opus-5-5` (estratégia, redação, proposta).
  Sempre configuráveis, nunca fixos no código de negócio.
- Novo prompt ou alteração de prompt → rodar os evals (`tests/evals`, a partir da Fase 3).
- Estados do prospect seguem exatamente a máquina de estados do §7.1. Não crie estados novos sem emendar a Constituição.

## Fase atual
**Fase 3 — Abordagem com aprovação humana** (§19): Prompts versionados (guia de voz, Estrategista, Redator,
Crítico) em `packages/prompts` com evals de 30 prospects de referência (`tests/evals`); geração da sequência
de 6 toques por persona; Caixa de Aprovação (editar em linha, aprovar, rejeitar com motivo, marcar como
enviada).
**Mensageiro/Guardião retomados (ADR 0016, supera parte da ADR 0014) — em andamento, 4 tarefas:**
1. Caixa conectada por OAuth do Gmail (`caixas_envio`) — feito. Nenhum e-mail é enviado por aqui ainda; a
   Caixa de Aprovação continua exatamente como está até a Tarefa 3. O limite diário de uma caixa já
   conectada é ajustável a qualquer momento pelo painel (`/caixas-envio` → "Editar"), para a rampa do
   aquecimento (`infra/EMAIL-WARMUP.md` §5) sem precisar reconectar.
2. Guardião — feito. Regras (supressão, máx. 1 link no dia 0) bloqueiam sem gastar IA; passando, o agente
   `guardiao` (claude-haiku-5-5) checa identificação/opt-out/tom/honestidade no texto final aprovado (que
   pode ter sido editado — reavalia se o vendedor reaprovar). Roda "a seco" via
   `python -m slp_workers.cli avaliar-guardiao`; só grava `toques.guardiao_*`, exibido na Caixa de Aprovação.
   Ainda não envia nada.
3. Mensageiro — feito. Para um toque aprovado, roda o Guardião se ainda faltar, escolhe a caixa ativa com
   menos envios hoje e ainda dentro do limite diário (rodízio), renova o token e envia pela Gmail API;
   grava `envios` e `Toque.enviado_em`, e replica a transição preparando_abordagem → em_sequencia que
   `marcar_enviado` já fazia. Dispara manualmente via `python -m slp_workers.cli enviar` — **sem job
   periódico automático** até a Tarefa 4 existir (disjuntores/"Pausar tudo"); ver ADR 0016. "Marcar como
   enviada" continua na Caixa de Aprovação como fallback manual (sem caixa conectada, ou envio falhou).
4. Disjuntores de envio — feito. Bounce automático: um cron do worker (a cada 15min) lê `gmail.readonly`
   em cada caixa ativa, soma devoluções contra os envios das últimas 24h e, acima de 3% (CONSTITUICAO
   §13), pausa tudo; cada devolução também suprime o endereço que rejeitou (§15.1). Reclamação de spam é
   só manual por ora (sem Postmaster Tools/Leitor de Respostas — lacuna aceita na ADR 0016): botão
   "Reportar reclamação de spam" no painel, mesmo efeito do botão vermelho "Pausar tudo", sempre visível
   para qualquer pessoa logada. Só um admin retoma, depois de investigar. Estado em `config` (chave
   "operacao"); também pelo terminal: `python -m slp_workers.cli pausar "motivo"` / `retomar-envio`.

As 4 tarefas da ADR 0016 fecharam em 21/11/2026, com a primeira caixa real conectada e testada de ponta a
ponta (`marcos@prospeccao.acessibilizardigital.com.br`, envio real confirmado). Depois desse teste, nova
tarefa pequena (ADR 0017): o Redator agora inclui, quando `API_PUBLIC_BASE_URL` está configurada, um link
público para o relatório da empresa (`/diagnostico/{slug}`, tabela `microsites` — fatia mínima do que a
CONSTITUICAO §17 já reserva para a Fase 5). Sem essa variável, nada muda — o Redator escreve sem link,
como sempre.

**Automação dos pontos de parada (22/11/2026):** ficha ganhou "Confirmar site oficial" (quando o
Pesquisador acha mais de um candidato) e "Tentar novamente" (falhas recuperáveis: site indisponível,
erro de conexão, teto de custo etc.) — ambos disponíveis em qualquer estado, não só na janela de
acompanhamento ao vivo. Separadamente (ADR 0018): qualificação, mapeamento de decisores, geração de
sequência e geração do mini-relatório em PDF rodam sozinhos num cron a cada 15-30min (antes, só via
`slp_workers.cli` manual) — todos idempotentes, sem risco de loop de falha, já param nos tetos de
custo/crédito existentes. O Mensageiro continua disparando só manualmente (decisão da ADR 0016, não
reaberta), mas agora respeita a janela de horário do §9.1 mesmo no disparo manual.

**Revisão e endurecimento (08/12/2026, ADR 0019):** jobs do worker com timeout explícito (o padrão de
300s do arq cortava o pipeline e os catch-ups no meio); uma falha de IA numa empresa/contato não trava
mais o lote (no máximo 3 tentativas cada); sequência pela metade é desfeita em vez de ficar órfã; o cron
de decisores pula quem tem `processar_empresa` vivo (evita crédito do Apollo em dobro). Novo cron
`retomar_travadas_job` (`orchestrator/catchup.py`) recoloca na fila quem travou em NOVO/PESQUISANDO/
AUDITANDO — nunca com job vivo, nunca o que espera uma pessoa, no máximo 2 vezes por empresa. CRM: quadro
na largura toda, filtros na hora, "Só as que precisam de atenção", ordenação, atalhos de etapa, última
atividade/"parado", atualização a cada minuto e próximo passo real da Fase 3 (Caixa de Aprovação).

**Envio automático (08/12/2026, ADR 0020 — reabre o "Mensageiro só manual" da ADR 0016):** chave
"Envio automático" em `config` (chave `envio_automatico`), **nasce desligada** e só um admin liga ou
desliga, em `/caixas-envio`. Ligada, o cron `enviar_aprovados_job` (a cada 15min) passa as aprovadas, na
ordem de aprovação, pelo mesmo `Mensageiro.executar` do disparo manual. Envia no máximo 5 por rodada
(`ENVIO_MAX_POR_RODADA`) e só na janela do §9.1. Não roda com "Pausar tudo". O Mensageiro, nos dois
caminhos, agora confere opt-out e supressão (e-mail e domínio) na hora do envio, mesmo com o Guardião já
aprovado. A Caixa de Aprovação mostra se aprovar envia ou não.

Critério para avançar: 50 e-mails aprovados por Marcos com menos de 20% de texto alterado.
Fase 2 concluída em 18/11/2026 (lote de 100, score e decisores coerentes — ver ADR 0015).
Próxima: **Fase 4 — Conversa, agenda e painel**. Não antecipe funcionalidades de fases futuras sem pedido explícito.
