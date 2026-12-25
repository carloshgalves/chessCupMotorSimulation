# Reajuste dos motores já homologados

Registrado em 25/12/2026, por ordem do mantenedor, antes de qualquer medição desta ronda. Cobre os 27 motores homologados antes do [critério atual](STRENGTH_EQUIVALENCE.md) que não o cumpriram no diagnóstico: 15 inconclusivos e 12 reprovados. As margens não mudam. O registro mantém a receita atual de cada motor até o mantenedor aprovar outra. O texto normativo está em `RETUNE`, no [código](../src/chesssim/strength_retune.py), com SHA-256 próprio.

## O ajuste foi calculado antes de lançar

1. **Curva de força.** As escadas de 18 jogadores (13.449 posições) mostram quanto a perda do motor muda com o orçamento. Acima de 100 mil nós, dobrar o orçamento reduz a perda em 0,11 ponto na abertura, 0,12 no meio-jogo e 0,08 no final. A diferença entre jogadores é pequena.
2. **Força do jogador.** Um modelo de efeitos aleatórios junta as três fases de 51 jogadores. Ele reduz o peso das medições com poucas posições. Nos 18 jogadores com confirmação separada, o erro excedente por fase caiu de 0,15, 0,28 e 0,32 para 0,09, 0,20 e 0,10, e 96% dos desvios ficaram dentro do intervalo previsto de 95%.
3. **Orçamento por fase.** É o ponto da curva em que a perda do motor iguala a do jogador. O [plano](evidence/strength-equivalence-retune-plan.json) traz o valor, o desvio esperado e a incerteza de cada fase.

## Por que o perfil de estilo não muda

Em 14 jogadores e cinco variantes, nenhuma mudou a concordância com os lances além do erro de medição. Entre os 33 motores do registro, a diferença verdadeira de estilo é estimada em 0,3 ponto percentual, bem menor que o erro de cada medição isolada. Os limites de estilo não cumpridos vêm do tamanho da amostra, e a amostra maior é o remédio.

## A ronda

- **Treino:** até 900 posições por fase corrigem o orçamento uma única vez.
- **Confirmação:** até 1.200 posições por fase, nunca medidas, de partidas que não entram no treino. O intervalo é de 95%, por ser a segunda tentativa.
- **Origem das partidas:** calibrações antigas já passaram por muitas delas. As partidas intocadas têm preferência, as de TEST antigo nunca confirmam, e o relatório traz a contagem.

## Limite conhecido

O teto de 5 milhões de nós não alcança a abertura de Anand, Karpov, Kasparov, Smyslov e Topalov. O motor deve ficar entre 0,2 e 0,4 ponto mais fraco que eles nessa fase, dentro da margem de 1,0.

Uma aprovação continua exigindo a [revisão de conversão e defesa](CONVERSION_DEFENSE.md) e a aprovação expressa do mantenedor.
