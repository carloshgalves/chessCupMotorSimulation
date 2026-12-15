# Rating das competições

Partidas reais concluídas da Liga, Copa e Arena podem contar no Elo local, inclusive com personalidades homologadas. A validação continua exigindo PGN legal, resultado comprovado e os recibos e hashes próprios de cada origem. O Armagedom assimétrico da Copa e as projeções estatísticas ficam fora do Elo.

Liga e Copa oferecem a opção de jogar com ou sem rating na criação. A escolha fica congelada no manifesto como rated, um booleano. Manifestos antigos sem esse campo mantêm a elegibilidade das partidas reais. A configuração não é reescrita na recuperação.

O relatório reconstrói o rating a partir do histórico validado. Isso recupera partidas concluídas sem executá-las outra vez. A identidade de cada partida impede contagem duplicada. Uma partida incompleta só entra depois de possuir resultado final válido. Os rankings são separados por ritmo, incluindo um ranking isolado para partidas sem relógio.

A interface consulta os relatórios visíveis a cada três segundos, sem sobrepor consultas. O ranking oferece a tabela de variação por partida, com o rating anterior, o posterior e a variação de cada jogador. O perfil mostra também a última alteração. A ordem segue a regra já existente do cálculo, por criação do manifesto e identidade da partida.

O Elo local começa em 2500 e usa K=10. Esta escala acompanha os resultados das competições e não substitui uma estimativa de rating FIDE.

A verificação cobre recuperação sem alterar o acervo, repetição idempotente do cálculo, comprovação da proveniência homologada, exclusão de partidas inválidas, escolha de rating na Liga e Copa, atualização da interface e variação de ambos os jogadores.
