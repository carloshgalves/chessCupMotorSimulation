# Validação cruzada para jogadores com poucas partidas

Registrada em 25/12/2026, por ordem do mantenedor, antes de qualquer medição desta ronda. Cobre Morphy e Staunton, que terminaram o [reajuste individual](STRENGTH_REVISION.md) sem aprovação. As margens do [critério](STRENGTH_EQUIVALENCE.md) não mudam. O texto normativo está em `CROSSFIT`, no [código](../src/chesssim/strength_crossfit.py), com SHA-256 próprio.

## Por que os dois não passaram

| Jogador | Força média | Intervalo | Outro motivo |
|---|---|---|---|
| Morphy | -0,02 | -0,58 a +0,63 | 88,2% de avaliações estáveis; o mínimo é 90% |
| Staunton | -0,06 | -0,57 a +0,45 | limite inferior do estilo em -0,044; o mínimo é -0,03 |

## Como funciona

1. **Todas as partidas sérias entram.** São até 900 posições por fase, com no máximo 8 por partida na abertura e no meio-jogo e 12 no final. O auge entra primeiro.
2. **Cinco grupos de partidas.** O perfil e o orçamento que jogam um grupo são escolhidos só com os outros quatro. Nenhuma partida escolhe a receita que a avalia.
3. **Uma receita final.** Ela segue a mesma regra com todos os grupos e também precisa cumprir todas as margens.
4. **Estabilidade.** Quando o Stockfish ainda se contradiz na profundidade 32, a busca vai até 36, com até 400 milhões de nós por busca. A regra que define uma avaliação estável e o mínimo de 90% são os mesmos.

Staunton disputa entre três perfis: o "soft" já escolhido, um mais próximo do Simple e um sem ênfase em mobilidade. Morphy mantém o perfil atual.

## Como ler o resultado

A receita é escolhida para zerar a diferença, então a média da validação cruzada tende a ficar perto de zero. O que decide é a largura do intervalo, junto com o estilo, os erros graves e a cobertura. Por isso o intervalo mantém fixa a receita de cada grupo: escolher de novo em cada reamostragem esconderia a incerteza.

As partidas já participaram de rondas anteriores e não sobra nenhuma independente. Uma aprovação aqui é **provisória**, e ainda exige a [revisão de conversão e defesa](CONVERSION_DEFENSE.md) e a aprovação expressa do mantenedor.
