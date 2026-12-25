# Revisão de conversão e defesa

Esta revisão acompanha os perfis congelados, as referências pendentes e as novas receitas. A execução é independente da fila de calibração. O serviço observa os relatórios finais e agenda separadamente cada receita selecionada, com identificação pelo conteúdo do perfil, profundidade e limite de nós. Um resultado da referência não se transfere para o candidato. O ensaio de Philidor serve como diagnóstico prático e não supre a falta de partidas históricas.

## Critérios

- **Conversão** é a proporção de vitórias em 20 partidas iniciadas com vantagem. Empates contam como oportunidades perdidas.
- **Defesa** é a proporção de vitórias ou empates em 20 partidas iniciadas em desvantagem. O relatório conserva vitórias, empates e derrotas separadamente.
- **Cobertura** exige os dois lados das mesmas 20 posições, com 20 partidas históricas distintas, dez finais e dez meios-jogos. Em cada fase as brancas têm vantagem em cinco partidas e as pretas nas outras cinco. A cor que tem vantagem é determinada pela perspectiva do lado a jogar.
- **Controle** usa Rodent IV Simple em profundidade 16 e teto de cinco milhões de nós. Simple joga contra si mesmo uma vez por posição. Cada resultado fornece a referência para os dois lados. As partidas do perfil preservam sua própria profundidade e orçamento. Não há relógio, livro, adjudicação por avaliação ou limite artificial de lances. A partida parte do FEN, sem histórico anterior de repetições. Aplicam-se as reivindicações automáticas de empate do executor.
- **Revisão** compara sucesso e falha por posição com o controle. Para cada critério, se há ganhos em g posições e retrocessos em r, a probabilidade unilateral é P[X ≤ g] para X binomial com g+r tentativas e probabilidade 0,5. Um valor até 0,025 em qualquer critério sinaliza déficit e impede aprovação. É uma triagem pareada com correção para os dois critérios por perfil. Os testes não controlam o erro da família de todo o elenco. Uma diferença inconclusiva exige revisão humana. Poucos casos discordantes, controle fraco ou dificuldade extrema podem impedir conclusão. As taxas absolutas e os PGNs precisam ser inspecionados.

Os cortes de 150 a 300 cp, tamanho do painel e teste pareado são escolhas operacionais desta versão. Os limites de avaliação reduzem a presença de jogos quase iguais ou já decididos. Uma vantagem de busca não garante vitória teórica. O controle comum serve para comparar desempenho prático. A proximidade histórica exige também análise humana e as verificações anteriores de qualidade, estilo, relógio e independência.

## Proveniência e isolamento

A [lista de fontes](../src/chesssim/data/conversion_baseline.json) fixa a versão de cada relatório, o identificador da posição e o hash do painel ordenado. A seleção considerou posições estáveis de FIT dos relatórios originais disponíveis no acervo de 66 ZIPs. Excluímos partidas e posições presentes em TUNE ou TEST do inventário recuperado. Exigimos concordância de sinal e magnitude dentro da faixa nas análises livre e forçada do melhor lance do Stockfish, em profundidade mínima 24. Dentro de cada célula de fase e cor as posições foram ordenadas pelo hash de ["conversion-v1", game, position_id], eliminando repetições. Os resultados dos duelos não participaram da seleção. O painel é diagnóstico de desenvolvimento e não constitui TEST histórico independente.

Cada partida concluída é registrada com PGN e hashes. A auditoria reconstrói o painel pelo arquivo e relatório originais, reproduz os lances, valida o término e recalcula as duas taxas. As 40 partidas por perfil e 20 de controle ficam fora do ranking de torneios. Uma interrupção exige repetir somente as partidas sem registro terminal válido.

## Execução

No repositório completo, defina ARTIFACTS como a pasta dos ZIPs originais, BUNDLE como a instalação homologada que contém o executável, PLAN como o plano da calibração, QUEUE como o diretório de estado da fila e OUT como uma pasta externa de revisão. Os ZIPs devem ter nomes correspondentes aos identificadores dos artefatos.

```sh
export PYTHONPATH=src
python -m chesssim.conversion_review --artifacts "$ARTIFACTS" --bundle "$BUNDLE" --plan "$PLAN" --queue "$QUEUE" --state "$OUT" --watch
```

Em outro processo, depois que cohort.json existir, inicie a auditoria. Ela gera progress.csv e audit.json. O primeiro arquivo é atualizado periodicamente após terminar a série de controle.

```sh
python -m chesssim.conversion_audit --artifacts "$ARTIFACTS" --bundle "$BUNDLE" --state "$OUT" --output "$OUT-audit" --watch
```

Uma receita avulsa pode ser examinada com um relatório que contenha slug, profile_base64, profile_sha256 e recipe, com identificador, profundidade e nós. Use uma pasta separada para cada revisão.

```sh
python -m chesssim.conversion_review --artifacts "$ARTIFACTS" --bundle "$BUNDLE" --candidate "$REPORT" --state "$OUT"
```

No GitHub, o [workflow de revisão](../.github/workflows/conversion-review.yml) lê o [arquivo de disparo](evidence/conversion-review-launch.json), que fixa o run, o artefato e o SHA-256 do relatório de cada candidato. A lista `players` indica quais candidatos correm. Cada jogador divide as 20 posições por quatro processos com `--shards` e `--shard`. Um passo final reúne as partidas, repete todas as verificações e grava o relatório. A auditoria corre depois, com o controle Simple. Receitas com orçamento por fase usam o limite da fase de cada lance.

## Decisão de produto

O registro exige a mesma evidência para toda inclusão ou mudança. Os 33 registros preexistentes continuam utilizáveis apenas enquanto forem idênticos aos hashes congelados. Um déficit dá origem a revisão da receita e não desativa o motor em uso. Uma referência, um relatório parcial ou uma taxa agregada não bastam.

Para uma mudança, confronte os PGNs e o relatório auditado com a identidade do perfil, versão do motor, limites e painel. Registre em conversion_review o schema, panel_sha256, report_sha256 e as células conversion e defense do relatório auditado, com os resultados pareados. Somente após aprovação expressa, o par de hashes do registro completo e do relatório pode entrar em APPROVALS na política. A checagem recusa aprovações autodeclaradas, resultados incompletos e déficits sinalizados. Os hashes das receitas antigas permanecem fixos.
