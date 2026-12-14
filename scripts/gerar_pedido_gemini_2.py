"""Segunda rodada do pedido ao Gemini: só o que ainda falta, depois das respostas da primeira.
Uso: python scripts/gerar_pedido_gemini_2.py  (depois de ler_respostas_gemini.py)
Saída: dados/pedidos_plus_code/PEDIDO_GEMINI_2.txt

Fica de fora quem já foi posicionado e as conferências já resolvidas (a posição do OpenStreetMap fica).
Quem ainda não foi perguntado entra como antes; quem não foi achado ou não pôde ser confirmado entra com a
resposta anterior e o motivo, pedindo de preferência o Plus Code da ficha do Google Maps."""
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))
from ler_respostas_gemini import ler_respostas  # noqa: E402

D = RAIZ / "dados" / "arquidiocese"
P = RAIZ / "dados" / "pedidos_plus_code"


def motivo_simples(linha):
    if "no mesmo lugar da igreja" in linha:
        outra = re.search(r"no mesmo lugar da igreja (.+?) -> ", linha).group(1)
        return f"esse endereço é o da igreja {outra}, outra comunidade da mesma paróquia; preciso o desta"
    if "longe da" in linha:
        d = re.search(r"\(([\d.]+ km)\)", linha).group(1)
        return f"esse endereço fica a {d} de onde a comunidade deveria estar; talvez seja outra igreja"
    if "sem rua nem Plus Code" in linha:
        return "veio sem rua e sem Plus Code"
    if "continua no meio da rua" in linha:
        return "só a rua, sem o ponto exato da igreja"
    if "rua não confirmada" in linha:
        return "a rua não aparece nos mapas abertos ou é uma estrada longa demais para achar a igreja"
    return "não deu para confirmar"


def main():
    respostas = ler_respostas()
    aceitas = json.loads((D / "posicoes_gemini.json").read_text(encoding="utf-8"))["posicoes"]
    codigos = json.loads((P / "codigos_gemini.json").read_text(encoding="utf-8"))
    rel = (D / "relatorio_gemini.txt").read_text(encoding="utf-8").splitlines()
    pedido = (P / "PEDIDO_GEMINI.txt").read_text(encoding="utf-8").split("\nLista:\n", 1)[1].splitlines()

    saida, grupo, forania, cont = [], [], None, {"nunca": 0, "nao_achou": 0, "rever": 0}
    cab_par = None

    def fecha_grupo():
        nonlocal grupo
        if grupo:
            if forania:
                saida.extend(forania)
                forania.clear()
            saida.extend([cab_par] + grupo + [""])
        grupo = []

    forania = []
    for l in pedido:
        m = re.match(r"^([A-Z]{3}\d{2}) \| (.*)$", l)
        if l.startswith("=== "):
            fecha_grupo(); forania = [l, ""]; continue
        if not m:
            if l.strip():
                fecha_grupo(); cab_par = l
            continue
        cod, resto = m.groups()
        if codigos[cod] in aceitas or "falta: CONFERIR" in resto:
            continue
        base = resto.split(" | temos: ")[0]
        temos = resto.split(" | temos: ")[1].split(" | falta: ")[0]
        if cod not in respostas:
            grupo.append(l); cont["nunca"] += 1; continue
        r = respostas[cod]
        if r is None:
            grupo.append(f"{cod} | {base} | temos: {temos} | antes: o Google Maps não achou; procure também por variações do nome, pela localidade e pelas páginas da paróquia | falta: PLUS CODE ou endereço com número")
            cont["nao_achou"] += 1; continue
        lr = next((x for x in rel if f" {cod} " in x), "")
        grupo.append(f"{cod} | {base} | resposta anterior: {r['endereco']} | problema: {motivo_simples(lr)} | falta: PLUS CODE da ficha do Google Maps")
        cont["rever"] += 1
    fecha_grupo()

    total = sum(cont.values())
    cab = f"""Preciso que você pesquise no Google Maps a localização real de {total} igrejas e capelas católicas da Arquidiocese de Florianópolis (Santa Catarina, Brasil). Algumas já foram pesquisadas antes sem sucesso: a linha traz a resposta anterior e o problema dela.

Cada linha da lista tem: CÓDIGO | igreja | localidade | município | o que já se sabe | o que falta.
O nome da paróquia e o endereço da matriz aparecem acima de cada grupo só como referência: NÃO use o endereço da matriz para as capelas.

O MAIS IMPORTANTE É O PLUS CODE: na ficha da igreja no Google Maps, é o código com "+" ao lado do ícone de localização (ex.: 5GQ4+XW Palhoça). Ele marca o ponto exato, mesmo em estrada sem número.

Para CADA código, responda UMA linha neste formato exato:
CÓDIGO | endereço completo (rua, número, bairro, município, CEP) | Plus Code (ex.: 5GQ4+XW Palhoça) | latitude, longitude | onde achou

Regras:
- Mantenha o CÓDIGO de cada linha (ex.: PAL07), na mesma ordem da lista.
- "onde achou": "ficha do Google Maps" quando a igreja tem ficha própria no Maps; ou o site/página onde viu o endereço.
- Se souber só parte, escreva o que achou e deixe o resto como "?".
- Se não encontrar a igreja, escreva: CÓDIGO | NÃO ENCONTRADA
- Não invente e não use o endereço de outra igreja (nem de outra comunidade da mesma paróquia), de um salão ou da matriz. Prefiro "NÃO ENCONTRADA" a um palpite.
- Responda só com a lista, uma linha por código.
- Se a resposta ficar longa demais, pare no fim de uma forania e eu peço para continuar a partir do próximo código.

Lista:
"""
    (P / "PEDIDO_GEMINI_2.txt").write_text(cab + "\n" + "\n".join(saida).rstrip() + "\n", encoding="utf-8")
    print(total, cont)


if __name__ == "__main__":
    main()
