# ADR 0019 — Endurecer os jobs automáticos, retomar empresas travadas e tornar o CRM mais útil

**Data:** 08/12/2026 · **Status:** aceita

## Contexto

Marcos pediu uma revisão do projeto em busca de erros, uma automação melhor e um CRM mais fácil de usar.
As suítes estavam verdes, mas a leitura do código dos crons da ADR 0018 achou falhas que os testes não
cobriam:

1. **Timeout padrão do arq (300 s).** Nenhum job do worker principal declarava `timeout`.
   - O `processar_empresa` emenda o Auditor com IA, o Qualificador, o relatório e o Mapeador. Só a
     verificação no Apify pode levar 150 s, então o job podia ser cortado no meio.
   - Os catch-ups de vários prospects também eram cortados no meio.
2. **Um erro travava o lote inteiro, para sempre.**
   - `_gerar_sequencias` e `_mapear` só tratavam os tetos de custo e crédito.
   - Um `ErroIA` permanente (por exemplo, uma resposta fora do formato) na primeira empresa em ordem
     alfabética derrubava o job a cada 30 min, e as demais nunca eram processadas.
3. **Sequência órfã.**
   - Se o Redator ou o Crítico falhavam depois de o Estrategista gravar a `sequencia`, o contato ficava
     com uma sequência sem o texto do dia 0.
   - `_ja_tem_sequencia` passava a dizer "já tem", então ele nunca mais era gerado e nunca aparecia na
     Caixa de Aprovação.
4. **Corrida entre o cron de decisores e o pipeline.** O cron escolhia empresas em `MAPEANDO_DECISORES`
   sem o evento final do mapeamento, o que incluía as que o `processar_empresa` estava mapeando naquele
   momento ou havia adiado por falta de crédito. As duas buscas podiam gastar crédito do Apollo em dobro.
5. **Linha do tempo poluída.** `dominio_suprimido` e `contato_suprimido` eram gravados de novo a cada
   rodada do cron, 48 vezes por dia.
6. **Nada retomava quem travava no começo do pipeline.**
   - O `slp_workers.cli retomar` existia, mas só rodava se alguém entrasse por SSH.
   - Uma empresa cujo job sumiu (worker reiniciado, tempo esgotado) ficava em
     PESQUISANDO/AUDITANDO indefinidamente.
7. **CRM.**
   - O próximo passo de PREPARANDO_ABORDAGEM ainda dizia "Aguarda a Fase 3", e EM_SEQUENCIA caía no
     padrão "Aguarda a Fase 3", mesmo com a Fase 3 no ar.
   - O quadro ficava preso em 960 px: 3 colunas e meia visíveis de 16.
   - Os filtros exigiam clicar em "Filtrar".
   - Não havia como achar quem precisava de atenção ou estava parado, e o quadro não se atualizava sozinho.

## Decisão

### Worker

- **Timeouts explícitos** (`workers/slp_workers/main.py`):
  - `processar_empresa`: 15 min;
  - crons de 15 min: 13 min;
  - crons de 30 min: 27 min.

  O timeout fica sempre abaixo do intervalo, para duas rodadas nunca se sobreporem.
- **Prazo por rodada:** `_mapear` e `_gerar_sequencias` recebem um prazo 4 min antes do timeout e param
  de pegar prospect novo em vez de serem cortados no meio. O CLI manual roda sem prazo.
- **Uma falha não segura o lote.**
  - `_mapear` captura `ErroIA` (além de Apollo e Apify), grava `mapeamento_falhou` e segue para a
    próxima empresa.
  - A `Sequencia` isola a falha por contato: desfaz a sequência parcial, registra o gasto em
    `acoes_agentes` (regra 5) e grava `sequencia_falhou`.
- **Limite de tentativas**, para não queimar orçamento num erro permanente:
  - 3 falhas por contato na sequência;
  - 3 falhas por empresa no mapeamento pelo cron.

  Pela ficha ("Tentar novamente"), o mapeamento continua possível.
- **Sequência órfã antiga é refeita.** Uma sequência sem texto no dia 0 há mais de 1 h (bem acima do
  timeout) é desfeita e gerada de novo. Se a tarefa é cancelada (timeout ou worker parando), a sequência
  parcial é desfeita na hora.
- **O cron de decisores pula quem tem `processar_empresa` vivo** no Redis: na fila, adiado ou rodando.
- **Eventos de supressão uma vez só** por empresa ou contato.
- **Retomada automática** (`workers/slp_workers/orchestrator/catchup.py`, cron a cada 30 min). Recoloca
  na fila empresas em NOVO/PESQUISANDO/AUDITANDO quando:
  - não têm job vivo no Redis, nem do pipeline nem da auditoria (a fila da auditoria pode levar horas,
    e o job continua lá);
  - o último evento não espera uma pessoa e repetir resolve. Ficam de fora a confirmação de site, o
    domínio de outra empresa, a auditoria bloqueada (respeita o robots.txt, regra 7), o teto de custo e
    a configuração do score inválida;
  - estão paradas há 1 h, ou há 6 h depois de uma falha passageira (site fora do ar, erro de IA,
    auditoria que estourou o tempo);
  - foram retomadas automaticamente no máximo 2 vezes. Depois disso, fica para o "Tentar novamente".

  Cada retomada vira o evento `retomada_automatica` na linha do tempo. A retomada só enfileira
  `processar_empresa`: o custo fica sob os mesmos tetos, e nada é enviado.

### API e painel

- **Próximo passo real a partir da abordagem:**
  - "Revisar N mensagem(ns) na Caixa de Aprovação";
  - "N aprovada(s), aguardando envio";
  - "Gerando as mensagens (automático)";
  - passos próprios para EM_SEQUENCIA, SEM_RESPOSTA, RESPONDEU e NAO_INTERESSADO.
- **`/crm/quadro`** ganha o filtro `atencao=true` e, em cada cartão, `ultima_atividade` e
  `mensagens_a_revisar`.
- **`sequencia_falhou` aparece como problema no cartão**, mas não oferece "Tentar novamente": o worker
  já tenta sozinho, e reenfileirar `processar_empresa` em PREPARANDO_ABORDAGEM não faz nada.
- **Tela do CRM:**
  - quadro na largura toda;
  - filtros aplicados na hora (a busca espera uma pausa na digitação), com "Limpar filtros" e o filtro
    "Só as que precisam de atenção";
  - ordenação por score, por parado há mais tempo ou por nome;
  - resumo com quantas empresas precisam de atenção e o link para as mensagens a revisar;
  - atalhos para as etapas com empresas (levam o foco para a coluna);
  - colunas vazias estreitas, cabeçalho da coluna fixo ao rolar;
  - "Última atividade" em cada cartão, com "(parado)" escrito por extenso após 7 dias;
  - atualização silenciosa a cada minuto, que não roda durante um arraste nem com o diálogo aberto;
  - botão "Atualizar".

  Tudo segue a WCAG 2.2 AA (regra 6): status sempre em texto além da cor, foco gerenciado, anúncio em
  região `status` só quando o usuário muda filtros, e o axe roda nos testes.

## O que não muda

- **O Mensageiro continua só manual** (ADR 0016, não reaberta).
- **Nenhum estado novo no §7.1.**
- **Nenhum preço, texto de abordagem ou regra do Crítico ou do Guardião mudou.**

## Consequências

- **Menos SSH:** quem trava no começo do pipeline volta sozinho, até 2 vezes.
- **Gasto de IA limitado em falhas repetidas:** no máximo 3 tentativas por contato ou empresa.
- **Nova coluna no espelho do worker:** `empresas.criado_em` (a coluna já existia no banco, criada pela
  API), usada para empresas ainda sem eventos. Não precisa de migração.
