# Calibração por resposta medida

A [auditoria anterior](ELIGIBILITY_AUDIT_2026-12-13.md) descreve a força de cada receita. O [inventário resumido](evidence/measured-response-summary.json) responde a outra pergunta. Com as comparações disponíveis, é possível prever o efeito de mexer na profundidade, no limite de nós e em pesos individuais do perfil?

## Evidência inicial

Os 66 arquivos do GitHub Actions contêm 378.134 observações consolidadas, das quais 174.952 têm pontuações comparáveis nos respectivos contextos. Uma posição medida com várias receitas produz várias observações. Foram isolados 116 conflitos de medição e sete de referência. A reconstrução de perfis recuperou 380 conteúdos verificados por SHA-256. Os 33 homologados, incluindo Korchnoi, permanecem congelados.

| Resultado do melhor grupo FIT de cada pendente | Jogadores |
| --- | --- |
| A previsão não melhorou a referência constante por fase | Bronstein, Gaprindashvili, Geller, Hou Yifan, Judit Polgár, Karjakin, Kosteniuk, Leko, Mequinho, Nepomniachtchi, Shirov, Staunton, Svidler e Wesley So |
| Poucas configurações comparáveis | Aronian, Caruana, Euwe, Gelfand, Keres, Morphy, Najdorf, Polugaevsky, Timman e Zukertort |
| Efeitos impossíveis de separar nos subconjuntos de validação | Chigorin |
| Mais de quatro parâmetros variavam simultaneamente | Ding Liren |
| Sem grupo FIT comparável com proveniência suficiente | Nakamura |
| Sem contraste entre configurações e com corpus escasso | Philidor |
| Ganho preditivo, mas erro acima das margens | Pillsbury, Reshevsky e Short |

## Como determinar o próximo ajuste

Para os 31 pendentes, o plano fixa a receita de referência, o período histórico e até dois pesos individuais das famílias da estratégia anterior. Os limites usam os valores medidos vizinhos. Quando falta contraste individual, o plano indica o uso de perfis do elenco. A profundidade e o logaritmo do limite de nós completam o desenho. Cada passagem propõe até 12 configurações determinísticas para aumentar a informação do conjunto. O executor registra os valores efetivamente instalados depois do arredondamento.

O censo percorre as partidas elegíveis do recorte e conserva até uma posição por fase e partida. A amostragem alterna cores, lances táticos e intervalos de cinco anos. As passagens usam até 30 e 60 posições FIT por fase. Uma referência Stockfish conjunta avalia os lances de cada posição. Só a escolha de lance com perfil e orçamento idênticos pode ser reaproveitada entre passagens.

O alvo é a perda humana menos a perda do motor em centipeões. A validação cruzada separa ao mesmo tempo partidas e configurações em três grupos por dimensão. A regressão linear ou quadrática precisa de dados suficientes para identificar seus coeficientes. A comparação com a média constante e a escolha do grau usam as mesmas divisões FIT. O maior erro absoluto das médias por fase nessas divisões é uma margem empírica, sem garantia probabilística.

Só avançam previsões dentro da região convexa medida, com desvio absoluto mais margem até 10 cp por fase e 3 cp na média. A busca avalia coordenadas medidas e interpolações discretas entre pares. A ausência de solução nessa busca deixa aberta a possibilidade de outras receitas. A próxima etapa mede de novo o candidato e a referência em FIT e TUNE. O TEST exige partidas e posições inéditas e só ocorre após aprovação em desenvolvimento. A [política de produto](ELIGIBILITY_AUDIT_2026-12-13.md) permanece em vigor.

A comparação descritiva de estilo com a referência e quatro partidas de relógio para candidatos elegíveis ainda exigem revisão de identidade com controles genérico e trocado. O executor não promove perfis. Keres, Morphy e Philidor permanecem provisórios até confirmação independente.

## Reprodução

Use Linux, o repositório completo, Python com as dependências do projeto e os motores fixados. O diretório de arquivos deve conter os ZIPs originais identificados no inventário. Mantenha as medições locais fora do repositório. Defina ARTIFACTS, OUT e RODENT com caminhos absolutos e execute na raiz.

```sh
export PYTHONPATH=src
mkdir -p "$OUT"
python -m chesssim.measurement_inventory --artifacts-root "$ARTIFACTS" --output "$OUT/inventory.json" --observations-output "$OUT/observations.jsonl"
python -m chesssim.measured_profiles --artifacts-root "$ARTIFACTS" --output "$OUT/profiles.json"
python -m chesssim.historical_response --inventory "$OUT/inventory.json" --profiles "$OUT/profiles.json" --output "$OUT/history.json"
python -m chesssim.measured_calibration plan --artifacts-root "$ARTIFACTS" --profiles "$OUT/profiles.json" --plan "$OUT/plan.json" --rodent "$RODENT"
python scripts/run_response_queue.py all --plan "$OUT/plan.json" --inventory "$OUT/inventory.json" --rodent "$RODENT" --state "$OUT/state"
```

A fila testa cada conjunto de receitas em uma posição da fase em foco antes da medição longa. Consulte preflight-status.json e run-status.json na pasta de estado. Cada posição concluída fica em um arquivo JSONL com cadeia de hashes. A retomada usa o mesmo comando e valida entradas, código, motores e registros congelados. Uma troca de insumo requer outro diretório de estado.

Há quatro processos de trabalho, segmentos de até 315 minutos e orçamento de 24 horas por jogador em cada ação. Uma interrupção abrupta consome a reserva do segmento. Duas tentativas seguidas sem avanço interrompem o jogador. A falta de partidas para um novo TEST deve ser tratada pelo [protocolo de aquisição](HISTORICAL_CORPUS_ACQUISITION.md).
