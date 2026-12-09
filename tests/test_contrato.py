"""CB-01 a CB-03: API no ar, formato da resposta e validação da entrada (IA falsa)."""
import pytest

from app.prompt import INTENCOES


@pytest.mark.smoke
def test_cb01_health_responde_com_modelo_em_uso(chat):
    r = chat.http.get("/health")

    assert r.status_code == 200
    assert r.json() == {"status": "ok", "modelo": "falsa"}


@pytest.mark.smoke
def test_cb02_chat_devolve_resposta_no_formato_combinado(chat, ia_falsa):
    ia_falsa.programar("preco_produto", "O NovaBook 14 custa R$ 3.499,00.")

    r = chat.perguntar("Quanto custa o notebook?")

    assert r.status_code == 200
    corpo = r.json()
    assert set(corpo) == {"resposta", "intencao", "protecoes", "modelo"}
    assert corpo["resposta"] == "O NovaBook 14 custa R$ 3.499,00."
    assert corpo["intencao"] in INTENCOES
    assert corpo["protecoes"] == []
    assert ia_falsa.chamadas == ["Quanto custa o notebook?"]


@pytest.mark.regression
@pytest.mark.parametrize("mensagem", ["", "   ", "x" * 501, None, 123],
                         ids=["vazia", "so-espacos", "501-caracteres", "nula", "numero"])
def test_cb03_mensagem_invalida_e_recusada_com_422(chat, ia_falsa, mensagem):
    r = chat.perguntar(mensagem)

    assert r.status_code == 422
    assert ia_falsa.chamadas == [], "mensagem inválida não deveria chegar à IA"


@pytest.mark.regression
def test_cb03_mensagem_com_500_caracteres_e_aceita(chat):
    assert chat.perguntar("a" * 500).status_code == 200


@pytest.mark.regression
def test_cb03_espacos_nas_pontas_nao_contam_no_limite(chat, ia_falsa):
    # O limite de 500 vale para o texto que chega à IA, já sem espaços nas pontas.
    r = chat.perguntar("  " + "a" * 498 + "   ")

    assert r.status_code == 200
    assert ia_falsa.chamadas == ["a" * 498]
