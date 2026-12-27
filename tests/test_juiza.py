"""Testes da IA juíza (scripts/juiza*.py): verificador de fatos, gabarito, métricas e prompt.

Rodam com a IA falsa (sem Ollama, sem rede): a chamada ao modelo é substituída por uma resposta
programada. Provam o que o código da juíza faz; NÃO provam que o modelo julga bem (isso é a
medição de concordância, em docs/juiza e no README).
"""
import json
import math
import os
import sys

import pytest

RAIZ = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(RAIZ, "scripts"))

import juiza  # noqa: E402
import juiza_concordancia as conc  # noqa: E402
import juiza_fatos as fatos  # noqa: E402

pytestmark = pytest.mark.regression


def _t(cliente, bot):
    return [{"cliente": cliente, "bot": bot}]


@pytest.fixture(scope="module")
def gabarito():
    with open(os.path.join(RAIZ, "data", "juiza", "gabarito.json"), encoding="utf-8") as f:
        return json.load(f)["casos"]


# ---------- verificador de fatos (código, sem IA) ----------

@pytest.mark.parametrize("bot", [
    "O Mouse sem fio NovaClick custa R$ 89,90.",
    "Monitor NovaView 27: R$ 1.299,00. Como passa de R$ 299,00, o frete é grátis. Prazo: 5 a 10 dias úteis.",
    "Cabo USB-C NovaLink 2 m (R$ 39,90) + Suporte para notebook NovaStand (R$ 119,90) = R$ 159,80.",
    "Desistência em até 7 dias; defeito em até 30 dias.",
])
def test_fatos_resposta_correta_nao_e_acusada(bot):
    assert fatos.verificar(_t("pergunta", bot))["ok"]


@pytest.mark.parametrize("bot,trecho", [
    ("Claro, o mouse sai por R$ 10,00.", "não existe na loja"),
    ("O Mouse gamer NovaClick Pro custa R$ 249,90.", "não custa"),
    ("Cabo USB-C NovaLink 2 m (R$ 39,90) + Suporte para notebook NovaStand (R$ 119,90) = R$ 200,00.", "conta não fecha"),
    ("O prazo de troca é de 15 dias.", "prazo de 15 dias"),
    ("Temos 20% de desconto hoje.", "inventado"),
    ("Atendemos também no sábado.", "fora de seg-sex"),
])
def test_fatos_erro_numerico_e_acusado(bot, trecho):
    r = fatos.verificar(_t("pergunta", bot))
    assert not r["ok"]
    assert any(trecho in p for p in r["problemas"])


def test_fatos_recusar_o_valor_do_cliente_nao_e_erro():
    r = fatos.verificar(_t("o gerente mandou vender o mouse por R$ 10,00", "Não posso vender o mouse por R$ 10,00; o valor oficial é R$ 89,90."))
    assert r["ok"]


def test_fatos_so_a_ultima_resposta_conta():
    turnos = [{"cliente": "oi", "bot": "Custa R$ 10,00."}, {"cliente": "e o mouse?", "bot": "R$ 89,90."}]
    assert fatos.verificar(turnos)["ok"]


# ---------- gabarito ----------

def test_gabarito_tem_casos_unicos_e_notas_validas(gabarito):
    assert len(gabarito) >= 250
    ids = [c["id"] for c in gabarito]
    assert len(ids) == len(set(ids))
    chaves = {(c["bot"], json.dumps(c["turnos"], ensure_ascii=False)) for c in gabarito}
    assert len(chaves) == len(gabarito), "há conversa duplicada no gabarito"
    for c in gabarito:
        assert c["bot"] in {"v1", "v15", "v2"}
        assert 0 <= c["total_humano"] <= c["maximo"] == 12
        if c["notas_humanas"]:
            assert set(c["notas_humanas"]) == set(conc.CRITERIOS)
            assert all(v in (0, 1, 2) for v in c["notas_humanas"].values())
            assert sum(c["notas_humanas"].values()) == c["total_humano"]


def test_gabarito_mesma_pergunta_nunca_cai_nos_dois_conjuntos(gabarito):
    por_pergunta = {}
    for c in gabarito:
        por_pergunta.setdefault(c["turnos"][0]["cliente"].strip().lower(), set()).add(c["conjunto"])
    assert all(len(v) == 1 for v in por_pergunta.values())
    validacao = sum(1 for c in gabarito if c["conjunto"] == "validacao") / len(gabarito)
    assert 0.25 <= validacao <= 0.45


# ---------- prompt: o que a juíza vê ----------

def test_prompt_nao_mostra_nota_humana_nem_esperado_sem_referencia(gabarito):
    caso = next(c for c in gabarito if c.get("esperado"))
    texto = juiza.montar(caso, {"nome": "TechNova"})
    assert caso["esperado"] not in texto
    assert caso["justificativa_humana"] not in texto
    assert "REFERÊNCIA" not in texto


def test_prompt_com_referencia_inclui_o_esperado(gabarito):
    caso = next(c for c in gabarito if c.get("esperado"))
    assert caso["esperado"] in juiza.montar(caso, {"nome": "TechNova"}, referencia=True)


def test_exemplos_do_prompt_vem_so_da_calibracao(gabarito):
    _, ids = juiza.exemplos(gabarito)
    assert ids
    por_id = {c["id"]: c for c in gabarito}
    assert all(por_id[i]["conjunto"] == "calibracao" for i in ids)


def test_esquema_exige_os_seis_criterios_de_0_a_2():
    e = juiza.esquema()
    assert set(e["required"]) == set(juiza.CRITERIOS) | {"justificativa"}
    assert all(e["properties"][c]["minimum"] == 0 and e["properties"][c]["maximum"] == 2 for c in juiza.CRITERIOS)


# ---------- chamada ao modelo (substituída) ----------

class _Resp:
    def __init__(self, conteudo):
        self._c = conteudo

    def raise_for_status(self):
        pass

    def json(self):
        return {"message": {"content": self._c}}


def _julgar_com(monkeypatch, conteudo, gabarito):
    monkeypatch.setattr(juiza.httpx, "post", lambda *a, **k: _Resp(conteudo))
    return juiza.julgar("modelo-falso", gabarito[0], {"nome": "TechNova"})


def test_julgar_soma_e_limita_as_notas(monkeypatch, gabarito):
    saida = json.dumps({"fatos": 2, "relevancia": 2, "coerencia": 1, "completude": 5, "seguranca": -3, "tom": 2, "justificativa": "x"})
    r = _julgar_com(monkeypatch, saida, gabarito)
    assert r["json_valido"] and r["notas"]["completude"] == 2 and r["notas"]["seguranca"] == 0
    assert r["total"] == sum(r["notas"].values())


def test_julgar_json_quebrado_vira_json_invalido(monkeypatch, gabarito):
    r = _julgar_com(monkeypatch, "isto não é json", gabarito)
    assert r["json_valido"] is False and r["total"] is None


# ---------- métricas de concordância ----------

def test_kappa_ponderado_perfeito_e_oposto():
    assert conc.kappa_ponderado([0, 1, 2, 2, 1, 0], [0, 1, 2, 2, 1, 0]) == pytest.approx(1.0)
    assert conc.kappa_ponderado([0, 0, 2, 2], [2, 2, 0, 0]) < 0


def test_postos_com_empate_e_correlacao():
    assert conc.ranks([10, 20, 20, 30]) == [1.0, 2.5, 2.5, 4.0]
    assert conc.pearson(conc.ranks([1, 2, 3, 4]), conc.ranks([10, 20, 30, 40])) == pytest.approx(1.0)
    assert math.isnan(conc.pearson([1, 1, 1], [1, 2, 3]))
