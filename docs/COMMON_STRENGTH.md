# Prova de força comum

Registrada em 26/12/2026, a pedido do mantenedor, antes de qualquer partida da prova.

## Por que existe

O [critério de força](STRENGTH_EQUIVALENCE.md) compara cada motor só com o próprio jogador, com margem de 0,5 ponto. Dois motores aprovados podem ficar longe um do outro. No primeiro campeonato com os 49 motores, a pontuação acompanhou o tempo de cálculo por lance, sem relação visível com o pico histórico. Esta prova mede todos na mesma escala.

## Como funciona

- **Partidas:** 160 por motor. São 40 aberturas de quatro lances, com brancas e com pretas, contra dois adversários. Todos os motores jogam exatamente as mesmas.
- **Adversários:** o perfil Simple com 400 mil nós (leve) e com 3 milhões de nós (pesado), ambos com profundidade 24. Dois níveis evitam que um motor muito forte ou muito fraco fique sem medida.
- **Sem livro e sem relógio:** o motor usa o seu perfil e os seus limites de cálculo. O repertório não conta.
- **Escala:** o resultado é um Elo relativo ao adversário leve. Não é Elo da FIDE. O intervalo é de 99%, calculado por reamostragem das aberturas.

## Comparação com a história

A prova compara pares com pelo menos 50 pontos de diferença no pico oficial da FIDE e com picos a 20 anos ou menos um do outro, porque o Elo de épocas distantes não é comparável. Há **inversão** quando o jogador historicamente superior mede menos e o intervalo de 99% da diferença fica todo abaixo de zero. Jogadores sem pico na época das listas da FIDE entram na escala, mas não nos pares.

Os picos foram lidos na Wikipedia e estão no [plano](evidence/common-strength-plan.json).

## O que a prova não faz

Não aprova, não reprova e não altera nenhum motor. O relatório sai sempre como `REQUIRES_HUMAN_REVIEW`. O critério de força continua igual. Uma inversão pede análise da receita antes de homologar ou manter o motor.

Limites conhecidos:

- Os adversários são do mesmo programa (Rodent). A escala mede força entre motores Rodent.
- Receitas acima de 5 milhões de nós são recusadas até o limite do produto mudar.

## Quem entra

O plano inicial tem 25 motores com receita aprovada no critério: 16 homologados pela nova estratégia, 6 antigos que passam nele e 3 aprovados na força ainda sem homologação (Chigorin, Judit Polgar e Najdorf). Os 27 em reajuste entram quando tiverem a receita nova, para não medir receitas que vão mudar.

## Como lançar

Criar `docs/evidence/common-strength-launch.json` no ramo `feat/strength-equivalence`, com a lista `players`. Só esse arquivo inicia o workflow. Se o tempo de uma máquina acabar, o segundo segmento retoma as partidas que faltam.
