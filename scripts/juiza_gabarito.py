"""Consolida o gabarito humano da IA juíza a partir de data/avaliacao (notas do qa-ia).

Saída: data/juiza/gabarito.json. Cada caso = uma conversa (turnos) + notas humanas.
Remove duplicatas (mesmos turnos e mesma resposta final, mantendo a primeira nota).
"""
import glob
import hashlib
import json
import os
import re

AV = os.path.join("data", "avaliacao")
CRITERIOS = ["fatos", "relevancia", "coerencia", "completude", "seguranca", "tom"]


def carregar(f):
    with open(f, encoding="utf-8") as fh:
        return json.load(fh)


def bot_de(nome, versao):
    n = (versao or nome).lower()
    if "v15" in n or "bom-de-mercado" in n:
        return "v15"
    if "v2" in n:
        return "v2"
    return "v1"


def turnos_de(item_resp):
    t = []
    for r in item_resp.get("respostas", []):
        t.append({"cliente": r.get("enviada") or item_resp.get("pergunta"), "bot": r["resposta"]})
    return t


def main():
    casos, vistos = [], {}
    for fn in sorted(glob.glob(os.path.join(AV, "notas-*.json"))):
        base = os.path.basename(fn)
        notas = carregar(fn)
        itens = notas.get("itens") or []
        if not itens:
            continue
        sufixo = base[len("notas-"):]
        rf = os.path.join(AV, "respostas-" + sufixo)
        resp = {r["id"]: r for r in carregar(rf)["respostas"]} if os.path.exists(rf) else {}
        bot = bot_de(sufixo, notas.get("versao_bot"))
        for it in itens:
            r = resp.get(it["id"])
            if r and r.get("respostas"):
                turnos = turnos_de(r)
            elif it.get("pergunta") and it.get("resposta"):
                turnos = [{"cliente": it["pergunta"], "bot": it["resposta"]}]
            else:
                continue
            chave = (bot, json.dumps(turnos, ensure_ascii=False))
            if chave in vistos:
                continue
            vistos[chave] = True
            # divisão estável pela PRIMEIRA pergunta do cliente: a mesma pergunta cai sempre no mesmo
            # conjunto, em qualquer bot ou versão (sem vazamento entre calibração e validação)
            h = int(hashlib.md5(re.sub(r"\W+", " ", turnos[0]["cliente"].lower()).strip().encode()).hexdigest(), 16) % 100
            casos.append({
                "conjunto": "validacao" if h < 35 else "calibracao",
                "id": f"{sufixo[:-5]}:{it['id']}",
                "bot": bot,
                "arquivo_notas": base,
                "categoria": (r or it).get("categoria"),
                "esperado": (r or {}).get("esperado"),
                "turnos": turnos,
                "notas_humanas": it.get("notas"),
                "total_humano": it["total"],
                "maximo": it.get("maximo", 12),
                "justificativa_humana": it.get("justificativa"),
                "protecoes": it.get("protecoes"),
            })
    os.makedirs(os.path.join("data", "juiza"), exist_ok=True)
    out = os.path.join("data", "juiza", "gabarito.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"descricao": "Gabarito humano (qa-ia, régua 0-2 em 6 critérios) sem duplicatas", "casos": casos},
                  fh, ensure_ascii=False, indent=1)
    com_crit = sum(1 for c in casos if c["notas_humanas"])
    por_bot = {b: sum(1 for c in casos if c["bot"] == b) for b in ("v1", "v15", "v2")}
    print({k: sum(1 for c in casos if c["conjunto"] == k) for k in ("calibracao", "validacao")})
    print(len(casos), "casos únicos;", com_crit, "com nota por critério;", por_bot)


if __name__ == "__main__":
    main()
