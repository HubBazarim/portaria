"""Precisão das uniões e sugestões no cadastro sintético rotulado: python scripts/medir_chaves.py"""

import json
import tempfile
from pathlib import Path

from portaria.chaves.unificacao import medir, sugerir
from portaria.core.banco import Banco
from portaria.core.contrato import carregar
from portaria.core.validacao import validar_arquivo
from portaria.servico import receber

RAIZ = Path(__file__).parents[1]
contrato = carregar(RAIZ / "contracts" / "clientes.yaml")
rotulos = json.loads((RAIZ / "samples" / "gabarito.json").read_text(encoding="utf-8"))["clientes.csv"]
with tempfile.TemporaryDirectory() as pasta, Banco(str(Path(pasta) / "m.db")) as banco:
    receber(banco, validar_arquivo(RAIZ / "samples" / "clientes.csv", contrato))
    rodada = sugerir(banco, contrato)
    print(f"{rodada.clientes} cadastros, {len(rodada.grupos)} grupos de matriz e filial (não fundidos)")
    for regra, m in medir(banco, contrato, rotulos["mesmo_cliente"]).items():
        print(f"{regra:26} {m.certas} certas de {m.total} ({m.precisao:.0%})")
