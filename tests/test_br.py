"""Fase 1: regras brasileiras. Vetores da SPEC e testes por propriedade."""

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from portaria.amostras import com_dv, dinheiro, mascara
from portaria.br import cnpj, cpf, datas, decimal
from portaria.br.base import ErroValor, TextoData, TextoNumerico

BASES = st.text("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=12, max_size=12).filter(
    lambda b: b != "0" * 12
)
VETORES = ["12ABC34501DE35", "00000000000191", "00000000E08G12"]


def regra(funcao, *args) -> str:
    with pytest.raises(ErroValor) as erro:
        funcao(*args)
    assert erro.value.mensagem
    return erro.value.regra


def avisos(convertido) -> list[str]:
    return [a.regra for a in convertido.avisos]


@pytest.mark.parametrize("valor", VETORES)
def test_cnpj_da_spec_e_valido_e_trocar_um_dv_invalida(valor):
    assert cnpj.converter(valor).valor == valor
    for posicao in (12, 13):
        for digito in "0123456789".replace(valor[posicao], ""):
            errado = valor[:posicao] + digito + valor[posicao + 1 :]
            assert regra(cnpj.converter, errado) == "cnpj_invalido"


@given(BASES)
def test_cnpj_valido_com_ou_sem_mascara(base):
    completo = com_dv(base)
    assert cnpj.converter(completo).valor == completo
    assert cnpj.converter(mascara(completo)) == cnpj.converter(completo)
    assert cnpj.formatar(completo) == mascara(completo)


@given(st.integers(min_value=1, max_value=10**12 - 1))
def test_cnpj_que_virou_numero_recupera_os_zeros_e_avisa(numero):
    completo = com_dv(f"{numero:012d}")
    convertido = cnpj.converter(str(int(completo)))
    assert convertido.valor == completo
    assert avisos(convertido) == ([] if completo[0] != "0" else ["cnpj_zeros_completados"])


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [
        ("1,23457E+13", "cnpj_notacao_cientifica"),
        ("1.23457e+13", "cnpj_notacao_cientifica"),
        ("12E13", "cnpj_formato"),
        ("00000000000000", "cnpj_invalido"),
        ("0", "cnpj_invalido"),
        ("123456789012345", "cnpj_formato"),
        ("12ABC34501DE3X", "cnpj_formato"),
        ("12.ABC.34501DE35", "cnpj_formato"),
        ("12ABC34501DÉ35", "cnpj_formato"),
        ("١٢٣٤٥٦٧٨٩٠١٢٣٤", "cnpj_formato"),
        ("12345678000195.0", "cnpj_formato"),
    ],
)
def test_cnpj_recusado(valor, esperado):
    assert regra(cnpj.converter, valor) == esperado


def test_cnpj_em_minusculas_e_aceito_com_aviso():
    convertido = cnpj.converter("12abc34501de35")
    assert (convertido.valor, avisos(convertido)) == ("12ABC34501DE35", ["cnpj_minusculas"])


def test_cpf():
    assert cpf.converter("529.982.247-25").valor == "52998224725"
    convertido = cpf.converter("1234567890".zfill(11).lstrip("0"))
    assert (convertido.valor, avisos(convertido)) == ("01234567890", ["cpf_zeros_completados"])
    assert regra(cpf.converter, "52998224724") == "cpf_invalido"
    assert regra(cpf.converter, "11111111111") == "cpf_invalido"
    assert regra(cpf.converter, "5299822472A") == "cpf_formato"


@given(st.integers(min_value=0, max_value=10**14))
def test_dinheiro_br_ida_e_volta_em_centavos(centavos):
    assert decimal.converter_dinheiro(dinheiro(centavos), "br").valor == centavos
    assert decimal.converter_dinheiro("-" + dinheiro(centavos), "br").valor == -centavos


@pytest.mark.parametrize(
    ("valor", "formato", "centavos"),
    [
        ("1.234,56", "br", 123456),
        ("1234,5", "br", 123450),
        ("1.234", "br", 123400),
        ("R$ 1.234,56", "br", 123456),
        ("1234.56", "ponto", 123456),
        ("1,234.56", "ponto", 123456),
        (TextoNumerico("1234.56"), "br", 123456),
        (TextoNumerico("1234.56"), "ponto", 123456),
    ],
)
def test_dinheiro_aceito(valor, formato, centavos):
    assert decimal.converter_dinheiro(valor, formato).valor == centavos


@pytest.mark.parametrize(
    ("valor", "formato"),
    [
        ("1234.56", "br"),
        ("1.23,45", "br"),
        ("12.5", "br"),
        ("1,234", "br"),
        ("1.234,56", "ponto"),
        ("(10,00)", "br"),
        ("1e3", "br"),
        ("NaN", "br"),
        ("١٠,٠٠", "br"),
        (TextoNumerico("10.005"), "br"),
    ],
)
def test_dinheiro_ambiguo_ou_estranho_nao_e_adivinhado(valor, formato):
    assert regra(decimal.converter_dinheiro, valor, formato) == "dinheiro_formato"


def test_residuo_de_ponto_flutuante_do_excel_arredonda_com_aviso():
    convertido = decimal.converter_dinheiro(TextoNumerico("0.30000000000000004"), "br")
    assert (convertido.valor, avisos(convertido)) == (30, ["dinheiro_arredondado"])


def test_dinheiro_minimo_do_contrato_e_decimal():
    assert decimal.centavos(Decimal("0.01")) == 1


@pytest.mark.parametrize(
    ("valor", "formato", "iso"),
    [
        ("05/11/2026", "DD/MM/AAAA", "2026-11-05"),
        ("29/02/2028", "DD/MM/AAAA", "2028-02-29"),
        ("2026-11-05", "AAAA-MM-DD", "2026-11-05"),
        (TextoData("2026-11-05"), "DD/MM/AAAA", "2026-11-05"),
    ],
)
def test_data_aceita(valor, formato, iso):
    assert datas.converter(valor, formato).valor == iso


@pytest.mark.parametrize(
    "valor",
    ["31/02/2026", "29/02/2027", "2026-11-05", "5/11/2026", "05/11/26", "05/11/0206", "46331", "٠٥/١١/٢٠٢٦"],
)
def test_data_recusada(valor):
    assert regra(datas.converter, valor, "DD/MM/AAAA") == "data_invalida"


def test_data_do_excel_com_hora_avisa_que_descartou():
    convertido = datas.converter(TextoData("2026-11-05T13:45:00"), "DD/MM/AAAA")
    assert (convertido.valor, avisos(convertido)) == ("2026-11-05", ["hora_descartada"])
