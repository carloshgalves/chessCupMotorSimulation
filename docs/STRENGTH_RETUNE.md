# Reajuste dos motores já homologados

Registrado em 25/12/2026, por ordem do mantenedor, antes de qualquer medição desta ronda, e emendado no mesmo dia, antes de qualquer posição de confirmação. A emenda está descrita abaixo. Cobre os 27 motores homologados antes do [critério atual](STRENGTH_EQUIVALENCE.md) que não o cumpriram no diagnóstico: 15 inconclusivos e 12 reprovados. As margens não mudam. O registro mantém a receita atual de cada motor até o mantenedor aprovar outra. O texto normativo está em `RETUNE`, no [código](../src/chesssim/strength_retune.py), com SHA-256 próprio.

## O ajuste foi calculado antes de lançar

1. **Curva de força.** As escadas de 18 jogadores (13.449 posições) mostram quanto a perda do motor muda com o orçamento. Acima de 100 mil nós, dobrar o orçamento reduz a perda em 0,11 ponto na abertura, 0,12 no meio-jogo e 0,08 no final. A diferença entre jogadores é pequena.
2. **Força do jogador.** Um modelo de efeitos aleatórios junta as três fases de 51 jogadores. Ele reduz o peso das medições com poucas posições. Nos 18 jogadores com confirmação separada, o erro excedente por fase caiu de 0,15, 0,28 e 0,32 para 0,09, 0,20 e 0,10, e 96% dos desvios ficaram dentro do intervalo previsto de 95%.
3. **Orçamento por fase.** É o ponto da curva em que a perda do motor iguala a do jogador. O [plano](evidence/strength-equivalence-retune-plan.json) traz o valor, o desvio esperado e a incerteza de cada fase.

## Por que o perfil de estilo não muda

Em 14 jogadores e cinco variantes, nenhuma mudou a concordância com os lances além do erro de medição. Entre os 33 motores do registro, a diferença verdadeira de estilo é estimada em 0,3 ponto percentual, bem menor que o erro de cada medição isolada. Os limites de estilo não cumpridos vêm do tamanho da amostra, e a amostra maior é o remédio.

## A emenda: nenhum motor fraco demais

As primeiras medições do treino mostraram os motores mais fracos do que o modelo previa: em média 0,37 ponto no meio-jogo (20 jogadores) e 0,09 na abertura (27). A regra original dava peso demais ao modelo e deixaria parte dessa fraqueza por corrigir. As duas filas foram canceladas antes da confirmação e quatro regras mudaram:

1. **Correção centrada no que foi medido.** O desvio médio visto no treino de todos os jogadores entra na conta de cada um. No final, com menos de 8 jogadores medidos, a medição do próprio jogador decide quase sozinha.
2. **Teto maior na abertura.** Passa de 5 para 10 milhões de nós. Com 20 milhões, o ensaio gastou 25 a 30 segundos por lance num computador lento, demais para partidas de 10 minutos. O motor não economiza tempo quando tem um limite de nós. Acima de 5 milhões a curva é uma extrapolação, e a confirmação mede o resultado de verdade. Para homologar uma receita acima de 5 milhões, o limite do produto em `qualified_runtime` também precisa mudar.
3. **Trava contra fraqueza.** Nenhum motor passa se, em alguma fase, a diferença média ficar abaixo de -0,5. A margem de 1,0 do critério continua valendo para o lado forte.
4. **Treino aproveitado.** As posições já medidas continuam valendo, porque o painel, a receita e os motores são os mesmos. O plano fixa o resumo criptográfico dessas linhas.

## A ronda

- **Treino:** até 900 posições por fase corrigem o orçamento uma única vez.
- **Confirmação:** até 1.200 posições por fase, nunca medidas, de partidas que não entram no treino. O intervalo é de 95%, por ser a segunda tentativa.
- **Origem das partidas:** calibrações antigas já passaram por muitas delas. As partidas intocadas têm preferência, as de TEST antigo nunca confirmam, e o relatório traz a contagem.

## Limite conhecido

Mesmo com 10 milhões de nós, a previsão deixa a abertura de Kasparov cerca de 0,4 ponto mais fraca, a de Anand 0,3 e as de Carlsen, Grischuk, Karpov, Kramnik e Topalov 0,2.

Uma aprovação continua exigindo a [revisão de conversão e defesa](CONVERSION_DEFENSE.md) e a aprovação expressa do mantenedor.
