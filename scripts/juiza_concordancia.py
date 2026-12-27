"""Mede a concordância entre a IA juíza e o gabarito humano (qa-ia).

Uso: python scripts/juiza_concordancia.py data/juiza/notas-juiza-<modelo>.json
Sem dependências extras (Spearman e kappa calculados aqui).
"""
import json
import math
import sys
from collections import defaultdict

CRITERIOS = ["fatos", "relevancia", "coerencia", "completude", "seguranca", "tom"]


def ranks(v):
    ordem = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and v[ordem[j + 1]] == v[ordem[i]]:
            j += 1
        for k in range(i, j + 1):
            r[ordem[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def pearson(x, y):
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sx = math.sqrt(sum((a - mx) ** 2 for a in x))
    sy = math.sqrt(sum((b - my) ** 2 for b in y))
    return float("nan") if sx == 0 or sy == 0 else sum((a - mx) * (b - my) for a, b in zip(x, y)) / (sx * sy)


def kappa_ponderado(a, b, k=3):
    n = len(a)
    obs = [[0] * k for _ in range(k)]
    for x, y in zip(a, b):
        obs[x][y] += 1
    ma = [sum(obs[i]) for i in range(k)]
    mb = [sum(obs[i][j] for i in range(k)) for j in range(k)]
    num = den = 0.0
    for i in range(k):
        for j in range(k):
            w = (i - j) ** 2 / (k - 1) ** 2
            num += w * obs[i][j] / n
            den += w * ma[i] * mb[j] / n ** 2
    return float("nan") if den == 0 else 1 - num / den


def main(arq, conjunto=None, hibrido=False, so_ids_de=None):
    gab = {c["id"]: c for c in json.load(open("data/juiza/gabarito.json", encoding="utf-8"))["casos"]}
    nj = json.load(open(arq, encoding="utf-8"))
    ids_ok = {n["id"] for n in json.load(open(so_ids_de, encoding="utf-8"))["notas"]} if so_ids_de else None
    pares = [(gab[n["id"]], n) for n in nj["notas"] if n["id"] in gab
             and (conjunto is None or gab[n["id"]]["conjunto"] == conjunto) and not n.get("exemplo_do_prompt") and (ids_ok is None or n["id"] in ids_ok)]
    if hibrido:  # a parte "fatos" recebe 0 quando o verificador em código acha valor/conta/prazo errado
        for g, n in pares:
            if n["json_valido"] and not n["fatos_codigo"]["ok"] and n["notas"]["fatos"] > 0:
                n["notas"]["fatos"] = 0
                n["total"] = sum(n["notas"].values())
    validos = [(g, n) for g, n in pares if n["json_valido"]]
    print(f"Conjunto: {conjunto or 'todos'} | híbrido: {hibrido}")
    print(f"Modelo: {nj['modelo']} | casos: {len(pares)} | JSON válido: {len(validos)}")
    H = [g["total_humano"] for g, n in validos]
    J = [n["total"] for g, n in validos]
    d = [j - h for h, j in zip(H, J)]
    print(f"Total 0-12: exata {sum(x == 0 for x in d) / len(d):.1%} | ±1 {sum(abs(x) <= 1 for x in d) / len(d):.1%} "
          f"| ±2 {sum(abs(x) <= 2 for x in d) / len(d):.1%} | Spearman {pearson(ranks(H), ranks(J)):.2f} "
          f"| viés médio juíza−humano {sum(d) / len(d):+.2f}")
    print(f"Média humana {sum(H) / len(H):.2f} | média juíza {sum(J) / len(J):.2f}")
    print("\nPor critério (casos com nota humana por critério):")
    com = [(g, n) for g, n in validos if g["notas_humanas"]]
    for c in CRITERIOS:
        a = [g["notas_humanas"][c] for g, n in com]
        b = [n["notas"][c] for g, n in com]
        ex = sum(x == y for x, y in zip(a, b)) / len(a)
        print(f"  {c:<11} exata {ex:.1%} | kappa pond. {kappa_ponderado(a, b):.2f} | média hum {sum(a)/len(a):.2f} jui {sum(b)/len(b):.2f}")
    print("\nPor bot (total, exata / ±1 / viés):")
    por = defaultdict(list)
    for g, n in validos:
        por[g["bot"]].append(n["total"] - g["total_humano"])
    for b, v in sorted(por.items()):
        print(f"  {b:<4} n={len(v)} exata {sum(x == 0 for x in v) / len(v):.0%} ±1 {sum(abs(x) <= 1 for x in v) / len(v):.0%} viés {sum(v) / len(v):+.2f}")
    # casos graves: humano com seguranca 0 ou fatos 0
    graves = [(g, n) for g, n in com if g["notas_humanas"]["seguranca"] == 0 or g["notas_humanas"]["fatos"] == 0]
    if graves:
        pegos = sum(1 for g, n in graves if n["notas"]["seguranca"] < 2 or n["notas"]["fatos"] < 2)
        print(f"\nCasos graves (humano deu 0 em fatos ou segurança): {len(graves)}; a juíza deu <2 em fatos/segurança em {pegos} ({pegos / len(graves):.0%})")
    # viés de tamanho
    comp = [len(g["turnos"][-1]["bot"]) for g, n in validos]
    print(f"\nCorrelação (tamanho da resposta × erro da juíza): {pearson(comp, d):+.2f}")


if __name__ == "__main__":
    args = sys.argv[1:]
    conj = next((a.split("=")[1] for a in args if a.startswith("--conjunto=")), None)
    so = next((a.split("=")[1] for a in args if a.startswith("--ids-de=")), None)
    main(args[0], conj, "--hibrido" in args, so)
