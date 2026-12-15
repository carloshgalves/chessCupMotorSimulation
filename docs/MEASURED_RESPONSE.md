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

## Censo de partidas e posições

Dos 31 pendentes, 21 têm partidas e posições suficientes para formar os três painéis antes da avaliação numérica. Nove têm cobertura inicial de desenvolvimento e precisam de mais dados independentes em TEST. Philidor tem lacunas nos três painéis. As falhas numéricas da rodada anterior continuam registradas, mesmo quando a nova confirmação esgota a reserva de partidas.

A primeira contagem de cada célula é o número de partidas distintas com pelo menos uma posição selecionada. Entre parênteses estão as posições de abertura, meio-jogo e final. Cada partida contribui no máximo uma vez por fase. A última coluna identifica painéis com menos de 20 partidas ou menos de 12 posições em alguma fase de desenvolvimento ou oito no teste. O [registro do censo](evidence/measured-response-census.json) contém os hashes dos corpora e painéis.

O censo percorre o recorte fixado de cada jogador e exclui do TEST as partidas e posições já expostas nos arquivos recuperados. Os números representam os painéis produzidos pelo seletor determinístico. Novas fontes, versões truncadas de partidas, eventos coincidentes e contextos históricos ainda exigem revisão. Só as medições estáveis e numéricas poderão confirmar a cobertura efetiva.

| Jogador | FIT | TUNE | TEST inédito | Cobertura insuficiente |
| --- | --- | --- | --- | --- |
| Levon Aronian | 1230 (1207 / 1171 / 562) | 362 (351 / 341 / 164) | 275 (269 / 255 / 128) | — |
| David Bronstein | 324 (323 / 283 / 97) | 109 (109 / 95 / 40) | 91 (91 / 86 / 30) | — |
| Fabiano Caruana | 1541 (1527 / 1514 / 749) | 440 (435 / 435 / 203) | 310 (307 / 304 / 125) | — |
| Mikhail Chigorin | 268 (268 / 256 / 67) | 130 (129 / 125 / 58) | 0 (0 / 0 / 0) | TEST |
| Ding Liren | 392 (390 / 375 / 193) | 115 (113 / 108 / 59) | 105 (105 / 100 / 58) | — |
| Max Euwe | 106 (105 / 99 / 43) | 58 (58 / 56 / 27) | 46 (45 / 45 / 24) | — |
| Nona Gaprindashvili | 283 (283 / 260 / 116) | 93 (93 / 91 / 40) | 0 (0 / 0 / 0) | TEST |
| Boris Gelfand | 816 (798 / 766 / 331) | 236 (231 / 211 / 102) | 25 (25 / 10 / 0) | TEST |
| Efim Geller | 717 (708 / 619 / 224) | 228 (224 / 192 / 75) | 144 (141 / 129 / 47) | — |
| Hou Yifan | 682 (674 / 668 / 321) | 210 (209 / 204 / 100) | 136 (133 / 132 / 58) | — |
| Judit Polgár | 170 (167 / 157 / 50) | 104 (102 / 98 / 52) | 60 (57 / 60 / 21) | — |
| Sergey Karjakin | 788 (768 / 761 / 340) | 255 (253 / 239 / 110) | 189 (188 / 183 / 71) | — |
| Paul Keres | 669 (661 / 611 / 223) | 196 (196 / 173 / 68) | 22 (21 / 17 / 0) | TEST |
| Alexandra Kosteniuk | 149 (149 / 147 / 40) | 63 (62 / 60 / 36) | 43 (43 / 42 / 20) | — |
| Peter Leko | 675 (644 / 630 / 284) | 190 (183 / 183 / 78) | 142 (137 / 131 / 61) | — |
| Henrique Mecking | 129 (129 / 106 / 36) | 61 (61 / 57 / 35) | 41 (41 / 34 / 16) | — |
| Paul Morphy | 150 (147 / 128 / 37) | 64 (62 / 57 / 21) | 36 (36 / 30 / 4) | TEST |
| Miguel Najdorf | 345 (340 / 316 / 117) | 119 (119 / 107 / 40) | 102 (99 / 95 / 30) | — |
| Hikaru Nakamura | 1301 (1288 / 1246 / 600) | 444 (441 / 435 / 207) | 347 (342 / 333 / 162) | — |
| Ian Nepomniachtchi | 1108 (1099 / 1044 / 469) | 377 (371 / 362 / 146) | 264 (263 / 255 / 111) | — |
| François-André Danican Philidor | 3 (3 / 3 / 3) | 1 (1 / 1 / 1) | 1 (1 / 1 / 1) | FIT, TUNE, TEST |
| Harry Nelson Pillsbury | 230 (228 / 218 / 109) | 73 (73 / 68 / 40) | 42 (42 / 40 / 21) | — |
| Lev Polugaevsky | 540 (537 / 438 / 157) | 152 (150 / 131 / 49) | 6 (6 / 0 / 0) | TEST |
| Samuel Reshevsky | 349 (343 / 324 / 115) | 127 (127 / 118 / 53) | 88 (88 / 85 / 26) | — |
| Alexei Shirov | 913 (894 / 846 / 318) | 277 (270 / 264 / 110) | 39 (39 / 31 / 0) | TEST |
| Nigel Short | 501 (491 / 461 / 166) | 151 (151 / 144 / 56) | 6 (6 / 0 / 0) | TEST |
| Howard Staunton | 133 (132 / 117 / 39) | 63 (62 / 60 / 28) | 34 (34 / 31 / 12) | — |
| Peter Svidler | 1675 (1640 / 1508 / 550) | 502 (490 / 456 / 177) | 363 (353 / 324 / 113) | — |
| Jan Timman | 718 (705 / 666 / 274) | 247 (244 / 231 / 88) | 163 (160 / 146 / 75) | — |
| Wesley So | 1633 (1610 / 1567 / 807) | 479 (470 / 456 / 222) | 350 (338 / 333 / 155) | — |
| Johannes Zukertort | 115 (114 / 111 / 42) | 60 (60 / 56 / 26) | 0 (0 / 0 / 0) | TEST |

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

Os candidatos também passam pela [revisão de conversão e defesa](CONVERSION_DEFENSE.md), em fila independente.
