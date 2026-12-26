# Arena local de confrontos — issue #22

A Arena é um serviço **local, opt-in** para configurar duelos Rodent IV no
navegador. É separado de `chesssim watch`, que **permanece somente leitura**.
O motor externo não é incluído no projeto nem distribuído pelo instalador.

## Pré-requisitos

- Python/ChessSim instalados e Rodent IV funcional no computador.
- O [pacote homologado](QUALIFIED_PRODUCT_RUNTIME.md) preparado na pasta do Rodent.
- O browser no mesmo computador que executa o servidor. Não há rede pública.
- A pasta de saída é escolhida **na CLI**, nunca enviada pelo navegador.

## Iniciar uma arena

Em uma nova aba do terminal:

~~~bash
cd ~/Projetos/GitHub/chessCupMotorSimulation
source .venv/bin/activate
export RODENT_IV_HOME="$HOME/Projetos/Engines/rodent-qualified/rodent"
python -m chesssim arena --out runs/arena-local --port 8766
~~~

O processo imprime uma URL com um token aleatório após `#token=...`.
**Copie essa URL inteira do terminal para o navegador local**. O token não
é enviado pela rede na URL HTTP; é usado apenas nos cabeçalhos das ações
de início/parada. Não publique nem compartilhe esse endereço completo.

A página mostra os 64 nomes do elenco; apenas personalidades homologadas podem
ser selecionadas. As demais aparecem com a indicação “em breve”. Homologação de
produto **não certifica autenticidade estilística**.

## Configuração

- **Brancas e pretas** são selecionadas individualmente. É possível
  inverter o emparelhamento antes de iniciar.
- Perfil, repertório e busca são os da homologação de cada jogador e não podem
  ser alterados na página.
- O relógio é opcional: `classical`, `rapid`, `blitz`, `bullet` ou personalizado.
  Com relógio, o confronto tem uma partida com cada cor.
- A cada confronto a página sorteia a semente que escolhe as linhas dentro do
  repertório. Semente e limite de lances não aparecem na tela; continuam
  registrados nos artefatos e disponíveis na CLI.

A interface mostra só o que interessa a quem joga ou assiste. Informações de
diagnóstico (motor, hashes, proveniência, cobertura) ficam nos arquivos e na API.

A ficha de cada jogador mostra a fase da carreira representada, quando houver.
Nenhum jogador é rotulado como historicamente validado sem os experimentos
e as provas documentais correspondentes. Não há cálculo de Elo na arena.

## Jogar e assistir

1. Escolha os participantes e, se quiser, o relógio.
2. Clique em **Iniciar confronto**. Somente uma execução pode estar ativa
   no serviço local por vez; outras tentativas recebem HTTP 409.
3. A arena grava metadados em `runs/arena-local/session-*/session.json`.
   Os PGNs e resumos são armazenados sob `duels/`, sem apagar partidas
   existentes. A interface acompanha automaticamente o tabuleiro no quadro
   à direita; é possível abrir o visor em outra aba.
4. Ao concluir, o resultado é lido do `summary.json` gerado pelo motor.
   Fechar ou recarregar a página não perde os artefatos. Reiniciar a arena
   volta a exibir a última sessão armazenada, sem reexecutá-la.
5. **Solicitar parada** sinaliza ao motor para encerrar após a busca em
   andamento. O arquivo/resultado inconclusivo não é tratado como vitória
   ou empate. A parada não interrompe preemptivamente a busca UCI.

Uma sessão marcada `RUNNING` no disco após falha ou desligamento é
apresentada como **INTERRUPTED** quando a arena reinicia; nunca é retomada
automaticamente. O motor antigo deve ter sido encerrado antes de iniciar
nova execução. O limite de parede por partida pode ser controlado:

~~~bash
python -m chesssim arena --out runs/arena-local \
  --max-game-wall-seconds 3600
~~~

O tempo de parede é verificado **entre lances**, não encerra imediatamente
uma chamada UCI bloqueada e não corresponde à derrota por tempo do xadrez.
Ao encerrar a arena por Ctrl+C, ela solicita parada cooperativa e aguarda a
limpeza dos subprocessos executados por essa instância.

## Barra de avaliação

Os tabuleiros têm o botão **Avaliação**, que mostra ou esconde a barra do
Stockfish. A escolha fica salva no navegador. Em Duelo, Copa e Liga ela começa
ligada; em **Jogar**, desligada. O servidor analisa a posição por 0,25 s, com uma
thread e prioridade baixa, em um processo separado dos motores da partida; a
avaliação não influencia os lances. O Stockfish é procurado em
`CHESSSIM_STOCKFISH`, no `PATH` e em `/usr/games/stockfish`. Sem ele, o botão
não aparece.

## Partidas simultâneas

Copas, Ligas e Campeonatos dividem as mesmas vagas: até 6 partidas ao mesmo tempo, ou metade dos processadores lógicos em máquinas menores. `--parallel-games N` aceita de 1 a 8. Vários torneios podem ficar abertos juntos; cada vaga que abre vai para o torneio com menos partidas em andamento.

- **Copa:** um confronto iniciado mantém a preferência até ter vencedor, com os desempates em sequência. As vagas restantes seguem a ordem da chave. Se a rodada já não tem confrontos a começar, a seguinte avança com os que estiverem definidos.
- **Liga, Campeonato e Torneio Feminino:** a rodada é simultânea e a próxima espera todos os resultados. Ninguém joga duas partidas ao mesmo tempo no mesmo torneio.
- **Pausar** espera as partidas em andamento; **Parar agora** interrompe todas as daquele torneio, e elas recomeçam do início. Os outros torneios continuam.
- **Se uma partida falha**, as outras terminam e contam antes de o torneio parar.
- **Duelo, Jogar e a análise de estilo** continuam exclusivos: não começam com um torneio em andamento, nem o contrário.

No clássico e no rápido, cada lance costuma ter um orçamento fixo de cálculo, e a simultaneidade só muda a duração. Em ritmos curtos o relógio limita o cálculo; por isso as vagas não passam do que o processador comporta.

## Estatísticas do evento

A aba **Estatísticas** de cada Copa, Liga ou Campeonato mostra fase, posição, Elo inicial e atual (final quando o evento termina), variação, performance e campanha de cada enxadrista. Ela se atualiza a cada partida concluída ou iniciada. Passar o mouse sobre um dos últimos resultados mostra o adversário, a cor e, na Copa, o ritmo.

- **Elo inicial:** o que o jogador tinha quando a primeira partida do evento começou. Outro torneio simultâneo não o altera.
- **Elo atual:** o inicial mais as partidas deste evento. Pode diferir do Elo geral da História, que soma todos os eventos, na ordem em que as partidas terminam. Cada ritmo tem o seu, e a Copa permite escolher entre os que já foram jogados; o armagedom não conta.
- **Performance:** média do Elo inicial dos adversários mais a diferença correspondente ao aproveitamento, limitada a 800 pontos.
- **Posição na Copa:** campeão, quem segue na disputa e eliminados; em cada grupo, rodada alcançada, aproveitamento e vitórias. Empates em tudo dividem a posição.

Simulações rápidas não têm Elo nem performance.

## Lista de rating

A aba **Rating** mostra o Elo atual de todos os enxadristas que já jogaram em cada ritmo, com a variação na última partida, o pico e a campanha. Ela se atualiza quando qualquer partida termina.

## Empates sem material

Copas, Ligas, Campeonatos, Duelos com personalidades homologadas e Jogar terminam em empate
quando não há peões, torres nem damas e cada lado tem no máximo uma peça menor,
ou quando restam dois cavalos contra o rei. É mais amplo que a regra da FIDE:
em Rei e Bispo contra Rei e Cavalo existe mate com a colaboração do adversário,
mas não há como forçá-lo. Tripla repetição e 50 lances também encerram a partida.
Os experimentos de calibração continuam com a regra anterior.

## Modelo de segurança

- O serviço escuta **somente `127.0.0.1`**. Não aceita conexões externas.
- O navegador não pode fornecer comandos shell, executáveis, paths de
  saída, nomes de arquivos arbitrários ou parâmetros UCI desconhecidos.
- Iniciar/parar exige token de sessão de alta entropia em um cabeçalho
  `X-Chesssim-Token`, além de `Origin` e `Host` locais esperados.
- Requisições POST têm corpo JSON limitado a 4096 bytes, rejeitam campos
  duplicados, tipos incorretos e configurações incompatíveis.
- O visor `/viewer` reutiliza a interface somente leitura; o CSS/JS são
  empacotados localmente, sem dependências remotas. O iframe é liberado
  exclusivamente na mesma origem da arena.
- Só uma partida por vez pode consumir os recursos do motor. Para reduzir
  risco de sobrecarga, os limites do navegador são mais restritos que a CLI
  de pesquisa e o processo verifica tempo de parede.
- **Limitação:** um processo malicioso já executando na mesma conta local
  pode acessar o ambiente e ver o terminal/token. Esse mecanismo não é
  isolamento de sistema operacional nem autenticação multiusuário. Não
  exponha a porta por reverse proxy ou encaminhamento de rede.

## Evidências de teste

~~~bash
python -m pytest -q tests/test_arena.py tests/test_live_board.py
python -m chesssim arena --help
~~~

O CI testa servidor HTTP real em loopback, fluxo de duelos com runner
controlado, controle de acesso, bloqueio de corrida, sessões persistentes,
fichas de proveniência e leitura dos PGNs. **Não substitui** o aceite com
Rodent IV real e inspeção visual no Debian do operador.
