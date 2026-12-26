# Qualified product runtime v1

This opt-in mode uses four frozen motor bases: Fischer original d16, Tal Balanced
d16, Karpov Restriction d16, Kasparov Initiative d20. All have a 5M node cap,
internal books disabled, and frozen historical FIT-only external books. No
neural override, rating conversion or age segmentation.

Prepare from the exact Rodent binary and the pinned PGN snapshot:

    python -m chesssim.qualified_runtime prepare --rodent /path/to/rodent
    python -m chesssim.qualified_runtime check --rodent /path/to/rodent

The preparation needs network access to the pinned source, and creates a new
qualified-product-v1 directory alongside the original engine files. A mismatch
in binary, profile or historical book aborts without publishing the directory.
No network is used when playing a qualified game. Do not replace the frozen
bundle with another engine build.

Arena: select Personalidades > Homologadas in Duelo, Copa or Liga. Duelo uses
the previously validated unclocked product integration; Cup and League retain
their respective clocks. Only the four qualified participants may compete in
this mode. Legacy options are unchanged; qualified competition results are
excluded from the legacy experimental Elo ledger, not silently mixed in.

PGNs record the personality mode, per-side book and profile identity, depth,
node cap and opening seed/game number. League and Cup snapshots bind resources
on first execution and require the same identity upon resumption. Historical
PGNs remain readable without the installed runtime. A missing or mismatched
bundle fails closed.

The integration workflow checks real bounded runs through all three execution
paths; bounded smoke games are not competitive qualification results. Complete
game evidence comes from runs 45401078247, 45408582198 and 45439726540. The
separate legacy CLI tournament remains unchanged.

## Modo Jogar

O modo Jogar oferece as mesmas personalidades homologadas. O servidor confere motor, perfil e repertório por SHA-256 antes da partida, a cada lance do motor e ao retomar uma partida interrompida. A busca segue a receita congelada, inclusive por fase, e o jogador escolhe só o adversário, a cor e o relógio. A semente do repertório é sorteada a cada partida e fica no PGN.

Quando o pacote do registro atual está instalado, Homologadas é a opção inicial. Sem ele, a tela mostra o comando `prepare` e mantém o Legado. Cada mudança no registro exige um novo `prepare`. Partidas antigas continuam legíveis depois disso, mas uma partida interrompida só pode ser retomada com o mesmo motor. O resultado fica em Minhas Partidas e não altera o Elo.

## Tempo por lance nas partidas com relógio

O Rodent ignora o relógio quando recebe um limite de profundidade ou de nós. Por isso, nas partidas com relógio, cada busca recebe também um tempo máximo: um vigésimo do tempo que resta mais 80% do incremento, sem passar de metade do relógio. O cálculo está em [`clock_guard.py`](../src/chesssim/clock_guard.py) e vale para duelos, Copa e modo Jogar.

O teto só age quando o orçamento do motor já não cabe no relógio. Em 10+2, uma busca de 10 segundos fica intacta enquanto restarem cerca de 170 segundos. Num computador lento, ele age mais cedo e o motor joga um pouco mais fraco em vez de perder por tempo. Partidas limitadas só pelo relógio mantêm a gestão de tempo do próprio motor. O PGN dos duelos e da Copa registra a regra no cabeçalho `ClockGuard`.

As quatro partidas com relógio da [calibração por força](STRENGTH_EQUIVALENCE.md) não usam este teto. Elas continuam verificando se a receita inteira cabe em 10+2.
