# ADR 0020 — Envio automático das mensagens aprovadas, atrás de uma chave que nasce desligada

**Data:** 08/12/2026 · **Status:** aceita · **Reabre:** o ponto "Mensageiro só manual" da ADR 0016
(mantido nas ADRs 0018 e 0019)

## Contexto

Marcos perguntou se uma mensagem aprovada na Caixa de Aprovação deveria seguir sozinha para o cliente.
Hoje não segue. A ADR 0016 deixou o Mensageiro só no disparo manual
(`python -m slp_workers.cli enviar`) até existirem os disjuntores de envio (Tarefa 4). Os disjuntores
existem desde 21/11/2026:

- bounce acima de 3% pausa tudo;
- "Reportar reclamação de spam";
- "Pausar tudo".

Com eles no ar, depender de alguém entrar por SSH só atrasa um envio que já foi aprovado por uma pessoa.
Marcos pediu para implementar o envio automático com a chave desligada.

A leitura do Mensageiro achou uma lacuna: a lista de supressão e o opt-out do contato só eram conferidos
pelo Guardião. Um endereço suprimido **depois** de o Guardião aprovar o texto ainda podia receber o
e-mail. Os casos são:

- uma devolução de outra mensagem (bounce);
- um pedido de descadastro;
- uma supressão manual.

Isso fere a regra 3 do CLAUDE.md e o §15. Com envio automático, o risco cresce, porque não há mais uma
pessoa rodando o comando e olhando.

## Decisão

- **Chave "Envio automático"** em `config` (chave `envio_automatico`, valor
  `{"ligado", "alterado_em", "alterado_por"}`).
  - Fica separada de `operacao`, porque "Retomar envio" reescreve `operacao` e apagaria a escolha.
  - **Nasce desligada.**
  - **Só um admin liga ou desliga**, em `/caixas-envio`, pelo `PUT /operacao/envio-automatico`.
    Qualquer pessoa logada vê a situação (`GET`).
  - Ligar pede confirmação e diz quantas mensagens aprovadas vão começar a sair.
- **Cron `enviar_aprovados_job`** no worker, a cada 15 min (minutos 2, 17, 32 e 47), com timeout de
  13 min. Cada rodada faz o seguinte:
  - não faz nada com a chave desligada, com a operação pausada ou fora da janela do §9.1 (terça a
    quinta, 8h–10h30 e 14h–16h, horário de Brasília);
  - pega os toques aprovados, ainda não enviados, do canal e-mail, que o Guardião não bloqueou;
  - vai na ordem de aprovação (`decidido_em`);
  - envia **no máximo 5 por rodada** (`ENVIO_MAX_POR_RODADA`), para espalhar os envios pela janela em
    vez de mandar tudo de uma vez às 8h;
  - passa cada toque pelo mesmo `Mensageiro.executar` do disparo manual, com todas as travas: pausa,
    janela, Guardião (roda se faltar), supressão, rodízio de caixas dentro do limite diário,
    gravação em `envios` e transição para EM_SEQUENCIA;
  - para na hora se ficar sem caixa com limite, se a operação for pausada no meio ou se sair da
    janela.
- **Supressão conferida na hora do envio, nos dois caminhos (manual e automático).** O Mensageiro
  confere, antes de enviar:
  - o opt-out do contato;
  - o e-mail na `supressao`;
  - o domínio na `supressao`.

  Se algum bater, o toque fica `guardiao_resultado = "bloqueado"` com o motivo, aparece assim na Caixa
  de Aprovação e grava `envio_bloqueado` na linha do tempo. Não gasta IA.
- **Painel.**
  - `/caixas-envio` ganha a seção "Envio automático" com a situação em texto (não só cor), as
    aprovadas aguardando envio, a próxima janela e quem alterou por último.
  - A Caixa de Aprovação mostra um resumo: com a chave desligada, "Aprovar não envia"; ligada,
    "Aprovadas saem sozinhas".
  - Tudo segue a WCAG 2.2 AA, com o foco gerenciado na confirmação e o axe nos testes.

## O que não muda

- **Nenhuma mensagem sai sem aprovação humana.** O envio automático só pega o que alguém aprovou na
  Caixa de Aprovação (Fase 3).
- **O disparo manual continua igual** (`slp_workers.cli enviar`), assim como "Marcar como enviada".
- **Nenhum estado novo no §7.1.** Nenhum texto, prompt ou regra do Crítico ou do Guardião mudou.

## Consequências

- **Aprovar passa a significar enviar, depois que um admin liga a chave.** Quem aprova precisa saber
  disso, e por isso o aviso aparece na Caixa de Aprovação.
- **Na rampa de aquecimento** (`infra/EMAIL-WARMUP.md`), o ritmo continua sendo o limite diário de
  cada caixa. O teto de 5 por rodada só distribui os envios ao longo do dia.
- **Nova coluna no espelho do worker:** `toques.decidido_em` (a coluna já existia no banco). Não
  precisa de migração.
