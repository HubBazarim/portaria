# Manual de uso da Portaria

Para quem recebe planilhas de outras áreas e precisa confiar nos números. Não é preciso saber programar: os comandos
estão prontos para copiar, e quase tudo também funciona pela página.

Quer ver antes de instalar? A [demonstração](https://portaria-planilhas.vercel.app) roda a mesma conferência com planilhas inventadas.

- [1. Instalar](#1-instalar)
- [2. Primeiro uso, em cinco minutos](#2-primeiro-uso-em-cinco-minutos)
- [3. Usar com a sua planilha](#3-usar-com-a-sua-planilha)
- [4. A rotina do mês](#4-a-rotina-do-mês)
- [5. Linhas com erro](#5-linhas-com-erro)
- [6. Fechar o mês](#6-fechar-o-mês)
- [7. Linhas que vieram antes e agora não vieram](#7-linhas-que-vieram-antes-e-agora-não-vieram)
- [8. Dois totais que não batem](#8-dois-totais-que-não-batem)
- [9. O título de uma coluna mudou](#9-o-título-de-uma-coluna-mudou)
- [10. O mesmo cliente escrito de formas diferentes](#10-o-mesmo-cliente-escrito-de-formas-diferentes)
- [11. Levar os dados para o Power BI ou para SQL](#11-levar-os-dados-para-o-power-bi-ou-para-sql)
- [12. Usar com PostgreSQL e Docker](#12-usar-com-postgresql-e-docker)
- [13. Onde fica cada coisa e como fazer cópia](#13-onde-fica-cada-coisa-e-como-fazer-cópia)
- [14. Mensagens comuns e o que fazer](#14-mensagens-comuns-e-o-que-fazer)
- [15. Todos os comandos](#15-todos-os-comandos)

## 1. Instalar

Você precisa do Windows com Python 3.12 ou mais novo. Confira no PowerShell:

```powershell
python --version
```

Abra o PowerShell **dentro da pasta do projeto** e rode, uma vez só:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -c constraints.txt -e .
```

Toda vez que abrir um PowerShell novo, rode esta linha antes dos comandos deste manual:

```powershell
.venv\Scripts\activate
```

Se o Windows recusar a ativação, pule essa linha e escreva `.venv\Scripts\portaria` no lugar de `portaria`.

## 2. Primeiro uso, em cinco minutos

O projeto traz planilhas inventadas para treinar. Abra a página:

```powershell
portaria serve
```

O endereço aparece na tela, normalmente `http://127.0.0.1:8000`. Só o seu computador consegue abrir. Para fechar, volte ao
PowerShell e aperte Ctrl+C.

1. Em **Arquivo**, escolha `samples\erros_de_linha.csv`.
2. Em **Contrato**, escolha `vendas`.
3. Clique em **Conferir sem gravar**. Nada é salvo; é só para ver o resultado.

![Resultado de um arquivo aceito em parte, com a lista do que fazer](pagina.png)

A conta do topo sempre fecha: recebidas = aceitas + em quarentena. Logo abaixo, **O que fazer agora** diz os próximos
passos na ordem.

Gostou do resultado? **Conferir e gravar** faz a mesma conferência e guarda. Cada arquivo gravado vira um **lote**, com um
número.

Para treinar sem misturar com os seus dados, use outro banco antes de abrir a página. Vale só para aquela janela:

```powershell
$env:PORTARIA_DB = "data\treino.db"
```

## 3. Usar com a sua planilha

A Portaria confere o arquivo contra um **contrato**: o combinado com quem envia, escrito em um arquivo de texto na pasta
`contracts`. Você faz isso uma vez por tipo de planilha.

**Passo 1.** Peça um rascunho a partir de um arquivo que você já recebeu:

```powershell
portaria init "minha planilha.csv" --nome pedidos
```

**Passo 2.** Abra `contracts\pedidos.yaml` no Bloco de Notas e revise. Para uma planilha com pedido, item, data, total e
vendedor, o rascunho sai assim:

```yaml
contrato: pedidos
versao: 1
remetente: preencher                # quem envia; aparece na mensagem de resposta
arquivo: { formatos: [csv], max_mb: 20 }
chave: [no_do_pedido, item]         # o que identifica uma linha
periodo: { coluna: data }           # a data que diz de que mês a linha é
colunas:
  no_do_pedido: { tipo: texto, obrigatorio: true }
  item: { tipo: inteiro, obrigatorio: true }
  data: { tipo: data, formato: "DD/MM/AAAA", obrigatorio: true }
  total: { tipo: dinheiro_br, obrigatorio: true }
  vendedor: { tipo: texto, obrigatorio: true }
politica:
  max_quarentena_pct: 5             # acima disso, o arquivo inteiro é recusado
  coluna_extra: avisar
conciliacao: { valor: total, grupos: [] }   # o que somar, e por quais grupos
```

> **Confira com calma antes de gravar a primeira vez:** chave, período, coluna de valor e tipos. Depois que há dados
> gravados, mudar um deles mudaria os totais antigos, e a Portaria recusa.

**Passo 3.** Teste sem gravar e, se estiver bom, grave:

```powershell
portaria check "minha planilha.csv" -c pedidos
portaria load "minha planilha.csv" -c pedidos
```

Na página, o contrato novo já aparece na lista.

### Tipos de coluna

| Tipo | Aceita | Exemplo |
|---|---|---|
| `texto` | qualquer coisa | Ana |
| `inteiro` | número sem casas | 12 |
| `dinheiro_br` | vírgula nos centavos | 1.234,56 |
| `dinheiro_ponto` | ponto nos centavos | 1234.56 |
| `data` | data que existe no calendário, no `formato` declarado | 05/10/2026 |
| `cnpj` | 14 posições, com letras ou só números; confere os dígitos | 12.ABC.345/01DE-35 |
| `cpf` | 11 números; confere os dígitos e sai escondido nos relatórios | |

### O que mais dá para combinar

| Onde | Opção | Para que serve |
|---|---|---|
| coluna | `obrigatorio: true` | não aceita vazio |
| coluna | `min: 0`, `max: 50000` | limites para número e dinheiro |
| coluna | `valores: [paga, estornada]` | só aceita os textos da lista |
| coluna | `apelidos: ["representante"]` | outros títulos que valem para a mesma coluna |
| coluna | `sensivel: true` | esconde o valor nos relatórios e na mensagem |
| `politica` | `coluna_extra: rejeitar` | recusa o arquivo que traz coluna fora do combinado |
| `politica` | `chave_repetida: avisar` | a chave pode se repetir, como um recibo pago em parcelas |
| `politica` | `linha_ausente: ignorar` | cada arquivo traz só o que é novo, sem repetir o anterior |

## 4. A rotina do mês

1. **Chegou um arquivo.** Abra `portaria serve`, escolha o arquivo e o contrato e clique em **Conferir e gravar**.
2. **Leia "O que fazer agora"** e siga na ordem.
3. **Responda a quem enviou.** A mensagem já está escrita no fim da página: clique nela, copie com Ctrl+C e cole no
   e-mail. A Portaria não envia nada sozinha.
4. **Chegou a correção?** Grave o arquivo novo do mesmo jeito. O que veio nele substitui a versão anterior daquelas linhas.
   Não precisa apagar nada.
5. **Conferiu os números do mês?** Feche o mês (parte 6).

O mesmo arquivo enviado duas vezes entra uma só.

## 5. Linhas com erro

Linha com erro fica em **quarentena**: guardada com o motivo, fora do total. A Portaria não corrige por conta própria.

- A tabela **O que corrigir** mostra linha, coluna, valor recebido e o que fazer. O número da linha é o mesmo do Excel.
- **Baixar a lista em CSV** serve para mandar junto com a mensagem.
- Se passar do limite do contrato (`max_quarentena_pct`), o arquivo inteiro é recusado e nada entra.

**Avisos** são diferentes de erros: a linha entrou, mas vale conferir. Um exemplo é o CNPJ que perdeu zeros à esquerda no
Excel e foi completado.

Se a linha já tinha entrado certa antes e agora veio com erro, vale a versão anterior até a correção chegar.

## 6. Fechar o mês

Fechar é tirar uma fotografia dos números de um mês:

```powershell
portaria fechar pedidos 2026-10
```

Se um arquivo futuro mudar outubro, a Portaria mostra o valor de antes e o de depois e já põe a pergunta na mensagem para
quem enviou. **A mudança já está valendo**; o alerta existe para você saber dela.

Era esperada? Atualize a fotografia:

```powershell
portaria fechar pedidos 2026-10 --refazer
```

## 7. Linhas que vieram antes e agora não vieram

Um arquivo novo de outubro chegou sem três vendas que estavam no anterior. Foram canceladas ou alguém esqueceu? A
Portaria não adivinha: **as vendas continuam no total até alguém decidir**.

![Bloco da página com três linhas que faltaram, os botões para todas e a lista para marcar uma a uma](faltas.png)

- **Todas foram canceladas: tirar do total.** Elas saem da soma, mas nada é apagado.
- **Nenhuma foi cancelada: manter no total.** A pergunta não volta no próximo envio.
- **Umas sim, outras não?** Abra **Decidir linha por linha**, marque as canceladas e clique em **Tirar as marcadas do total**.
  Depois faça o mesmo com as que ficam.

Dá para mudar de ideia na mesma tela. Pelo PowerShell, para o lote 2:

```powershell
portaria ausentes 2
portaria ausentes 2 --retirar
portaria ausentes 2 --devolver
```

O primeiro comando mostra a lista numerada. Acrescente `--item 1` para decidir só sobre a linha 1 (pode repetir:
`--item 1 --item 3`) ou `--periodo 2026-10` para decidir só sobre um mês.

**Contratos com parcelas** (`chave_repetida: avisar`) funcionam um pouco diferente. O arquivo novo troca todas as linhas
daquele recibo no mês que veio, e a Portaria avisa se vieram menos. Se um recibo aparece em outro mês, ela pergunta se a
data foi corrigida ou se são duas parcelas. Quando chega só o mês seguinte, isso é normal, e ela apenas avisa.

Com `linha_ausente: ignorar`, a Portaria não faz nenhuma dessas perguntas. Uma parcela com a data corrigida para outro mês
conta nos dois: só use essa opção se cada arquivo traz apenas novidades.

## 8. Dois totais que não batem

Para saber por que o lote 1 e o lote 2 têm totais diferentes:

```powershell
portaria comparar 1 2
```

A resposta separa o que saiu, o que entrou, o que mudou de valor, o que está em quarentena e o que está repetido. O que
ninguém consegue explicar aparece como "não explicado". Na página do lote, o link **Comparar com o envio anterior** faz o
mesmo.

Quem enviou disse só o total? Compare com ele:

```powershell
portaria comparar 1 --total 3.600.000,00
```

Sem as linhas do outro lado, a Portaria mostra a diferença e algumas pistas, marcadas como hipóteses.

## 9. O título de uma coluna mudou

"Vendedor" virou "Representante da venda" e o arquivo foi recusado. Se é a mesma coluna, ensine o título novo:

```powershell
portaria mapear "arquivo.csv" -c pedidos
```

Ela pergunta uma coluna por vez; responda `s` ou `n`. Se não achar nenhum título parecido, ela mostra o comando para você
dizer direto qual é a coluna:

```powershell
portaria mapear "arquivo.csv" -c pedidos --aceitar "Representante da venda=vendedor"
```

O título fica guardado em `apelidos`, e o próximo arquivo passa sozinho. Depois, grave o arquivo de novo.

Quando a semelhança entre os nomes não basta, a Portaria pode pedir ajuda a um modelo de IA que roda no seu computador
(Ollama). Ele recebe só os títulos e os tipos das colunas, nunca os valores, e quem aprova é você. Para desligar, use
`LLM_MODE=off`.

## 10. O mesmo cliente escrito de formas diferentes

Funciona com um cadastro de clientes. Veja `contracts\clientes.yaml` como modelo.

```powershell
portaria load samples\clientes.csv -c clientes
portaria chaves sugerir clientes
portaria chaves revisar clientes
```

CNPJs idênticos são unidos sozinhos. Nomes parecidos vão para uma fila, e você responde um a um: **u** une, **n** separa,
**p** pula e **s** sai. Matriz e filial nunca são fundidas.

Errou? `portaria chaves decisoes clientes` mostra o número de cada decisão. Use `portaria chaves desfazer clientes 3` para
desligar a união 3, ou `portaria chaves reabrir clientes 3` para voltar atrás na separação 3.

## 11. Levar os dados para o Power BI ou para SQL

Use sempre as tabelas que começam com `atual_`, como `atual_pedidos`: uma linha por venda, na versão que vale. As que
começam com `dados_` guardam todas as versões e somariam em dobro. O nome depois de `atual_` é o que está em `contrato:`
dentro do arquivo YAML (para `contracts\vendas.yaml`, é `atual_vendas_mensais`).

Dinheiro aparece em duas colunas: `total`, em reais, e `total_centavos`, em centavos inteiros. Para somar com exatidão no
SQLite, some os centavos e divida por 100 no fim.

O Power BI lê o PostgreSQL direto. Para ler o SQLite, ele precisa de um driver ODBC instalado à parte.

## 12. Usar com PostgreSQL e Docker

Só vale a pena se mais gente vai consultar os dados. Com o Docker Desktop aberto:

1. Copie `.env.example` para `.env` e preencha `POSTGRES_PASSWORD`, só com letras e números.
2. Rode `docker compose up -d` e abra `http://127.0.0.1:8000`.
3. Para parar, `docker compose down`. Os dados ficam guardados.

> **Cuidado:** `docker compose down -v` apaga o banco e tudo o que foi gravado nele.

Porta ocupada? Defina `PORTARIA_PORTA` ou `PORTARIA_PORTA_BANCO` no `.env`. O Power BI se conecta em `127.0.0.1:5432`
(ou na porta que você escolheu), banco `portaria`, usuário `portaria`.

## 13. Onde fica cada coisa e como fazer cópia

| O que | Onde |
|---|---|
| Contratos | `contracts\` |
| Banco de dados | `data\portaria.db` |
| Mensagens, relatórios e listas de erro | `data\devolutivas\` |

**Cópia de segurança:** feche a página (Ctrl+C) e copie as pastas `data` e `contracts`. Elas contêm dados reais: guarde
em lugar protegido e não publique. A Portaria não guarda o arquivo original que você recebeu, então guarde você.

Para usar outro lugar, defina `PORTARIA_DB` (um arquivo) e `PORTARIA_DEVOLUTIVAS` (uma pasta).

## 14. Mensagens comuns e o que fazer

| Mensagem | O que quer dizer | O que fazer |
|---|---|---|
| Aceito em parte | algumas linhas têm erro; as certas entraram | mandar a mensagem pronta e esperar a correção |
| Arquivo recusado | falta coluna, ou há erro demais; nada entrou | ler o motivo; se for só o título, ver a parte 9 |
| Este arquivo já tinha entrado | é idêntico a um já gravado | nada; se a página oferecer "Fazer valer de novo", leia o motivo antes |
| Arquivo aceito, com ponto a confirmar | entrou, mas um mês fechado mudou ou faltaram linhas | perguntar a quem enviou |
| A chave do contrato mudou | alguém editou o contrato com dados já gravados | voltar o contrato como era, ou criar outro com outro nome |
| O Excel transformou o CNPJ em número | a coluna estava como número e perdeu dígitos | formatar a coluna como Texto e digitar de novo |
| Fórmula sem resultado | o arquivo foi salvo sem calcular | abrir no Excel, salvar e enviar de novo |
| O arquivo tem 2 abas com dados | não dá para saber qual vale | pôr o nome da aba em `arquivo: { aba: Vendas }` |
| Não consegui abrir o banco | o Windows protege a pasta Documentos | apontar `PORTARIA_DB` e `PORTARIA_DEVOLUTIVAS` para outra pasta |

Se aparecer "Erro inesperado", nada foi gravado. Para ver o detalhe, rode `$env:PORTARIA_DEPURAR = "1"` e repita.

## 15. Todos os comandos

`portaria COMANDO --help` mostra todas as opções de um comando. Para automatizar, olhe o código de saída: `0` tudo aceito, `1` há linhas em quarentena, `2` arquivo recusado, `3` erro de
uso, `4` falha inesperada.

| Comando | O que faz |
|---|---|
| `portaria serve` | abre a página |
| `portaria init arquivo.csv --nome pedidos` | cria o rascunho do contrato |
| `portaria check arquivo.csv -c pedidos` | confere sem gravar; `--mostrar 100` lista mais problemas |
| `portaria load arquivo.csv -c pedidos` | confere e grava; `--de-novo` faz valer um arquivo que já entrou |
| `portaria mapear arquivo.csv -c pedidos` | ensina um título novo |
| `portaria historico` | lista os lotes, do mais novo para o mais antigo |
| `portaria fechar pedidos 2026-10` | fotografa o mês; `--refazer` troca a fotografia |
| `portaria ausentes 2` | mostra o que faltou no lote 2; `--retirar` e `--devolver` decidem; ver a parte 7 |
| `portaria comparar 1 2` | explica a diferença entre dois lotes |
| `portaria chaves sugerir clientes` | procura clientes repetidos; ver a parte 10 |
| `portaria mcp` | deixa um agente de IA consultar somas; ver [cortina.md](cortina.md) |
