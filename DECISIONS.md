# Decisões

Cada item diz o que mudou em relação à SPEC (ou onde ela deixava em aberto), e por quê.
**Status:** `aceita` = você confirmou · `padrão` = escolhi para não travar; troque se discordar.

## D01 · Windows no lugar do WSL — aceita (27/12/2026)
A SPEC pede WSL, mas a máquina só tem a distro interna do Docker. O projeto roda no Windows e o CI
testa em Windows e Linux.

## D02 · venv + pip no lugar do uv — aceita (27/12/2026)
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

## D06 · cp1252 entre utf-8-sig e latin-1 — padrão
A SPEC manda tentar `utf-8-sig` e depois `latin-1`. O Excel em português grava em cp1252, e o latin-1
transformaria travessão, aspas curvas e euro em caracteres invisíveis, sem erro. Quando o arquivo usa
essas posições, a leitura registra `cp1252`; nos demais casos continua `latin-1`.

## D07 · Fórmula sem resultado salvo recusa o arquivo — padrão
Com `data_only=True`, uma fórmula nunca calculada chega vazia. Em coluna opcional ela sumiria sem
rastro, então o arquivo é recusado com o endereço da célula.

## D08 · O que acontece com chave repetida no mesmo arquivo — padrão
Cópia exata: a primeira linha entra e as demais vão para a quarentena. Mesma chave com dados
diferentes: todas vão, porque não há como saber qual é a certa. `politica.chave_repetida: avisar`
aceita as repetições com aviso, para negócios em que repetir é legítimo.

## D09 · Conta do lote rejeitado — padrão
Lote rejeitado tem `aceitas = 0` e todas as linhas em quarentena. Assim `recebidas = aceitas +
quarentena` vale sempre, e o banco recusa um lote que não feche (CHECK).

## D10 · Visão `atual_<contrato>` por chave — padrão, vale você confirmar
Todo lote fica guardado inteiro. A visão que o Power BI lê mostra, para cada chave, a versão do lote
mais recente. Consequência: se uma venda **sai** do arquivo no reenvio, ela continua na visão, porque a
Portaria não tem como saber se o arquivo novo é completo ou parcial. A saída aparece no `comparar`.
Contrato sem chave não tem como substituir: a visão mostra a soma de todos os lotes.

## D11 · `.env` com senha para o Docker — padrão
O compose não sobe sem `POSTGRES_PASSWORD`. Uma senha de exemplo no arquivo seria um segredo no código.

## D12 · `portaria mapear`, comando novo — padrão
A SPEC pede aprovação do de-para e não diz por qual comando. `check` e `load` só avisam que ele existe:
assim o modelo nunca roda dentro de uma carga.

## D13 · `cloud` é o Ollama Cloud — padrão
Usa o mesmo cliente do modo local, sem dependência nova. Não foi testado de verdade, porque exige conta.

## D14 · Alerta compara o antes e o depois de cada carga — padrão
O alerta sai quando *aquele* lote mudou o mês fechado, inclusive quando uma venda sai do mês porque a data
mudou. Ele traz três números: no fechamento, antes e depois. Carregar um arquivo que não mexe no mês
fechado não repete alerta antigo. Refazer um fechamento guarda o anterior.

## D15 · Como a conciliação decide a categoria — padrão
Na mesma chave, primeiro conta o que mudou no valor; o que resta é "fora da janela". "Duplicidade" só vale
quando os valores são os mesmos e muda apenas quantas vezes aparecem: linha extra com valor novo é "valor
alterado". Os totais vêm de uma consulta separada da classificação, para que um erro nela apareça como sobra.

## D16 · Splink fora por enquanto — padrão
Em 224 cadastros, regras e `difflib` resolvem e cada sugestão se explica em uma frase. Splink entra se um cadastro
real tiver dezenas de milhares de linhas. Municípios com mais de 500 cadastros comparam só nomes iguais.

## D17 · A regra de nome não foi ajustada para acertar a amostra — padrão
As 14 sugestões erradas por nome parecido são os "II" plantados como armadilha. Excluir "II" levaria a precisão a
100% no papel, medindo a regra contra a armadilha que ela já conhece. Fica a pessoa decidindo e o número publicado.

## D18 · Cubo mínimo na Cortina — padrão
Esconder só os grupos pequenos de cada resposta não basta: total menos os grupos visíveis revela o escondido. Por
isso toda resposta sai do mesmo cubo, já sem as combinações pequenas. O custo: com muitas dimensões, mais dados ficam
de fora, e o total pode ser menor que o real. A resposta avisa com `parcial: true`.

## D19 · Exportar em ODCS fica para depois da v1.4 — padrão
A seção 4 da SPEC pede "se couber" e a seção 11 lista a exportação entre os próximos passos. O contrato tem poucas
chaves e nomes diretos, então a conversão pode ser feita depois sem mudar o formato atual.
