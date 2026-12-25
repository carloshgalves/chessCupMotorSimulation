# Calibração por força primeiro e equivalência pré-registrada

Este protocolo substitui, para os 31 pendentes de 19/12/2026, a busca simultânea em profundidade, nós e pesos. Ele responde a dois achados medidos nos próprios dados de calibração:

- A diferença por posição entre a perda humana e a do motor tem desvio-padrão de 45 a 80 cp no meio-jogo. Com painéis de 30 a 60 posições por fase, o erro-padrão de cada média fica próximo do limite de ±10 cp. Um motor com diferença real zero passaria nos limites de fase e de média de FIT, TUNE e TEST em cerca de 4% das tentativas.
- Em 58% a 76% das posições, todas as receitas testadas escolhem o mesmo lance. O efeito de cada parâmetro é menor que o ruído do painel. Por isso, a busca seleciona a receita favorecida pela amostra de FIT e o modelo de resposta não supera a média constante (`NO_VALIDATED_PREDICTIVE_GAIN`).

## Método

1. **Estilo preservado.** O perfil verificado de cada jogador, registrado em [plano](evidence/strength-equivalence-plan.json) com SHA-256, fica intacto. Só o orçamento de busca muda.
2. **Força em um eixo.** Em FIT, o motor joga cada posição em uma escada monótona: profundidades 4, 5 e 6 com 10 mil nós, depois profundidade 24 com 10 mil a 5 milhões de nós em passos de 2×. Uma regressão isotônica impõe perda não crescente com a força. O orçamento escolhido iguala a perda média do motor à humana, por interpolação em log(nós).
3. **Bloqueio antes da confirmação.** A seleção é gravada em `selection.json`, com o hash do critério, antes de medir qualquer posição de TUNE ou TEST.
4. **Painéis maiores.** Todas as partidas elegíveis do período entram, com até duas posições por fase e partida, separadas por pelo menos oito meios-lances. O limite é de 150 posições por fase em FIT, TUNE e TEST. As partidas mantêm o braço em que já foram observadas. Partidas e posições já expostas em TEST, de acordo com a [lista de exclusões](evidence/strength-equivalence-exclusions.json), nunca entram na confirmação. A lista contém apenas hashes.
5. **Métrica.** Usamos a perda de probabilidade de vitória em pontos percentuais, com a curva logística de inclinação 0,00368208. Mates contam como 0% ou 100%. A perda em centipeões continua registrada para comparação.
6. **Referência.** A referência é o Stockfish fixado, com as profundidades adaptativas 24, 28 e 32 do protocolo vigente.

### Teto de nós da referência

Desde 23/12/2026, cada busca do Stockfish de referência tem um teto de 200 milhões de nós. Aronian, Keres e Nakamura ficaram parados em finais empatados, nos quais as profundidades 28 e 32 não terminavam. Quando uma busca atinge o teto, a posição conta como instável: fica fora das médias e pesa na regra de 90% de cobertura. O `CRITERION` não muda. Os relatórios anteriores foram medidos sem teto.

## Critério de produto

O critério está fixado em `CRITERION` no [código](../src/chesssim/strength_equivalence.py), com SHA-256 registrado no plano. Ele foi definido antes de qualquer medição de confirmação. As margens convertem os limites anteriores de ±5 cp e ±10 cp pela inclinação da curva na igualdade, que vale 0,092 ponto por centipeão.

| Regra | Limite |
| --- | --- |
| Amostra de confirmação | TUNE e TEST juntos, nunca usados na seleção |
| Diferença global, média das três fases | Intervalo de 90% inteiro dentro de ±0,5 ponto |
| Cada fase | Estimativa dentro de ±1,0 ponto |
| Erros graves (perda acima de 10 pontos) | Diferença de taxa até 5 pontos percentuais |
| Estilo | Concordância com o lance humano não inferior à do Simple no mesmo orçamento, com tolerância de 3 pontos percentuais |
| Suporte | 20 partidas, 8 posições por fase e 90% de posições com referência estável |
| Jogabilidade | Quatro partidas contra Simple, profundidades 10 e 16, relógio 10+2 |

Os intervalos usam bootstrap por partida, com 2.000 reamostragens e semente fixa. O resultado é um de três:

- **PRODUCT_PASS:** todas as regras foram cumpridas.
- **INCONCLUSIVE:** as estimativas estão dentro das margens, mas algum intervalo é largo demais. Isso indica falta de dados, não reprovação.
- **FAIL:** alguma estimativa ou taxa medida está fora da margem.

Antes da confirmação, o relatório registra a probabilidade prevista de cumprir a margem global com as posições disponíveis, calculada a partir da variância em FIT.

## Segunda tentativa pré-registrada

Registrada em 19/12/2026, enquanto todas as execuções da v1 ainda mediam FIT e antes de existir qualquer posição de confirmação. O texto está em `PHASE_FALLBACK`, com hash próprio. O `CRITERION` não muda.

- Só se aplica quando a v1 falha ou é inconclusiva exclusivamente por `GLOBAL_POINT`, `GLOBAL_INTERVAL` ou `PHASE_POINT_*`. Falhas de estilo, erros graves, suporte ou relógio não dão direito à segunda tentativa.
- O orçamento passa a ser por fase. Ele é interpolado na mesma escada de FIT da v1, sem dados novos de seleção.
- A confirmação usa as mesmas posições de TUNE e TEST da v1. Para compensar as duas tentativas, o intervalo global passa a ser de 95%.
- As demais regras não mudam. Antes da promoção, o runtime de produto precisa aplicar profundidade e limite de nós por fase, e as partidas contra Simple precisam ser repetidas com o orçamento por fase.

O aceite de produto continua exigindo a [revisão de conversão e defesa](CONVERSION_DEFENSE.md) e a aprovação expressa do mantenedor para entrar no registro. Um resultado positivo não altera o registro automaticamente.

## Extensão da amostra

Os pendentes sem aprovação passam por uma amostra maior, com as mesmas margens e prioridade para as partidas do auge. As regras estão em [Partidas sérias e prioridade do auge](SERIOUS_CORPUS.md). No arquivo de disparo, o plano chama-se `extension`, com até sete segmentos por jogador.

## Reajuste individual

Os 14 pendentes que não passaram na extensão são reajustados um a um e confirmados com posições nunca medidas. As regras estão em [Reajuste individual dos pendentes](STRENGTH_REVISION.md). No arquivo de disparo, o plano chama-se `revision`.

## Reajuste dos motores já homologados

Os 27 motores do registro que não cumpriram o critério no diagnóstico têm o orçamento de cada fase recalculado. As regras estão em [Reajuste dos motores já homologados](STRENGTH_RETUNE.md). No arquivo de disparo, o plano chama-se `retune`.

## Homologações de 24/12/2026

O mantenedor autorizou a homologação dos onze jogadores com `PRODUCT_PASS`. O registro exige também a revisão de conversão e defesa. A [revisão](https://github.com/carloshgalves/chessCupMotorSimulation/actions/runs/51479445660) jogou as mesmas 20 posições com cada motor e com o controle Simple, que converteu 13 e defendeu 7.

| Jogador | Diferença global e intervalo de 90% | Conversão | Defesa | Decisão |
| --- | --- | ---: | ---: | --- |
| Caruana | +0,21 [-0,06; +0,48] | 15/20 | 10/20 | Homologado |
| Gelfand | -0,22 [-0,49; +0,05] | 17/20 | 17/20 | Homologado |
| Hou Yifan | -0,21 [-0,50; +0,13] | 8/20 | 6/20 | Homologado |
| Karjakin | +0,20 [-0,03; +0,45] | 17/20 | 15/20 | Homologado |
| Leko | +0,09 [-0,11; +0,28] | 20/20 | 13/20 | Homologado |
| Nepomniachtchi | -0,10 [-0,34; +0,12] | 12/20 | 11/20 | Homologado |
| Pillsbury | -0,06 [-0,47; +0,36] | 11/20 | 5/20 | Homologado |
| Polugaevsky | +0,07 [-0,16; +0,31] | 19/20 | 13/20 | Homologado |
| Reshevsky | +0,19 [-0,08; +0,45] | 13/20 | 14/20 | Homologado |
| Svidler | +0,17 [-0,11; +0,48] | 19/20 | 13/20 | Homologado |
| Geller | aprovado na segunda tentativa, com orçamento por fase | 4/20 | 4/20 | Retido: `REVIEW_DEFICIT` na conversão (p = 0,002) |

A diferença está em pontos de probabilidade de vitória. Um valor positivo indica que o motor perdeu menos que o jogador. A revisão detecta déficits grandes; com 20 posições, uma diferença pequena passa despercebida.

Mequinho foi homologado depois, com a [amostra maior](SERIOUS_CORPUS.md) e o intervalo de 95% da segunda tentativa: +0,09 [-0,16; +0,36] no conjunto e +0,04 só com partidas do auge. Na [revisão](https://github.com/carloshgalves/chessCupMotorSimulation/actions/runs/51602763407), converteu 17 de 20 vantagens e defendeu 14 de 20 posições inferiores.

## Homologações de 25/12/2026

Cinco jogadores passaram com a amostra maior e na [revisão de conversão e defesa](https://github.com/carloshgalves/chessCupMotorSimulation/actions/runs/51712744168), com o mesmo controle Simple (13 conversões e 7 defesas). O nível do intervalo depende da tentativa.

| Jogador | Diferença global e intervalo | Nível | Conversão | Defesa | Decisão |
| --- | --- | ---: | ---: | ---: | --- |
| Aronian | -0,05 [-0,17; +0,08] | 90% | 19/20 | 13/20 | Homologado |
| Ding Liren | -0,21 [-0,40; -0,04] | 95% | 14/20 | 11/20 | Homologado |
| Geller | -0,04 [-0,25; +0,16] | 96,67% | 8/20 | 9/20 | Homologado |
| Keres | +0,01 [-0,14; +0,15] | 90% | 18/20 | 14/20 | Homologado, provisório |
| Wesley So | -0,19 [-0,36; -0,05] | 96,67% | 20/20 | 15/20 | Homologado |

Geller foi homologado com a receita da terceira tentativa; a da segunda tinha sido retida. A conversão continua abaixo do controle, sem déficit demonstrado (p = 0,11). Keres mantém o caráter provisório: nenhum dos finais do seu conjunto TEST é do período de auge. O registro contém agora 49 motores.

## Reavaliação dos 33 homologados

O plano `frozen` mede os 33 motores homologados antes deste protocolo, com o perfil e a receita exatos do registro, em TUNE e TEST. Não há seleção de orçamento nem partidas contra Simple. O resultado é diagnóstico: não altera nem desativa nenhum motor.

## Execução

O [workflow](../.github/workflows/strength-equivalence.yml) lê o [arquivo de disparo](evidence/strength-equivalence-launch.json). No modo `preflight`, abre os motores reais e mede três posições por jogador. No modo `run`, cada jogador ocupa um runner com quatro processos de medição e até quatro segmentos retomáveis de 330 minutos. O estado de cada segmento fica no artefato `seq-<jogador>-s<N>`. Cada segmento tem parada suave aos 330 minutos e parada forçada aos 345; a linha incompleta do journal, se houver, é descartada. No modo `resume`, o arquivo de disparo indica `resume_run`, e os jogadores retomam do último segmento salvo daquele run com o código exato do commit que o gerou, porque a identidade do estado inclui o hash dos módulos.

Para executar um jogador localmente na imagem fixada:

```sh
python -m chesssim.strength_equivalence run --player caruana \
  --plan docs/evidence/strength-equivalence-plan.json \
  --exclusions docs/evidence/strength-equivalence-exclusions.json \
  --state runs/seq/caruana --rodent /opt/rodent
```
