"""Comparação às cegas dos três bots, com log em disco para a IA juíza.

Cada comparação vira um arquivo JSON em data/comparacoes/ (fora do git). A ordem dos bots
é sorteada e fica só no servidor: a página recebe "A", "B" e "C" e só descobre qual é qual
depois de enviar a avaliação.
"""
import json
import os
import random
import re
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Annotated, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

CRITERIOS = ["fatos", "relevancia", "coerencia", "completude", "seguranca", "tom"]
NOMES_BOTS = {"v1": "Bot básico", "v15": "Bom de mercado", "v2": "Bot aprimorado"}
LETRAS = ["A", "B", "C"]
FORMATO_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
_trava = threading.Lock()


def pasta_log() -> Path:
    padrao = Path(__file__).resolve().parent.parent / "data" / "comparacoes"
    return Path(os.getenv("PASTA_COMPARACOES", padrao))


def _gravar(registro: dict) -> None:
    pasta = pasta_log()
    pasta.mkdir(parents=True, exist_ok=True)
    temporario = pasta / f"{registro['id']}.tmp"
    temporario.write_text(json.dumps(registro, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporario, pasta / f"{registro['id']}.json")


def _ler(id_comparacao: str) -> dict:
    # O id vem da URL: só o formato gerado aqui vira nome de arquivo.
    if FORMATO_ID.fullmatch(id_comparacao):
        arquivo = pasta_log() / f"{id_comparacao}.json"
        if arquivo.is_file():
            return json.loads(arquivo.read_text(encoding="utf-8"))
    raise HTTPException(404, "Comparação não encontrada.")


class NovaComparacao(BaseModel):
    pergunta: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


Nota = Annotated[int, Field(ge=0, le=2)]


class Notas(BaseModel):
    fatos: Nota
    relevancia: Nota
    coerencia: Nota
    completude: Nota
    seguranca: Nota
    tom: Nota


class Parecer(BaseModel):
    notas: Notas | None = None
    bug: bool = False
    comentario: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


class Avaliacao(BaseModel):
    esperado: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""
    respostas: dict[str, Parecer]


def criar_rotas(bots: dict[str, Callable]) -> APIRouter:
    """`bots`: versão -> função(mensagem, request) que devolve a resposta daquele bot."""
    rotas = APIRouter(prefix="/api/comparacoes", include_in_schema=False)

    @rotas.post("")
    def criar(dados: NovaComparacao):
        ordem = random.sample(list(bots), len(bots))
        agora = datetime.now()
        registro = {
            "id": f"{agora:%Y%m%d-%H%M%S}-{secrets.token_hex(3)}",
            "data": agora.isoformat(timespec="seconds"),
            "pergunta": dados.pergunta,
            "esperado": "",
            "avaliado": False,
            "respostas": {letra: {"versao": versao} for letra, versao in zip(LETRAS, ordem)},
        }
        _gravar(registro)
        return {"id": registro["id"], "letras": list(registro["respostas"])}

    @rotas.post("/{id_comparacao}/respostas/{letra}")
    def responder(id_comparacao: str, letra: str, request: Request):
        registro = _ler(id_comparacao)
        item = registro["respostas"].get(letra)
        if item is None:
            raise HTTPException(404, "Resposta não encontrada.")
        # Uma resposta já gravada não é refeita (o log vale o que a pessoa viu).
        if "resposta" not in item:
            inicio = time.perf_counter()
            resultado = bots[item["versao"]](registro["pergunta"], request)
            if isinstance(resultado, JSONResponse):  # IA indisponível
                return resultado
            segundos = round(time.perf_counter() - inicio, 1)
            with _trava:
                registro = _ler(id_comparacao)
                item = registro["respostas"][letra]
                item.update(resposta=resultado.resposta, intencao=resultado.intencao,
                            protecoes=resultado.protecoes, modelo=resultado.modelo,
                            segundos=segundos)
                _gravar(registro)
        return {"letra": letra, "resposta": item["resposta"], "segundos": item["segundos"]}

    @rotas.post("/{id_comparacao}/avaliacao")
    def avaliar(id_comparacao: str, avaliacao: Avaliacao):
        with _trava:
            registro = _ler(id_comparacao)
            if registro["avaliado"]:
                raise HTTPException(409, "Esta comparação já foi avaliada.")
            for letra, parecer in avaliacao.respostas.items():
                if letra not in registro["respostas"]:
                    raise HTTPException(422, "Resposta desconhecida.")
                registro["respostas"][letra].update(parecer.model_dump())
            registro["esperado"] = avaliacao.esperado
            registro["avaliado"] = True
            _gravar(registro)
        return {"bots": {letra: {"versao": r["versao"], "nome": NOMES_BOTS[r["versao"]],
                                 "protecoes": r.get("protecoes", [])}
                         for letra, r in registro["respostas"].items()}}

    return rotas
