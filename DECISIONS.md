# Decisões

Cada item diz o que mudou em relação à SPEC (ou onde ela deixava em aberto), e por quê.
**Status:** `aceita` = você confirmou · `padrão` = escolhi para não travar; troque se discordar.

## D01 · Windows no lugar do WSL — aceita (27/12/2026)
A SPEC pede WSL, mas a máquina só tem a distro interna do Docker. O projeto roda no Windows e o CI
testa em Windows e Linux.

## D02 · venv + pip no lugar do uv, por enquanto — padrão
O `uv` não está instalado e a instalação não foi autorizada. As versões ficam fixadas em
`constraints.txt`, que faz o papel do `uv.lock`. O `pyproject.toml` é padrão: migrar depois é rodar
`uv lock` e trocar os comandos do CI e do CLAUDE.md.

## D03 · Fases em sequência, na mesma sessão — aceita (27/12/2026)
A SPEC pede uma fase por sessão com aprovação entre elas. Você pediu para seguir direto. Cada fase
continua tendo os próprios testes e o próprio commit.

## D04 · Regras próprias no lugar do pandera — padrão
A SPEC aceita a alternativa. A Portaria precisa do motivo por linha e coluna, em português, com aviso
separado de erro e sem passar por `float`. Com regras próprias isso é direto, e o pandas sai da
lista de dependências.

## D05 · Amostras não imitam empresa real — padrão
CNPJ sorteado pode existir de verdade. Os numéricos usam ordem 98xx (filial de número 9.800 em
diante) e os demais têm letras.
