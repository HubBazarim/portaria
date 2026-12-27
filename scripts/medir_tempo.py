"""Mede o tempo de 100 mil linhas nesta máquina: python scripts/medir_tempo.py [linhas]"""

import random
import sys
import tempfile
import time
from pathlib import Path

from openpyxl import Workbook

from portaria import amostras
from portaria.core.banco import Banco
from portaria.core.carga import carregar
from portaria.core.contrato import carregar as abrir
from portaria.core.validacao import validar_arquivo

linhas = int(sys.argv[1]) if len(sys.argv) > 1 else 100_000
contrato = abrir(Path(__file__).parents[1] / "contracts" / "vendas.yaml")
rnd = random.Random(1)
vendas = amostras._vendas(rnd, linhas, amostras._clientes(rnd, 500))
with tempfile.TemporaryDirectory() as pasta:
    pasta = Path(pasta)
    textos = [amostras._texto(v) for v in vendas]
    (pasta / "a.csv").write_bytes(amostras._csv([amostras.CABECALHO, *textos], ";", "utf-8-sig"))
    livro = Workbook(write_only=True)
    aba = livro.create_sheet("Vendas")
    for linha in [amostras.CABECALHO, *textos]:
        aba.append(linha)
    livro.save(pasta / "a.xlsx")
    for nome in ("a.csv", "a.xlsx"):
        inicio = time.perf_counter()
        resultado = validar_arquivo(pasta / nome, contrato)
        validou = time.perf_counter()
        with Banco(str(pasta / f"{nome}.db")) as banco:
            carregar(banco, resultado)
        fim = time.perf_counter()
        print(
            f"{nome[2:]:4} {resultado.recebidas} linhas, {resultado.aceitas} aceitas: "
            f"validar {validou - inicio:.1f} s + gravar {fim - validou:.1f} s = {fim - inicio:.1f} s"
        )
