# Calibração individual do grupo original de 32 jogadores

Em 13/12/2026, Korchnoi foi homologado numericamente para produto. O registro passou a conter 33 motores congelados, com 31 jogadores pendentes. A [auditoria dos resultados](ELIGIBILITY_AUDIT_2026-12-13.md) apresenta os motivos individuais. A tabela abaixo preserva as âncoras anteriores à rodada.

Em 24/12/2026, dez desses 31 foram homologados pelo [protocolo de força e equivalência](STRENGTH_EQUIVALENCE.md#homologações-de-24122026): Caruana, Gelfand, Hou Yifan, Karjakin, Leko, Nepomniachtchi, Pillsbury, Polugaevsky, Reshevsky e Svidler. Mequinho foi homologado no mesmo dia, após a [amostra maior](SERIOUS_CORPUS.md). Em 25/12/2026 seguiram-se Aronian, Ding Liren, Geller, Keres (provisório) e Wesley So. O registro contém 49 motores e restam 15 pendentes.

O [manifesto executável](evidence/roster32-calibration.json) registra os recortes, os relatórios de origem, os parâmetros de cada intervenção e as duplas de execução. As colunas FIT e TUNE mostram a diferença anterior entre a perda média humana e a do motor em centipeões. Valores positivos indicam que o motor perdeu menos. Um traço indica ausência de relatório final reutilizável. Os números abaixo orientam experimentos e não qualificam jogadores.

| Jogador | Período | FIT | TUNE | Método e foco | Decisão |
| --- | --- | ---: | ---: | --- | --- |
| Levon Aronian | 2005–2017 | -0,16 | +4,12 | Pesos · meio-jogo | Meio-jogo acima do alvo e finais abaixo no TUNE. Ajustar os pesos em direções independentes antes de mexer no orçamento. |
| David Bronstein | 1948–1960 | -2,15 | +5,87 | Busca · meio-jogo | TUNE +5,87 cp e meio-jogo +10,6. Usar o consumo efetivo para reduzir o teto, com um controle no sentido oposto. |
| Fabiano Caruana | 2014–2022 | +0,10 | -5,44 | Pesos · abertura | Abertura −14,4 cp em TUNE. Preservar a faixa de nós da âncora ao testar mobilidade e segurança. |
| Mikhail Chigorin | 1889–1904 | +1,20 | +0,43 | Pesos · abertura | FIT/TUNE globais próximos do alvo. Testar pequenas alterações de abertura com controle de pressão no meio-jogo. |
| Ding Liren | 2017–2019 | -2,07 | +9,10 | Busca · meio-jogo | TUNE +9,1 cp e maior excesso no meio-jogo. Cruzar o teto realmente atingido e testar menor pressão. |
| Max Euwe | 1934–1939 | +0,33 | -9,03 | Busca · meio-jogo | TUNE −9,03 cp e meio-jogo −15,2. Aumentar o teto baixo e controlar o efeito da mobilidade. |
| Nona Gaprindashvili | 1962–1985 | -1,59 | +3,15 | Pesos · finais | Médias compatíveis em desenvolvimento e maior distância nos finais de TUNE. Comparar conversão e atividade sem subir a força geral. |
| Boris Gelfand | 2004–2013 | -0,18 | +1,77 | Pesos · finais | Âncora com médias de desenvolvimento próximas. Ajustar finais de forma conservadora e confirmar a estabilidade em outro painel de desenvolvimento. |
| Efim Geller | 1952–1972 | +1,60 | -6,87 | Busca · meio-jogo | TUNE −6,87 cp e maior perda no meio-jogo. Explorar aumentos pequenos em torno de um teto de 40 mil nós. |
| Hou Yifan | 2010–2017 | -0,65 | -7,52 | Busca · finais | TUNE −7,52 cp, déficit em meio-jogo e finais. Priorizar profundidade, pois a âncora visita poucos nós frente ao teto nominal. |
| Judit Polgár | 2000–2005 | -6,37 | +9,83 | Estratificação · finais | FIT −6,37 e TUNE +9,83 cp. Comparar ambas as direções em posições balanceadas antes de alterar a força global. |
| Sergey Karjakin | 2009–2016 | +0,18 | -10,14 | Busca · finais | TUNE −10,14 cp, com −17,7 nos finais. Combinar maior profundidade com peões passados e defesa para sair da grade já medida. |
| Paul Keres | 1937–1962 | +2,66 | -2,24 | Provisório · finais | A âncora recente tem médias compatíveis, mas confirmação independente dos finais é escassa. Tratar o ajuste e os confrontos como provisórios. |
| Viktor Korchnoi | 1974–1981 | -7,23 | +6,06 | Homologado em 13/12/2026 | A receita final passou com FIT −2,2111, TUNE +4,8550 e TEST diagnóstico −0,2561 cp. Removido da matriz ativa. |
| Alexandra Kosteniuk | 2008–2010 | +11,98 | -4,33 | Estratificação · abertura | FIT +11,98 e TUNE −4,33 cp, com abertura −11,7 no TUNE. Testar ambos os sentidos com poucos nós e reamostrar TUNE por cor e tática quando faltarem finais suplementares. |
| Peter Leko | 2000–2009 | -1,54 | +2,94 | Preferências · meio-jogo | Médias V5 na faixa, mas meio-jogo fora dela. Manter o piloto de preferências guardadas já em execução. |
| Henrique Mecking (Mequinho) | 1970–1978 | +0,62 | -0,35 | Preferências · meio-jogo | Médias V5 próximas de zero sem atingir o gate completo. Priorizar comparação cega do piloto já em execução. |
| Paul Morphy | 1857–1863 | +7,86 | -2,62 | Provisório · abertura | FIT e TUNE divergentes, abertura abaixo e meio-jogo acima no TUNE. Tratar a evidência de finais e as novas partidas como provisórias. |
| Miguel Najdorf | 1946–1956 | -2,10 | +5,92 | Busca · meio-jogo | TUNE +5,92 cp, com meio-jogo +17,9 e final abaixo. Testar menos busca e efeitos distintos por fase. |
| Hikaru Nakamura | 2011–2019 | — | — | Exploração · meio-jogo | Sem relatório final de FIT/TUNE reutilizável. Começar com a receita histórica fixada e variar busca/regras táticas antes de refinar. |
| Ian Nepomniachtchi | 2016–2022 | +0,51 | -5,92 | Busca · finais | TUNE −5,92 cp, com final −11,3. Testar aumento verificável de busca antes de alterar iniciativa. |
| François-André Danican Philidor | 1749–1795 | — | — | Provisório · finais | Amostra mínima e material didático misturado. Filtrar contexto e medir um perfil provisório conservador de peões em partidas técnicas. |
| Harry Nelson Pillsbury | 1895–1904 | +0,39 | +5,54 | Busca · meio-jogo | TUNE +5,54 cp, meio-jogo +11,3. Reduzir nós efetivos ao redor da âncora V5, sem desmontar a técnica de finais. |
| Lev Polugaevsky | 1967–1981 | +2,57 | +0,34 | Pesos · abertura | Médias já próximas no desenvolvimento. Comparar pequenas correções de abertura e preservar a iniciativa do perfil. |
| Samuel Reshevsky | 1935–1960 | +9,92 | -3,26 | Estratificação · meio-jogo | FIT +9,92 e meio-jogo TUNE −18,3. Explorar ambos os sinais e controlar a mistura de posições. |
| Alexei Shirov | 1992–2002 | -0,83 | +0,93 | Pesos · abertura | Âncora com médias próximas. Testar no desenvolvimento se a atividade na abertura se mantém com segurança tática. |
| Nigel Short | 1987–1995 | -2,95 | -2,87 | Pesos · abertura | Médias levemente abaixo e abertura mais distante. Testar iniciativa da abertura antes de aumentar orçamento. |
| Howard Staunton | 1840–1851 | +16,67 | +12,21 | Busca · abertura | FIT +16,67 e TUNE +12,21 cp. Enfraquecer a busca em passos amplos e conservar estrutura e restrição. |
| Peter Svidler | 1997–2017 | +3,39 | -10,17 | Estratificação · abertura | FIT +3,39 e TUNE −10,17 cp. Medir abertura e segurança nos dois sentidos usando painel estratificado. |
| Jan Timman | 1981–1993 | -5,95 | -9,54 | Busca · meio-jogo | FIT −5,95 e TUNE −9,54 cp. Aumentar profundidade efetiva em abertura e meio-jogo. |
| Wesley So | 2015–2022 | -3,74 | +6,14 | Estratificação · meio-jogo | FIT −3,74, TUNE +6,14 e meio-jogo +18,4. Controlar diferenças dos painéis antes de alterar a força. |
| Johannes Zukertort | 1871–1887 | -2,60 | +3,23 | Pesos · abertura | Médias dentro da faixa, teto de 50 mil nós e abertura com maior desvio. Comparar estabilidade antes de aumentar busca. |

## Como os experimentos funcionam

- Os [dois pilotos](https://github.com/carloshgalves/chessCupMotorSimulation/actions/runs/48900632387) usam o [modelo de preferências por fase](HISTORICAL_ENGINE_CALIBRATION.md). As configurações que se aplicam a eles estão no piloto. Os dois ficam fora da matriz nova.
- Dos outros 30 jogadores, 28 partem de uma receita anterior verificada por SHA-256 do arquivo, relatório, corpus, perfil, livro e executáveis. Nakamura e Philidor usam os perfis iniciais do projeto. O preflight testa todas as propostas da primeira passagem na fase escolhida, uma decisão do Stockfish e o início de uma partida contra Simple.
- Para os nove casos de pesos, a busca fica fixa ao redor da receita escolhida. Variamos os dois grupos de parâmetros em ambos os sentidos e em combinações. Todos os pesos são estáticos durante as partidas. Para os 11 casos de busca direcional, usamos os nós visitados, a profundidade e um controle contrário. Nakamura explora os dois sentidos. Excluímos combinações idênticas comprovadas pelo relatório e pela rodada atual. O segundo ajuste usa passos menores de avaliação e a telemetria do vencedor do primeiro.
- Os seis casos com grande variação entre painéis usam uma amostra suplementar balanceada por fase, cor e presença de captura ou xeque no lance humano. Chigorin, Gelfand e Shirov também passam pelo controle suplementar quando há cobertura. Sem oito posições por fase no suplemento dos seis casos, medimos a sensibilidade com uma subamostra estratificada de TUNE, identificada como dependente.
- Para Keres, Morphy e Philidor usamos uma passagem com perturbações menores. A confirmação independente de Keres segue pendente. Morphy tem apenas quatro finais reservados no recorte original. Para Philidor excluímos contextos sinalizados e desativamos o livro por falta de cobertura das duas cores. Há três posições de FIT e uma de TUNE por fase. Os três continuam provisórios. Os [achados adicionais](HISTORICAL_CORPUS_ACQUISITION.md) aguardam revisão e não entram nestes ajustes.

## Como interpretar os resultados

A triagem por lances distintos ocorre em FIT. Até oito receitas seguem para FIT completo e até seis para TUNE, incluindo controles. O Stockfish reavalia o conjunto de lances a cada comparação. A classificação prioriza os limites bilaterais e os desvios por fase, cobertura, erros graves e mates. Depois entram a estabilidade no suplemento e a distância de estilo em TUNE. Medimos a diferença absoluta entre médias das oito características do piloto, com peso duplo na fase em foco e contribuição limitada a 0,20 na função de seleção. Essas tendências são indicadores descritivos. Uma fase com poucos exemplos requer análise separada.

O relatório de seleção é gravado antes da avaliação reservada. Cada receita escolhida enfrenta Simple com cores invertidas nas profundidades 10 e 16, relógio 10+2 e teto de nós comum ao par. O livro pessoal usa FIT quando disponível. As partidas ficam em arquivos JSON com PGN e metadados. Interrupções e quedas de tempo ficam sinalizadas. Quatro partidas verificam jogabilidade. A validação histórica exige outras séries com adversários comuns e posições compartilhadas. TEST já consultado é diagnóstico e só roda após aprovação em desenvolvimento. Permanecem os [critérios de produto](cp-global-qualification.md) e a revisão humana antes de qualquer promoção.

## Execução e retomada

O [workflow](../.github/workflows/roster32.yml) valida o complemento exato dos congelados. Em main, alterações no fluxo ou no manifesto iniciam apenas o preflight. Para iniciar a calibração, o parâmetro de disparo manual `preflight` exige o identificador de uma verificação bem-sucedida no mesmo commit. Revise os resultados dos 15 pares e confirme a situação dos pilotos antes do disparo.

Cada grupo compartilha o runner e tem até dois processos, diretórios e checkpoints separados. Após a homologação de Korchnoi, o grupo de Caruana tem um processo. O passo de calibração começa depois de abrir os motores de todos os processos presentes no grupo. Há até cinco segmentos por dupla, com 315 minutos nos quatro primeiros e 180 no último. A retomada verifica o vínculo com a implementação, perfis, receitas e posições. Uma partida interrompida pelo limite do segmento é refeita. Consulte os artefatos `roster32-<dupla>-s<N>`, os registros de seleção e o `report.json` por jogador. A ausência de relatório final indica trabalho incompleto.
