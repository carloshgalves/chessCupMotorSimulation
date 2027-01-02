# Nova calibração: 64 motores calculados de uma vez

Decisão do mantenedor em 26/12/2026: usar o que já foi medido para calcular a
configuração de cada motor, levar os 64 para a aplicação e conferir o conjunto numa
liga longa. Os 49 motores homologados continuam iguais, na sua própria família.

**Estado: experimental.** Estes motores não passaram por um teste reservado. A tela
mostra-os como "Nova calibração", nunca como homologados.

## O que se quer reproduzir

A qualidade real das jogadas do enxadrista no auge, em separado na abertura, no meio-jogo
e no final. A medida é a perda por lance: quantos pontos de probabilidade de vitória
o lance jogado perde em relação ao melhor lance indicado pelo Stockfish. Menor é melhor.

## Cálculo

1. **Curva do motor.** Perda média do Rodent conforme o número de posições que ele
   examina por lance (nós), uma curva por fase, ajustada a 20.983 posições medidas
   com vários orçamentos.
2. **Nível do jogador.** Perda dos lances reais em partidas do auge, corrigida pela
   dificuldade das posições: nas mesmas posições o motor também foi medido. Quando há
   menos de 500 posições do auge, entram as dos anos mais próximos, com peso 0,6.
3. **Duas medições.** A funda, das campanhas anteriores, e uma rápida em posições
   novas do auge. A rápida é convertida para a escala da funda com posições medidas
   das duas formas. As duas são combinadas pelo inverso do erro. Na abertura e no meio-jogo
   a rápida dava jogadores um pouco melhores do que a funda; um acréscimo de 0,15 e
   0,08 ponto compensa essa diferença. Entraram 20.140 posições novas.
4. **Fases com poucos dados** aproximam-se do nível que o próprio jogador mostrou
   nas outras fases, na proporção da incerteza.
5. **Orçamento.** O número de nós em que a curva iguala o nível do jogador, com uma
   pequena correção: em partidas separadas para conferência, os motores saíam um pouco
   mais fracos do que o previsto. O limite é de 10 milhões de nós por lance.

Os valores usados, os erros e o número de posições de cada jogador estão em
`src/chesssim/data/calibrated_game_assets_v2.json`. `measured` é o nível medido, `se` o
erro, `used` o nível adotado, `expected` o que o motor deve mostrar.

## Aberturas

`calibrated_openings.json` e `calibrated_openings_era.json`, em `src/chesssim/data/`, guardam
duas camadas, até 16 meios-lances:

- **Repertório próprio:** os lances do jogador nas partidas do auge (e dos anos
  próximos, se forem menos de 200), com a frequência real.
- **Conhecimento da época:** onde o repertório próprio acaba, os lances que
  já se jogavam até o fim do auge, nos 40 anos anteriores, pelo menos duas vezes e em
  8% dos casos.

Nenhuma camada usa um lance posterior ao auge. Um erro grave (12 pontos ou mais) jogado
menos de três vezes sai do repertório, para o acaso de uma partida não virar hábito.
Só entram partidas da partição `fit`. O mantenedor excluiu a estrutura Taimanov da
Siciliana do repertório de Anderssen.

## Correção depois da primeira liga (versão 2)

A primeira liga teve 4.032 partidas. A força de cada motor foi estimada por máxima
verosimilhança e ficou muito perto da prevista (correlação 0,99): os orçamentos fazem o
que se esperava. O que sobra é o erro da medição do próprio jogador, que usou uma
amostra de posições.

Para os 35 jogadores com auge a partir de 1970 existe uma segunda fonte: o rating real
no melhor ano. A relação entre rating, ano e força na liga foi ajustada sem o próprio
jogador e combinada com a medição, cada uma com o peso da sua precisão. Só mudou o motor
cuja correção chega a 40 pontos com as duas margens de erro testadas para o rating (40 e
60). A regra é igual para todos, para cima e para baixo: subiram Caruana, Chiburdanidze,
Kasparov, Karjakin, Portisch e Ding Liren; desceu Sindarov. Estilo e aberturas não
mudaram. Sem o termo do ano, as correções de Portisch e Sindarov ficam abaixo de 40:
são as menos seguras.

A versão 1 fica congelada em `calibrated_game_assets.json`, para que as competições já
jogadas continuem verificáveis.

## Limites

- Na abertura e no final, os melhores jogadores modernos jogavam melhor do que o Rodent
  joga com 10 milhões de nós. Nesses casos o motor fica no limite.
- O livro termina no lance 8. Daí em diante o motor decide sozinho, com o perfil de
  estilo do jogador; esse perfil ainda não mostrou efeito mensurável na força.
- As medições usam todos os dados disponíveis. Não sobrou uma partição de
  confirmação: a conferência é a liga.

## Elenco

Javokhir Sindarov, campeão mundial de 2026, ocupa o lugar de Philidor. O perfil
histórico de Philidor e as competições antigas continuam disponíveis.

## Instalar

```bash
python -m chesssim.calibrated_runtime prepare --rodent CAMINHO/DO/RODENT
```

O comando cria uma pasta nova ao lado das existentes e não altera nenhuma. A lista de
personalidades é própria porque esta versão do Rodent falha com mais de 99.
