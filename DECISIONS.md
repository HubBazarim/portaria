# Decisões

Cada item diz o que mudou em relação à SPEC (ou onde ela deixava em aberto), e por quê.
**Situação:** `aceita` = o dono do projeto confirmou · `padrão` = escolhida durante a construção, que foi feita com o
Claude Code; pode ser trocada.

## D01 · Windows no lugar do WSL — aceita (27/12/2026)
A SPEC original pedia WSL. O projeto foi feito e é usado no Windows, e o CI testa em Windows e Linux.

## D02 · venv + pip no lugar do uv — aceita (27/12/2026)
Para não exigir mais um programa instalado. As versões ficam fixadas em
`constraints.txt`, que faz o papel do `uv.lock`. O `pyproject.toml` é padrão: migrar depois é rodar
`uv lock` e trocar os comandos do CI e do CLAUDE.md.

## D03 · Fases em sequência, na mesma sessão — aceita (27/12/2026)
A SPEC original pedia uma fase por sessão, com aprovação entre elas. O dono do projeto preferiu seguir direto. Cada fase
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
essas posições, a leitura registra `cp1252`; nos demais casos continua `latin-1`. UTF-8 com poucos bytes estragados é
recusado, com o número da linha: cair em `latin-1` trocaria todos os acentos do arquivo. Acento já trocado na origem
("JÃºlia", "JOSÃ‰", "Nº" como "NÂº") entra com aviso, em CSV e em Excel. Escapa o "à" solto entre espaços, que não dá
para distinguir de um texto certo.

## D07 · Fórmula sem resultado salvo recusa o arquivo — padrão
Com `data_only=True`, uma fórmula nunca calculada chega vazia. Em coluna opcional ela sumiria sem
rastro, então o arquivo é recusado com o endereço da célula. Fórmula calculada que deu vazio é aceita: o XML distingue
"sem resultado" de "resultado vazio". A busca vale também para programas que gravam o XML com prefixo (`<x:f>`).

## D08 · O que acontece com chave repetida no mesmo arquivo — padrão
Cópia exata: a primeira linha entra e as demais vão para a quarentena. Mesma chave com dados
diferentes: todas vão, porque não há como saber qual é a certa. `politica.chave_repetida: avisar`
aceita as repetições com aviso, para negócios em que repetir é legítimo.

## D09 · Conta do lote rejeitado — padrão
Lote rejeitado tem `aceitas = 0` e todas as linhas em quarentena. Assim `recebidas = aceitas +
quarentena` vale sempre, e o banco recusa um lote que não feche (CHECK).

## D10 · Venda que some no reenvio — decidida em 27/12/2026, depois de pesquisa
**Regra.** A venda continua na visão `atual_<contrato>`, e a falta é avisada. A Portaria compara os meses que vieram
no arquivo novo com o que já valia e mostra, no terminal, na página e na mensagem, quais linhas faltaram e quanto
somam. Uma pessoa decide retirar do total, e a retirada pode ser desfeita. Nenhuma linha é apagada de `dados_*`.

**Por quê.** Faltar no arquivo não prova cancelamento: pode ser um arquivo incompleto. O
[dbt](https://docs.getdbt.com/reference/resource-configs/hard-deletes) ignora ausências por padrão e só as trata como
exclusão quando pedem. O [Airbyte](https://docs.airbyte.com/platform/using-airbyte/core-concepts/sync-modes) só troca
tudo no modo de substituição completa. O
[Microsoft Entra](https://learn.microsoft.com/en-us/entra/identity/hybrid/connect/how-to-connect-sync-feature-prevent-accidental-deletes)
para quando há exclusões demais. Na nota fiscal eletrônica, cancelar é um
[evento registrado](https://www.confaz.fazenda.gov.br/legislacao/ajustes/2005/AJ007_05), não um sumiço.

**O argumento contra.** Se ninguém ler o aviso, uma venda cancelada continua inflando o total. Aceito esse risco porque
o oposto é pior: um arquivo pela metade apagaria vendas reais sem ninguém notar.

**Detalhes.** Mês que não veio não é tocado. Venda que mudou de mês ou está em quarentena não conta como falta
(para parcelas, veja abaixo). Venda
retirada que volta em outro arquivo vale de novo. Em mês fechado, retirar gera o alerta do Cartório. Quem recebe
arquivos só com novidades usa `politica: { linha_ausente: ignorar }`. Não há retirada automática. Contrato sem chave
não tem como comparar: a visão mostra a soma de todos os lotes. Venda que faltou e voltou em um envio mais novo não
espera mais decisão.

**Responder que não foi cancelada** (v1.8). Antes só dava para retirar, e a pergunta ficava aberta para sempre. Agora
"manter no total" encerra a pergunta, inclusive nos próximos envios em que a linha continue faltando.

**Uma decisão não desfaz a outra** (v1.9). Se há linha esperando resposta, "tirar" e "manter" valem só para ela. Na v1.8,
tirar uma venda cancelada levava junto a que alguém tinha mandado manter. Sem nenhuma esperando, "tirar" vale para as
mantidas e "devolver" traz as retiradas.

**Uma resposta por linha** (v1.10). Se duas vendas somem no mesmo mês, uma cancelada e outra esquecida, uma resposta única
deixava o total errado. Agora a página deixa marcar quais linhas saem e quais ficam, e o comando aceita `--item` com o número
da lista. A escolha direta vale também para linha já decidida e não mexe nas outras. Nenhuma linha vem marcada: marcar é ato
de quem decide, e um clique sem nada marcado é recusado.

**Chave que se repete** (`chave_repetida: avisar`). Aqui não há como manter a linha que faltou: sem identidade própria,
não dá para saber qual das parcelas sumiu. O envio novo troca todas as linhas da chave **no mês que veio**, e quando vêm
menos do que antes a Portaria avisa, com quantidade e valor de antes e de agora. Até a v1.7 a troca olhava só a chave: a
parcela de novembro apagava a de outubro, sem aviso. Na primeira carga depois de atualizar, as linhas que tinham sumido
voltam, e a Portaria diz quantas são e mostra as cinco primeiras, com o mês e o lote.

**Parcela que aparece em outro mês** (v1.9). O recibo estava em novembro e agora veio em outubro: a data foi corrigida ou
são duas parcelas? A Portaria pergunta quando o envio antigo já trazia o mês novo e, nele, não tinha esse recibo. Até a
resposta, contam os dois meses. O que escapa: se o envio antigo não trazia o mês novo, a data corrigida parece uma parcela
nova, e a linha antiga só é perguntada quando o mês dela vier.

Desde a v1.10, se o arquivo só traz meses posteriores ao da linha antiga, isso vira um aviso para quem opera, e não uma
pergunta por linha. É o caso do arquivo só de novembro, com a segunda parcela de todos. Antes, um único pagamento de novembro
no arquivo de outubro fazia a Portaria perguntar das 30 parcelas seguintes, e um clique tirava as 30 de outubro. O preço: se
era mesmo uma correção, os dois meses contam até chegar um arquivo que traga o mês antigo. O aviso diz isso.

Com `linha_ausente: ignorar`, nada disso é perguntado, nem a data corrigida: a parcela conta nos dois meses. É o que a opção
pede, porque ali cada arquivo só traz novidades.

**Processar de novo um arquivo que já entrou.** O mesmo arquivo não entra duas vezes, com duas exceções em que a recusa
esconderia algo: um envio mais novo passou por cima dele, ou o contrato mudou de versão. A Portaria avisa, e só
`--de-novo` (ou o botão "Fazer valer de novo", que a página mostra nesses casos) grava outra vez. O lote novo substitui o antigo, sem somar em dobro. Em contrato sem
chave isso não é oferecido, porque somaria.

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
alterado". Venda que veio, mas está em quarentena em um dos lotes, é "em quarentena", e não "saiu" (só em lotes gravados
da v1.5 em diante; os anteriores não guardaram essa informação). Os totais vêm de uma consulta separada da classificação, para que um erro nela apareça como sobra.

## D16 · Splink fora por enquanto — padrão
Em 224 cadastros, regras e `difflib` resolvem e cada sugestão se explica em uma frase. Splink entra se um cadastro
real tiver dezenas de milhares de linhas. Municípios com mais de 500 cadastros comparam só nomes iguais.

## D17 · A regra de nome não foi ajustada para acertar a amostra — padrão
As 14 sugestões erradas por nome parecido são os "II" plantados como armadilha. Excluir "II" levaria a precisão a
100% no papel, medindo a regra contra a armadilha que ela já conhece. Fica a pessoa decidindo e o número publicado.

## D18 · Cubo mínimo na Cortina — padrão
Esconder só os grupos pequenos de cada resposta não basta: total menos os grupos visíveis revela o escondido. Por
isso toda resposta sai do mesmo cubo, já sem as combinações pequenas. O custo: com muitas dimensões, mais dados ficam
de fora, e o total pode ser menor que o real. A resposta avisa com `parcial: true`. O contrato precisa de chave e não
pode aceitar chave repetida: sem isso, uma venda reenviada dez vezes pareceria um grupo de dez.

## D19 · Exportar em ODCS fica para depois da v1.4 — padrão
A seção 4 da SPEC pede "se couber" e a seção 11 lista a exportação entre os próximos passos. O contrato tem poucas
chaves e nomes diretos, então a conversão pode ser feita depois sem mudar o formato atual.

## D20 · Uniões de clientes guardam o par decidido, não o resultado — corrigida em 27/12/2026
Até a v1.4 o banco guardava as raízes do momento. Com duas uniões encadeadas, desfazer a primeira deixava outra que
ninguém tinha aprovado. Agora os grupos são calculados a partir dos pares em vigor, e a ordem das decisões não importa.
Desfazer uma união é dizer que os dois são diferentes, até alguém reabrir essa separação ou uni-los de novo. Par recusado, par desfeito e matriz com filial não podem ficar juntos nem por meio de um terceiro cadastro;
a sugestão que faria isso sai da fila, e a tela diz quantas saíram. Se alguém separou cadastros de um CNPJ, a
ferramenta para de unir sozinha aquele CNPJ e pergunta.

**Quando o CNPJ muda no cadastro** (v1.7). A união que a regra fez perde o motivo: ela é desligada e o par vai para a
fila, sem contar como separação. A que uma pessoa aprovou fica, com um aviso, porque pode haver outro motivo. CNPJ que
ficou vazio não contradiz a união. Cliente que saiu do cadastro continua no grupo, mas não pode ser o principal.
Banco criado até a v1.4: rode `portaria chaves sugerir` uma vez depois de atualizar, para refazer a `chave_final`.

## D21 · Mais de uma aba com dados recusa o arquivo — padrão
Sem `arquivo.aba` no contrato, ler só a primeira aba deixaria um mês inteiro de fora sem ninguém saber. O arquivo é
recusado e a mensagem lista as abas. Aba oculta não é lida, e isso é avisado.

## D22 · Falha inesperada sai com 4 — padrão
A SPEC define 0, 1, 2 e 3. Um erro não previsto saía com 1, que quer dizer "aceito em parte", e uma automação seguiria
em frente sem nada gravado. `PORTARIA_DEPURAR=1` mostra o detalhe.

## D23 · O visual da página — padrão
A tela responde primeiro "o que eu faço agora?". O resultado abre com a lista de próximos passos, e a lista de arquivos
mostra mês fechado alterado e linhas que faltaram, que a situação "aceito" escondia. A barra em forma de cancela mostra a
proporção entre aceitas e quarentena, sempre com os números escritos ao lado. Não há script, imagem nem fonte de fora:
a letra dos títulos é a Bahnschrift, do Windows, com substitutas nos outros sistemas. A conferência não guarda o
arquivo; por isso a página o pede de novo na hora de gravar.

## D24 · Contrato não muda o total do que já está gravado — corrigida em 27/12/2026
Até a v1.6, pôr uma coluna nova na chave fazia as linhas antigas sumirem do total, e tirar a chave fazia o contrário:
somava todos os envios. A tela dizia "tudo certo". A v1.7 recusava parte dos casos. Na v1.8 a regra em uso fica guardada na
tabela `base_total` (chave, valor, período, tipos e troca por mês), e toda carga, fechamento ou retirada é comparada com ela.

| Mudança, com dados gravados | O que acontece |
|---|---|
| Chave | recusada |
| Tipo de uma coluna que já tem dados | recusada: texto "05/10/2026" lido como data virava 10 de maio no PostgreSQL |
| Coluna de valor ou de período | recusada se alguma linha que está valendo mudaria de valor ou de mês |
| Deixar de declarar valor ou período | recusada: o alerta de mês fechado sumiria |
| Política de chave repetida | recusada se há chave gravada em mais de um mês |
| Título novo em `apelidos`, coluna nova, limites, ordem da chave | aceita |

A recusa sai com o código 3, antes de validar o arquivo, e nada é gravado.

**O que continua recusado de propósito.** Reenviar tudo com uma coluna `liquido` diferente e só então torná-la o valor. O
total dos meses antigos passaria do bruto para o líquido, e é isso que a regra impede.

Em contrato de parcelas, trocar a coluna de período também é recusado se uma linha já substituída voltaria ao total.

**Bancos antigos.** Sem `base_total`, a regra é deduzida dos números que cada lote registrou. A carga é recusada se todos
os lotes batem com outra coluna de valor ou de período. Se só parte deles não bate, porque a coluna já tinha mudado antes,
a Portaria aceita e diz quais lotes são. Se a chave foi trocada até a v1.6 e deixou linhas de fora, ela avisa e aceita a
volta à chave de antes, não a qualquer outra.

**Exceção: texto que virou data até a v1.7.** Esse contrato funcionava ontem e passa a ser recusado, porque a coluna tem
datas em dois formatos. Voltar a coluna para texto destrava a carga, mas os dois formatos continuam lá. O conserto de
verdade é outro nome de contrato, com os arquivos carregados de novo.

**Por que recusar, e não perguntar.** Aceitar exigiria reprocessar os arquivos antigos com a regra nova, e a Portaria não
guarda os arquivos. Outro nome de contrato deixa os dois totais inteiros, lado a lado. Quando só o título mudou no
arquivo, o nome da coluna fica e o título novo entra em `apelidos`. Coluna nova que não mexe nos três segue livre: ela
vai para o fim da visão, para o PostgreSQL trocá-la sem tirar permissões nem quebrar visões montadas em cima.

## D25 · Demonstração pública sem guardar nada — padrão
A demonstração (`demo/`) roda a mesma conferência da ferramenta em um banco temporário, criado e apagado a cada pedido. Por
isso não tem login nem banco na nuvem, e a resposta de um visitante não aparece para outro. O preço: não há histórico entre
uma visita e outra; o caso do mês fechado carrega a primeira versão do arquivo toda vez.

A página instalada no computador continua fechada para a rede. A demonstração é outro aplicativo, com 1 MB por arquivo, e a
hospedagem só publica as rotas dela. As letras vêm do Google Fonts, então o navegador do visitante faz esse pedido ao Google.

## D26 · Código aberto com a licença MIT — aceita (28/12/2026)
O dono do projeto decidiu abrir o código e deixou a escolha da licença para a construção. A MIT é curta, conhecida e permite uso no
trabalho sem consulta jurídica longa. As bibliotecas do projeto têm licenças compatíveis e são instaladas à parte, sem cópia
no repositório; a do PostgreSQL (`psycopg`, LGPL) é opcional.
