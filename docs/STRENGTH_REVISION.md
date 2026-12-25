# Reajuste individual dos pendentes

Registrado em 25/12/2026, por ordem do mantenedor, antes de qualquer medição desta ronda. Cobre os 14 pendentes que ficaram reprovados ou inconclusivos na [extensão](SERIOUS_CORPUS.md). As margens do [critério](STRENGTH_EQUIVALENCE.md) não mudam. O texto normativo está em `REVISION`, no [código](../src/chesssim/strength_revision.py), com SHA-256 próprio.

## O que muda em cada motor

1. **Diagnóstico.** A confirmação da extensão mostrou, por fase, quanto o motor ficou acima ou abaixo do jogador. O [plano](evidence/strength-equivalence-revision-plan.json) corrige a escada de FIT com essa medida e fixa um orçamento de partida por fase para cada jogador.
2. **Estilo.** Cinco variantes do perfil do próprio jogador (mais suave, mais marcada, sem mobilidade, sem ataque, sem estrutura) disputam com o perfil atual a concordância com os lances do jogador. A troca só ocorre se o ganho passar de 1,5 erro-padrão.
3. **Força.** O perfil escolhido é medido em três orçamentos por fase, e o orçamento final é aquele em que a perda do motor iguala a humana. Com pelo menos 150 posições de auge na fase, só o auge conta.

## Por que a confirmação é nova

O reajuste usa posições que já serviram para confirmar. Confirmar outra vez nelas favoreceria o motor. Por isso, a nova confirmação contém apenas posições nunca medidas nem expostas, até 900 por fase, a pelo menos oito meios-lances de qualquer posição medida da mesma partida. O auge entra primeiro e nunca fica em minoria. Partidas em que nenhuma calibração tocou têm preferência. Parte das posições vem de partidas já usadas, mas de momentos diferentes, e o relatório traz a contagem.

O intervalo acompanha o número da tentativa: 95% na segunda, 96,67% na terceira e 97,5% na quarta.

## Limites conhecidos

Morphy, Staunton e Zukertort não têm posições suficientes: mesmo um motor exato ficaria com um intervalo global maior que a margem. A ronda serve para melhorar a receita deles, e o resultado esperado é inconclusivo. Kosteniuk tem poucas partidas de auge e hipóteses moderadas.

Uma aprovação continua exigindo a [revisão de conversão e defesa](CONVERSION_DEFENSE.md) e a aprovação expressa do mantenedor.

Morphy e Staunton terminaram esta ronda sem aprovação e seguem na [validação cruzada](STRENGTH_CROSSFIT.md).
