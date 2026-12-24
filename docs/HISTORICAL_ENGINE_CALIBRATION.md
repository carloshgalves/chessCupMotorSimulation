# Estratégia de calibração histórica dos motores

O objetivo é aproximar 64 jogadores diferentes em força prática, decisões características por fase e comportamento em partidas completas. Cada motor deve ter um período de referência explícito. O [registro de produto](../src/chesssim/data/qualified_game_assets.json) preserva receitas exatas e decisões de aceite, incluindo exceções e confirmações pendentes.

A [matriz do grupo original de 32 jogadores](ROSTER32.md) detalha a estratégia e os limites de evidência para cada jogador. Após a homologação de Korchnoi em 13/12/2026, restam 31 pendentes. Consulte a [auditoria individual](ELIGIBILITY_AUDIT_2026-12-13.md) antes de escolher novos ajustes.

## Escolha da estratégia

Para os 31 pendentes, a estratégia vigente é a [calibração por força primeiro com equivalência pré-registrada](STRENGTH_EQUIVALENCE.md). Ela preserva o perfil de estilo, ajusta apenas o orçamento de busca em FIT e decide em TUNE e TEST com intervalos por partida. A tabela abaixo continua valendo para diagnosticar falhas dessa calibração.

| Evidência em desenvolvimento | Estratégia aplicável |
| --- | --- |
| A força está acima ou abaixo do alvo e o efeito aparece de forma semelhante nas fases. | Use a busca direcional de Rodent em profundidade, nós efetivos e pesos. Compare contra a âncora, preserve receitas com lances diferentes e use o limite de passagens do protocolo. |
| A média geral está na faixa, mas há um desvio por fase ou o perfil joga como o genérico. | Inspecione a fase e a distribuição de erros. Preserve a força da âncora e teste preferências aprendidas entre lances de qualidade semelhante. Use controles genérico e trocado nas mesmas posições. |
| FIT e TUNE divergem muito ou o resultado é sensível à composição do painel. | Audite a mistura de posições, anos, cores, adversários e dificuldades. Fixe painéis estratificados antes da seleção e confira o desempenho em jogos independentes. |
| A cobertura histórica é insuficiente. | Busque e audite novas fontes antes de recalibrar. Se a lacuna persistir, registre cada fase com evidência insuficiente e use uma aproximação de produto rotulada, com repertório documentado e um perfil compartilhado ou conservador como base. Partidas sintéticas ou reconstruções ficam fora dos conjuntos de evidência histórica. |

Mantenha o confronto contra Simple como controle de jogabilidade e a comparação bilateral de centipeões como medida pareada de qualidade. O alvo global de ±1 cp é descritivo na política atual. Preserve os limites de fase, distribuição de erros, sensibilidade a mates e os intervalos por partida. Use o [protocolo global vigente](cp-global-qualification.md) para interpretar cada margem. As séries de ajustes anteriores, os resultados de Maia79 e os experimentos DSC são controles e evidência sobre as estratégias já tentadas. A escolha de um método novo deve responder ao critério que falhou.

## Piloto de Mequinho e Leko

A [V5](https://github.com/carloshgalves/chessCupMotorSimulation/actions/runs/48779001522) encerrou os dois perfis dentro das margens médias de FIT/TUNE, sem elegibilidade para TEST. O piloto parte das receitas exatas dessa execução, com verificação do SHA-256 dos arquivos do Actions, perfil em bytes, corpus, repertório e binários. Profundidade e teto de nós continuam fixos para cada âncora.

- O Rodent fornece o lance de referência. Stockfish MultiPV oferece até cinco candidatos. O treino usa decisões genuínas de FIT, fora dos primeiros 16 meios-lances, quando o lance humano integra o conjunto competitivo. Um modelo logístico regularizado por fase aprende preferências observáveis, como capturas, atividade de peças e aproximação ao rei, descontando a qualidade medida no mesmo tabuleiro.
- O filtro inicial permite até 25 cp diante da melhor alternativa analisada. Uma confirmação por busca forçada mais profunda verifica a proposta frente ao lance do Rodent. Em posições com mate sensível ou sem alternativa elegível, mantém-se a âncora. O avaliador bilateral independente usa as profundidades adaptativas do protocolo vigente.
- O piloto compara o Rodent intacto, a ordenação genérica por qualidade, o perfil histórico trocado e duas intensidades do perfil correto. Só seleciona uma intensidade em TUNE se houver suporte em todas as fases, melhoria de identidade frente aos controles, mudanças observáveis e critérios bilaterais de desenvolvimento satisfeitos. O TEST existente é diagnóstico e só é avaliado após o bloqueio da seleção.
- O workflow verifica os dois motores com UCI real antes de liberar os jobs longos. Os jobs usam até 24 horas de orçamento alocado, em fatias retomáveis de até 315 minutos, com checkpoints associados ao código e à evidência de origem. O relatório registra suporte e falhas mesmo sem candidato elegível. O piloto gera candidatos experimentais.

## Evidência para homologação

Confirme a receita selecionada com partidas históricas novas. Avalie repertório, tendências e qualidade por abertura, meio-jogo e finais. Compare partidas completas com cores invertidas contra adversários comuns, em duas séries. A primeira começa da posição inicial com o livro histórico. A segunda parte de posições compartilhadas fora do livro. Registre resultados, conversão, defesa de posições inferiores, mudanças de estrutura e erros por fase. Use o [protocolo de adversários graduados](REAL85_GRADED_PHASE_ATTRIBUTION.md) para montar o painel competitivo.

O relatório de cada jogador deve separar evidência histórica, desempenho prático, identidade e decisão de produto. Revisite os 33 congelados antes do protocolo de força com a mesma matriz de evidência quando houver cobertura. Para as lacunas de Morphy, Keres e Philidor, siga a [aquisição suplementar](HISTORICAL_CORPUS_ACQUISITION.md).

## Conversão e defesa

A [revisão de conversão e defesa](CONVERSION_DEFENSE.md) aplica-se às receitas em calibração, às novas candidatas e aos perfis congelados. A promoção exige evidência das duas competências além dos critérios já descritos.
