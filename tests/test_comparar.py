"""CMP-xx: comparação às cegas, log para a IA juíza e catálogo da vitrine (IA falsa)."""
import json

import pytest
from fastapi.testclient import TestClient

from app.comparar import CRITERIOS
from app.ia import IAFalsa
from app.main import app

NOTAS = {c: 2 for c in CRITERIOS}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("PASTA_COMPARACOES", str(tmp_path))
    with TestClient(app) as cliente:
        app.state.ia = IAFalsa()
        yield cliente


def _nova(api, pergunta="Oi"):
    return api.post("/api/comparacoes", json={"pergunta": pergunta}).json()


def _registro(tmp_path, id_comparacao):
    return json.loads((tmp_path / f"{id_comparacao}.json").read_text(encoding="utf-8"))


def test_cmp01_as_cegas_ate_avaliar(api, tmp_path):
    nova = _nova(api)
    assert nova["letras"] == ["A", "B", "C"] and "v1" not in json.dumps(nova)
    for letra in nova["letras"]:
        r = api.post(f"/api/comparacoes/{nova['id']}/respostas/{letra}")
        assert r.status_code == 200
        assert set(r.json()) == {"letra", "resposta", "segundos"}
    r = api.post(f"/api/comparacoes/{nova['id']}/avaliacao", json={
        "esperado": "cumprimentar",
        "respostas": {"A": {"notas": NOTAS, "bug": True, "comentario": "seco"}}})
    assert sorted(b["versao"] for b in r.json()["bots"].values()) == ["v1", "v15", "v2"]
    gravado = _registro(tmp_path, nova["id"])
    assert gravado["esperado"] == "cumprimentar" and gravado["avaliado"]
    assert gravado["respostas"]["A"]["notas"] == NOTAS and gravado["respostas"]["A"]["bug"]


def test_cmp02_nao_avalia_duas_vezes(api):
    nova = _nova(api)
    url = f"/api/comparacoes/{nova['id']}/avaliacao"
    assert api.post(url, json={"respostas": {}}).status_code == 200
    assert api.post(url, json={"respostas": {}}).status_code == 409


def test_cmp03_ia_fora_do_ar_nao_grava_resposta(api, tmp_path):
    nova = _nova(api)
    app.state.ia.falhar = True
    assert api.post(f"/api/comparacoes/{nova['id']}/respostas/A").status_code == 503
    assert "resposta" not in _registro(tmp_path, nova["id"])["respostas"]["A"]


@pytest.mark.parametrize("id_ruim", ["nao-existe", "20260101-000000-abcdef", "..%5C..%5Cdata%5Cloja"])
def test_cmp04_id_invalido(api, id_ruim):
    assert api.post(f"/api/comparacoes/{id_ruim}/respostas/A").status_code == 404


def test_cmp05_nota_fora_da_regua(api):
    nova = _nova(api)
    r = api.post(f"/api/comparacoes/{nova['id']}/avaliacao",
                 json={"respostas": {"A": {"notas": {**NOTAS, "tom": 3}}}})
    assert r.status_code == 422


def test_cmp06_paginas_e_catalogo(api):
    for rota in ("/loja", "/comparar"):
        r = api.get(rota)
        assert r.status_code == 200 and "script-src 'self'" in r.headers["content-security-policy"]
    assert len(api.get("/api/catalogo").json()["produtos"]) == 15


def test_cmp07_relatorio_da_juiza():
    from scripts.juiza_log import linha_do_relatorio
    item = {"versao": "v1", "resposta": "x", "notas": NOTAS, "segundos": 1.0,
            "juiza": {"total": 10, "justificativa": "ok",
                      "fatos_codigo": {"ok": False, "problemas": ["preço errado"]}}}
    linhas = linha_do_relatorio({"pergunta": "p", "data": "d", "respostas": {"A": item}})
    assert "| Bot básico | 12 | 10 |" in linhas[-2] and "preço errado" in linhas[-2]
