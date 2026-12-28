# Progresso

| Fase | Entrega | Situação |
|---|---|---|
| 0 | Fundação, amostras e gabarito | pronta |
| 1 | Leitura segura e regras BR | pronta |
| 2 | Contrato, validação e quarentena | pronta |
| 3 | Carga, devolutiva e web | pronta |
| 4 | De-para assistido, v1.0 | pronta |
| 5 | v1.1 Cartório | pronta |
| 6 | v1.2 Conciliação | pronta |
| 7 | v1.3 Chaves | pronta |
| 8 | v1.4 Cortina | pronta |

## O que ainda depende de uma pessoa
- [ ] Mostrar a Portaria a alguém que recebe planilhas de outras áreas e ouvir se o problema é esse mesmo.
- [ ] Decidir a fila de clientes parecidos com um cadastro real: até aqui, só cadastro inventado.
- [ ] Cronometrar a conferência de uma planilha sem e com a Portaria.
- [ ] Revisar o código. As revisões registradas abaixo foram feitas por IA, em sessões separadas da que escreveu.

## Registro
### Fase 0
`python -m pytest -q` → 7 passed. `python -m portaria.amostras samples` gera sempre os mesmos bytes.

### Fase 1
`python -m pytest -q -n auto` → 88 passed. Os três CNPJs da SPEC passam e trocar qualquer dígito verificador invalida.

### Fase 2
`python -m pytest -q -n auto` → 122 passed. Nos 4 arquivos de amostra, erros e avisos encontrados são exatamente
os do gabarito (nenhum a mais, nenhum a menos). `portaria check samples/erros_de_linha.csv -c vendas` →
802 recebidas = 774 aceitas + 28 em quarentena, saída 1.

### Fase 3
`python -m pytest -q -n auto` → 151 passed, 11 skipped (os 11 de PostgreSQL). Com
`PORTARIA_TEST_PG` apontando para o contêiner: 11 passed. `docker compose up` sobe página e banco, os dois
saudáveis; enviar o mesmo arquivo duas vezes pela página manteve um lote só.

`python scripts/medir_tempo.py` (i5-10400F, 16 GB, SQLite, 27/12/2026):

| Formato | Linhas | Validar | Gravar | Total |
|---|---|---|---|---|
| CSV | 100.000 | 3,4 s | 0,7 s | 4,1 s |
| XLSX | 100.000 | 16,4 s | 0,7 s | 17,1 s |

### Fase 4 (v1.0)
`python -m pytest -q -n auto` → 177 passed, 11 skipped. `python scripts/avaliar_depara.py` com qwen3 4B: 21 de 21
títulos certos, mas 6 de 8 armadilhas ligadas por engano; com llama3.1 8B: 20 de 21 e 8 de 8. Conclusão: o
modelo ajuda a achar, e não pode decidir. O modo `cloud` (Ollama Cloud) só foi testado com um dublê: exige conta e chave.

### Fase 5 (v1.1)
`python -m pytest -q -n auto` com `PORTARIA_TEST_PG` → 208 passed (SQLite e PostgreSQL). O reenvio de amostra altera uma
venda de outubro (fechado) e uma de dezembro (aberto): só outubro gera alerta, com período, grupo, antes e depois.

### Fase 6 (v1.2)
`python -m pytest -q -n auto` com `PORTARIA_TEST_PG` → 233 passed. O teste por propriedade (`hypothesis`) gera pares de
lotes com repetição, valor negativo e mês trocado: a soma das categorias é sempre igual à diferença, em centavos.

### Fase 7 (v1.3)
`python -m pytest -q -n auto` com `PORTARIA_TEST_PG` → 253 passed. `python scripts/medir_chaves.py`: CNPJ idêntico 14 de
14; nome e município 14 de 14; nome parecido 17 de 31; mesmo nome com CNPJs diferentes 0 de 14 (armadilha); 45 de 56
repetidos achados. Pelo terminal: uma união aprovada e desfeita voltou ao estado anterior.

### Fase 8 (v1.4)
`python -m pytest -q -n auto` com `PORTARIA_TEST_PG` → 283 passed. Um teste abre `python -m portaria mcp` em outro
processo e conversa pela entrada padrão. Com a proteção quebrada de propósito em três cópias, a bateria falhou nas três.
Usuário PostgreSQL só com `SELECT` na visão: o servidor funciona; `dados_*`, `quarentena` e `DELETE` são negados.

### Revisão final contra a SPEC
- Instalação do zero em pasta nova com Python 3.12: ruff limpo, testes verdes, amostras regeradas iguais byte a byte.
- Com o Python 3.11 a instalação para com aviso. O README agora manda conferir a versão.
- `docker compose up --build` com um banco criado na v1.0: subiu, ganhou a coluna nova e gravou um lote.
- Corrigido: número de lote gigante na URL derrubava a página com SQLite.
- Tempo medido de novo com o código final: CSV 4,1 s e XLSX 17,1 s para 100 mil linhas.
- Não testado: o CI no GitHub (nada foi publicado) e o modo `cloud` com chave real.

### Depois da v1.4: venda que some no reenvio (D10) e porta ocupada
- 319 testes passam em SQLite e PostgreSQL. Reenvio de 100 mil linhas com 500 a menos: 1,3 s para gravar.
- `portaria serve` usa a primeira porta livre a partir de 8000 e mostra o endereço.
- Corrigido: a página recusava os próprios formulários quando usada em um navegador de verdade (erro 403). O envio pela
  página estava quebrado desde a Fase 3; os testes não simulavam o cabeçalho que o navegador manda. Agora há teste, e
  o caminho enviar, gravar e retirar foi feito no navegador.

### v1.5: correções da revisão independente
Uma revisão contra a SPEC, feita em outra sessão, achou 3 problemas graves, 7 médios e 11 leves. Os graves e os
médios foram repetidos antes de corrigir. 34 testes falham no código anterior à v1.5 e passam agora (contagem da
segunda conferência, sem os arquivos de teste que nem importam nele).
- Graves: união de clientes desfeita fora de ordem, "não" ignorado por meio de terceiro, fórmula sem resultado em XLSX
  com prefixo.
- Médios: saída 1 em falha inesperada, recarregar com contrato novo, grupo novo com mês fechado, coluna sem dados na
  Cortina, quarentena na conciliação, contrato sem chave na Cortina, abas ignoradas.
- Leves: todos corrigidos, menos vendas que trocam de valor entre si em mês fechado, que virou limite no README.
- O gabarito passou de 18 para todas as regras do código, e um teste impede que uma regra nova fique de fora.
- Não testado: o trabalho novo do CI com PostgreSQL, porque nada foi publicado.

### v1.6: página redesenhada
- 401 testes passam em SQLite e PostgreSQL, seis deles novos, sobre as telas.
- Feito clicando no navegador, em computador e em 375 px de largura: conferir, gravar, retirar linhas, fazer valer de novo
  um arquivo antigo, comparar e copiar a mensagem. Nenhuma tela rola para o lado no celular.
- Contraste mínimo de texto: 5,5 no tema claro e 6,7 no escuro (o recomendado é 4,5).
- Não testado: Firefox e Safari.

### v1.7: correções da segunda conferência da revisão
A mesma revisão conferiu a v1.5 e achou 1 problema grave, 5 médios e 9 leves. Todos foram repetidos antes de corrigir.
- Grave: mudar a chave do contrato mudava o total com a mensagem "tudo certo". Agora a carga é recusada (D24). O mesmo
  valia para a coluna de valor e a de período.
- Médios: união automática que continuava depois de o CNPJ ser corrigido; parcela que sumia sem aviso em contrato com
  chave repetida; separação sem volta; fila de clientes lenta no SQLite (com 3.000 cadastros, gravar uma resposta caiu
  de 6,4 s para menos de 0,1 s); visão recriada no PostgreSQL, que tirava permissões.
- Leves: todos corrigidos. Achado durante a correção: retirar uma venda de um lote antigo punha no alerta dele o que um
  lote mais novo tinha mudado.
- 40 testes falham no código da v1.6 e passam agora (medido em SQLite, com os nomes novos declarados vazios lá).
- 25 sequências sorteadas de decisões entram nos testes; outras 590 rodaram à parte, sem falha.
- Passagem de um banco da v1.4 no PostgreSQL: o usuário só de leitura e uma visão montada em cima continuaram funcionando.
- Tempo medido de novo: CSV 4,9 s e XLSX 19,1 s para 100 mil linhas. Clientes: os números da tabela do README não mudaram.
- Não testado: CI no GitHub e `docker compose` com esta versão.

### v1.8: 10 linhas conferidas, textos testados e terceira conferência da revisão
- **Do arquivo ao banco.** 10 linhas (5 sorteadas, 5 escolhidas por serem difíceis) foram seguidas do arquivo original até o
  banco, e depois todas as 1.942 linhas aceitas de cinco amostras. Leitura e conversão refeitas sem usar o código da Portaria.
  Nenhuma diferença, em SQLite e PostgreSQL. Virou teste (`tests/test_do_arquivo_ao_banco.py`), que pega 1 centavo a mais.
- **Textos.** Três agentes de IA, cada um com um papel (quem envia, quem opera, quem é técnico), leram só o que essa pessoa
  veria. É uma simulação: não substitui pessoas. Mudou: a mensagem para quem enviou, os botões das linhas que faltaram, o
  aviso de coluna com outro título e o README.
- **Revisão da v1.7:** 2 graves, 3 médios e 9 leves, repetidos antes de corrigir.
  - Graves: a parcela de um mês apagava a do mês anterior; coluna que passava de texto para data invertia dia e mês.
  - Médios: valor e período ainda mudavam em silêncio se a coluna nova tinha dados; fechamento refeito escondia uma mudança;
    a recusa barrava contratos legítimos (um dos três casos continua recusado de propósito, ver D24).
- Achado durante a correção, antes de entregar: contrato com chave repetida e sem coluna de período quebrava a carga, só no
  PostgreSQL. Tem teste nos dois bancos.
- Os roteiros da revisão rodaram de novo nos dois bancos, com o mesmo resultado, e bancos criados pela v1.5 seguem abrindo.
- 561 testes passam em SQLite e PostgreSQL. Tempo: CSV 4,7 s e XLSX 18,5 s para 100 mil linhas.
- 33 testes falham no código da v1.7 (medido em SQLite). Parte deles por frase que mudou ou por tabela que não existia lá.
- Não testado: CI no GitHub e `docker compose` com esta versão, Firefox e Safari.

### v1.9: correções da conferência da v1.8
- **Revisão da v1.8:** 2 graves, 3 médios e 8 leves, repetidos antes de corrigir.
  - Graves: "tirar do total" levava junto a linha que alguém tinha mandado manter; parcela com o mês corrigido contava nos
    dois meses com "tudo certo".
  - Médios: trocar a coluna de período nas parcelas trazia de volta linha já substituída; parcela com erro em um mês escondia
    a falta em outro; em banco da v1.7, trocar a coluna de valor logo após atualizar mudava mês fechado em silêncio.
- Achado durante a correção, antes de entregar: a primeira carga em um banco criado até a v1.6 falharia, porque a visão
  daquela época não tinha o número da linha. Bancos criados pela v1.5, v1.6 e v1.7 foram abertos nos dois bancos.
- 585 testes passam em SQLite e PostgreSQL. 13 testes, medidos em SQLite, falham no código da v1.8
  (14 com o do `mapear`, que entrou depois).
- Os roteiros da revisão rodaram de novo nos dois bancos. O sorteio de cargas e decisões passou em 378 sequências (321 em
  SQLite, 57 em PostgreSQL). O modelo que confere o sorteio foi reescrito para as regras novas; com ele, 13 de 60 sequências
  falham no código da v1.8.

### Preparação para publicar
- `docker compose` a partir de um clone novo: página e banco saudáveis, cinco arquivos enviados pela página, uma decisão, e os
  dados continuaram depois de derrubar e subir. Pedido vindo de outro site: recusado (403).
- Os passos do CI rodados à mão em um contêiner Linux, com PostgreSQL: Ruff limpo e 585 testes passam.
- Novos: [manual de uso](MANUAL.md), com os comandos executados em uma pasta limpa, e [PDF que explica a ferramenta](portaria-explicada.pdf).
- Corrigido ao escrever o manual: `portaria mapear` perguntava `[y/N]` e recusava "s" como resposta.
- Enviado a um repositório privado no GitHub em 28/12/2026. O CI passou lá: Windows, Linux e PostgreSQL.
- Não testado: Firefox e Safari.

### v1.9.1: carga lenta no PostgreSQL
- **Conferência da v1.9:** 1 grave, 1 médio e 5 leves. Esta versão corrige o grave; os outros foram para a v1.10.
- Grave: em contrato de parcelas, no PostgreSQL, a carga comum de um mês levava minutos. O lote recém-gravado não estava nas
  estatísticas do banco, que escolhia o caminho mais lento para procurar parcelas que mudaram de mês. Nenhum dado ficava errado.
- Agora a Portaria roda `ANALYZE` na tabela logo depois de gravar as linhas. Tempo do quarto mês, com as estatísticas em dia:

| Recibos por mês | v1.9 | v1.9.1 |
|---|---|---|
| 2.000 | 12,8 s | menos de 1 s |
| 4.000 | 90 s (medido na conferência) | 0,7 s |
| 10.000 | mais de 40 s (interrompido na conferência) | 1,6 s |

- Reenvio, 5.000 parcelas trocando de mês, fechamento e decisões: até 1,3 s cada.
- 587 testes passam em SQLite e PostgreSQL. O teste novo falha no PostgreSQL sem o conserto.

### v1.10: uma resposta por linha
- Médio da conferência da v1.9: duas linhas que faltaram no mesmo mês só aceitavam uma resposta para as duas. Agora a página
  deixa marcar linha por linha, e o comando aceita `--item`.
- Leves: parcela que veio em outro mês, certa ou com erro, não é mais descrita como fora do arquivo; a segunda parcela de todos
  vira um aviso, e não uma pergunta por linha; o limite de `linha_ausente: ignorar` está escrito na D10 e no manual;
  `portaria mapear` sem sugestão mostra o próximo comando; a conta de testes da v1.9 foi explicada.
- Achado durante a correção: a primeira versão do aviso também calava uma data corrigida em arquivo com vários meses. O roteiro
  da conferência pegou, e virou teste.
- 606 testes passam em SQLite e PostgreSQL. O sorteio de cargas e decisões passou em 269 sequências (242 em SQLite, 27 em
  PostgreSQL), com 223 decisões linha por linha. O modelo foi adaptado às regras novas.
- Um banco da v1.9.1 abre nos dois bancos e aceita a escolha por linha. Quarto mês com 10.000 recibos no PostgreSQL: 2,2 s.
- Clique conferido em um navegador baseado no Chromium, com tema claro, escuro e largura de celular. Não testado: Firefox e Safari.

### v1.11: cinco planilhas fictícias e a demonstração pública
- Cinco planilhas novas, de quatro empresas inventadas, com gabarito: `python -m demo.planilhas`. Vendas de café com 8 linhas
  erradas, fretes sem erro, um reenvio que muda um valor e esquece três entregas, reembolsos com CPF e um arquivo recusado
  porque os títulos mudaram. A Portaria achou todos os erros plantados, nas linhas certas, sem alarme falso.
- Demonstração em `demo/`: escolher uma planilha, ver o que parou e por quê, decidir sobre as entregas que sumiram, aceitar os
  títulos novos e enviar a própria versão. Nada fica guardado. O motivo do desenho está na D25.
- No ar em https://portaria-planilhas.vercel.app. Os arquivos do repositório não ficam expostos: as rotas fora da demonstração dão 404.
- Código aberto em 28/12/2026, com a licença MIT (D26). O site avisa que é só uma demonstração de um projeto acadêmico e
  leva a quem quer instalar o programa completo.
- 44 testes novos, entre eles arquivo quebrado, arquivo grande, envio de outro site e CPF escondido.
