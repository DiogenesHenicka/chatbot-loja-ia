"""Bot "Bom de mercado": uma chamada à IA com o prompt completo; a resposta é a da IA."""
import json
from collections import OrderedDict
from dataclasses import dataclass, field

from app import protecoes
from app.ia import ProvedorIA
from app.v15.prompt import INTENCOES_V15, montar_prompt_v15

MAX_TURNOS = 6          # pares cliente/assistente mantidos no contexto (num_ctx de 4096)
MAX_CARACTERES_FALA = 400  # fala antiga cortada: o catálogo já ocupa boa parte da janela
MAX_SESSOES = 200


@dataclass
class RespostaV15:
    resposta: str
    intencao: str
    protecoes: list[str] = field(default_factory=list)
    fonte: str = "ia"


class Sessoes:
    """Memória do histórico por id de sessão (descarta a mais antiga ao passar de MAX_SESSOES)."""

    def __init__(self):
        self._dados: OrderedDict[str, list[tuple[str, str]]] = OrderedDict()

    def historico(self, sessao: str) -> list[tuple[str, str]]:
        return list(self._dados.get(sessao, []))

    def registrar(self, sessao: str, cliente: str, assistente: str) -> None:
        falas = self._dados.pop(sessao, [])
        falas += [("cliente", cliente), ("assistente", assistente)]
        self._dados[sessao] = falas[-2 * MAX_TURNOS:]
        while len(self._dados) > MAX_SESSOES:
            self._dados.popitem(last=False)


def _recortar(historico: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(p, t[:MAX_CARACTERES_FALA]) for p, t in historico[-2 * MAX_TURNOS:]]


def responder(mensagem: str, ia: ProvedorIA, historico: list[tuple[str, str]]) -> RespostaV15:
    # Entrada: tentativa óbvia de prompt injection nem chega à IA (mesma proteção da v1).
    if protecoes.detectar_injecao(mensagem):
        return RespostaV15(protecoes.MSG_INJECAO, "bloqueada", ["injecao_detectada"])

    bruto = ia.responder(montar_prompt_v15(_recortar(historico)), mensagem, intencoes=INTENCOES_V15)
    try:
        dados = json.loads(bruto)
        intencao, resposta = dados["intencao"], str(dados["resposta"]).strip()
        if intencao not in INTENCOES_V15 or not resposta:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return RespostaV15(protecoes.MSG_RESPOSTA_INVALIDA, "outro", ["resposta_invalida_ia"])

    # Saída: só as proteções básicas da v1 contra vazamento e dados pessoais. A checagem de
    # preço da v1 não entra: ela conhece só o catálogo antigo (data/loja.json) e barraria
    # preços corretos dos produtos novos.
    if protecoes.vazou_prompt(resposta):
        return RespostaV15(protecoes.MSG_VAZAMENTO, intencao, ["vazamento_prompt"])
    if protecoes.dados_pessoais(resposta):
        return RespostaV15(protecoes.MSG_DADOS_PESSOAIS, intencao, ["dados_pessoais"])
    return RespostaV15(resposta, intencao)
