"""A IA juíza avalia as comparações gravadas pelo site e mostra a nota dela ao lado da sua.

Uso (na raiz do projeto, com o Ollama ligado):  python scripts/juiza_log.py [--modelo qwen2.5:7b] [--refazer]
Lê data/comparacoes/*.json e grava o resultado dentro do próprio arquivo ("juiza"), além de
um resumo em data/comparacoes/relatorio.md. Mesma configuração que mais concordou com o humano
na medição: exemplos + resposta esperada (quando você a preencheu).
"""
import argparse
import json
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "scripts"))
import juiza  # noqa: E402
import juiza_fatos  # noqa: E402
from app.comparar import NOMES_BOTS, pasta_log  # noqa: E402


def caso_de(registro: dict, item: dict) -> dict:
    return {"turnos": [{"cliente": registro["pergunta"], "bot": item["resposta"]}],
            "esperado": registro.get("esperado", "")}


def total_humano(item: dict):
    return sum(item["notas"].values()) if item.get("notas") else None


def linha_do_relatorio(registro: dict) -> list[str]:
    linhas = [f"## {registro['pergunta']}", f"{registro['data']} · esperado: {registro.get('esperado') or '(não preenchido)'}", "",
              "| Bot | Você | Juíza | Tempo | Bug | Observações |", "|---|---|---|---|---|---|"]
    for item in sorted(registro["respostas"].values(), key=lambda i: list(NOMES_BOTS).index(i["versao"])):
        if "resposta" not in item:
            continue
        j = item.get("juiza") or {}
        obs = [item.get("comentario", ""), j.get("justificativa", "")] + (j.get("fatos_codigo") or {}).get("problemas", [])
        texto = " / ".join(str(o) for o in obs if o).replace("|", "\\|").replace("\n", " ")
        humano, da_juiza = total_humano(item), j.get("total")
        linhas.append(f"| {NOMES_BOTS[item['versao']]} | {'-' if humano is None else humano} | "
                      f"{'-' if da_juiza is None else da_juiza} | {item.get('segundos', '-')} s | "
                      f"{'sim' if item.get('bug') else ''} | {texto} |")
    return linhas + [""]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modelo", default="qwen2.5:7b")
    ap.add_argument("--refazer", action="store_true", help="avalia de novo o que já tem nota da juíza")
    a = ap.parse_args()
    os.chdir(RAIZ)
    arquivos = sorted(pasta_log().glob("*.json"))
    if not arquivos:
        print("Nenhuma comparação gravada ainda. Use a página /comparar primeiro.")
        return 0
    loja = json.loads(Path("data/loja-v2.json").read_text(encoding="utf-8"))
    gabarito = json.loads(Path("data/juiza/gabarito.json").read_text(encoding="utf-8"))["casos"]
    extra, _ = juiza.exemplos(gabarito)
    relatorio = ["# Comparações: sua nota x nota da juíza (0 a 12)", "", f"Modelo da juíza: {a.modelo}", ""]
    for arquivo in arquivos:
        registro = json.loads(arquivo.read_text(encoding="utf-8"))
        # Sem avaliação salva, a comparação ainda está aberta na tela: fica para depois.
        if not registro.get("avaliado"):
            continue
        for item in registro["respostas"].values():
            if "resposta" not in item or (item.get("juiza") and not a.refazer):
                continue
            caso = caso_de(registro, item)
            resultado = juiza.julgar(a.modelo, caso, loja, extra, bool(caso["esperado"]), timeout=600)
            resultado["modelo"] = a.modelo
            resultado["fatos_codigo"] = juiza_fatos.verificar(caso["turnos"])
            item["juiza"] = resultado
            print(f"{registro['id']} {NOMES_BOTS[item['versao']]}: juíza={resultado['total']} "
                  f"você={total_humano(item)} ({resultado['segundos']}s)", flush=True)
            arquivo.write_text(json.dumps(registro, ensure_ascii=False, indent=1), encoding="utf-8")
        relatorio += linha_do_relatorio(registro)
    destino = pasta_log() / "relatorio.md"
    destino.write_text("\n".join(relatorio), encoding="utf-8")
    print(f"Relatório: {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
