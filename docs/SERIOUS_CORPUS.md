# Partidas sérias e prioridade do auge

O mantenedor definiu a regra em 24/12/2026: a força de cada motor é a do jogador no auge, e as demais partidas só entram quando o corpus do auge é insuficiente.

## O que entra

O [módulo](../src/chesssim/serious_corpus.py) lê o arquivo de cada jogador no PGN Mentor e aceita partidas presenciais, datadas e terminadas. Ficam fora blitz, rápidas, online, às cegas, simultâneas, com vantagem material, por correspondência, em consulta, contra computador, variantes, exibições e treinos. Desempates só são excluídos a partir de 1987, porque os anteriores eram partidas lentas. O filtro usa o nome do evento e o local. Um evento rápido sem essa indicação no nome pode passar.

O [censo](evidence/serious-corpus-census.json) traz as contagens por jogador, dentro e fora do auge, e o motivo de cada exclusão. Os PGNs ficam fora do repositório. O censo cobre os arquivos consultados e não prova que todas as partidas do jogador foram encontradas.

## Extensão da amostra

A `EXTENSION`, no [código](../src/chesssim/strength_equivalence.py), foi fixada com SHA-256 antes de qualquer medição. Aplica-se apenas a jogadores fora do registro.

- **Margens:** todas as do `CRITERION`, sem mudança. As homologações anteriores continuam válidas e não precisam ser refeitas.
- **Amostra:** até 300 posições por fase em FIT e 600 na confirmação, com até duas por fase e partida. As partidas mantêm o braço em que estavam.
- **Auge primeiro:** em cada fase entram primeiro as posições do auge. Só se faltarem entram as dos anos mais próximos, que nunca passam da metade.
- **Verificação do auge:** quando a confirmação usa outros anos, a estimativa global calculada só com o auge também precisa ficar dentro da margem.
- **Receita:** um orçamento único. Se o FIT mostrar uma diferença acima de 0,5 ponto em alguma fase, o orçamento passa a ser por fase.
- **Tentativas:** a confirmação reutiliza posições já medidas. Para compensar, o intervalo é de 90% na primeira decisão, 95% na segunda e 96,67% na terceira.
- **Repertório de aberturas:** não muda.

O [plano](evidence/strength-equivalence-extension-plan.json) cobre 20 dos 21 pendentes. Timman e Wesley So entraram depois de a segunda tentativa ficar inconclusiva. Philidor não tem partidas suficientes. Morphy, Staunton e Zukertort quase não ganham posições, e o resultado provável é continuarem inconclusivos.

Uma aprovação pela extensão ainda exige a [revisão de conversão e defesa](CONVERSION_DEFENSE.md) e a aprovação expressa do mantenedor.
