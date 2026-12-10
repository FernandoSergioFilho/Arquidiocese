"""Gera o pedido para o Gemini: uma lista, pronta para copiar, das comunidades cujo endereço
ainda falta ou não foi confirmado, com o que já sabemos de cada uma.

Saída: dados/pedidos_plus_code/PEDIDO_GEMINI.txt e codigos_gemini.json (código -> paroquia_id|nome|local).
Os códigos das 211 igrejas aproximadas são os mesmos de codigos.json; as demais ganham códigos novos.
"""
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))
from casar_lista_ia import parse_endereco  # noqa: E402
from montar_arquidiocese import contido, norm_seq  # noqa: E402

D = RAIZ / "dados" / "arquidiocese"
P = RAIZ / "dados" / "pedidos_plus_code"
APROX = ("aprox", "localidade", "bairro")


def endereco_da_lista(H, lista):
    """chave paroquia|nome|local -> endereço da lista do Google (modo IA), quando casa sem ambiguidade."""
    pars = [p for f in H["foranias"] for p in f["paroquias"]]
    out = {}
    for e in lista:
        if not e.get("endereco"):
            continue
        cab = re.sub(r"\s*\(.*$", "", e["paroquia"] or "")
        sq = norm_seq(cab)
        ps = [p for p in pars if norm_seq(p["nome"]) == sq] or [p for p in pars if sq and (contido(sq, norm_seq(p["nome"])) or contido(norm_seq(p["nome"]), sq))]
        if len(ps) > 1:
            ps = [p for p in ps if p["municipio"].lower() in (e["paroquia"] + " " + e["endereco"]).lower()]
        if len(ps) != 1:
            continue
        p = ps[0]
        nome_l = re.sub(r"^(Igreja Matriz|Matriz|Igreja|Capela|Comunidade Cat[oó]lica|Comunidade|Gruta|Santu[aá]rio|Par[oó]quia)\s+", "", e["nome"])
        dentro = " ".join(re.findall(r"\(([^)]*)\)", nome_l))
        nome_l = re.sub(r"\s*\(.*?\)", "", nome_l).split(" – ")[0].split(" - ")[0]
        s = norm_seq(nome_l)
        loc = norm_seq(dentro + " " + e["endereco"])
        cs = [c for c in p["comunidades"] if s and (norm_seq(c["nome"]) == s or (contido(norm_seq(c["nome"]), s) or contido(s, norm_seq(c["nome"])))
              and min(len(s), len(norm_seq(c["nome"]))) / max(len(s), len(norm_seq(c["nome"]))) >= 0.6)]
        if re.match(r"(?i)^igreja matriz|^matriz", e["nome"]):
            cs = [c for c in p["comunidades"] if c["matriz"]] or cs
        if len(cs) > 1:
            cs = [c for c in cs if norm_seq(c["local"]) and contido(norm_seq(c["local"]), loc)]
        if len(cs) == 1:
            out.setdefault(f"{p['id']}|{cs[0]['nome']}|{cs[0]['local']}", e["endereco"])
    return out


def divergencias():
    t = (D / "relatorio_lista_ia.txt").read_text(encoding="utf-8")
    bloco = t.split("== Divergências")[1].split("== Detalhe")[0]
    return {m.group(1).strip(): m.group(2) for m in re.finditer(r"^  (.+?) \| mapa \(.*?\) x lista: [\d.]+ km \| (.+)$", bloco, re.M)}


def main():
    H = json.loads((RAIZ / "mapa" / "dados.json").read_text(encoding="utf-8"))["hierarquia"]
    lista = json.loads((D / "lista_ia.json").read_text(encoding="utf-8"))
    antigos = json.loads((P / "codigos.json").read_text(encoding="utf-8"))
    cod_de = {v: k for k, v in antigos.items()}
    prefixo_par = {v.split("|")[0]: k[:3] for k, v in antigos.items()}
    google = endereco_da_lista(H, lista)
    diverg = divergencias()
    prox = {}
    for k in antigos:
        prox[k[:3]] = max(prox.get(k[:3], 0), int(k[3:]))

    linhas, codigos, cont = [], {}, {"sem": 0, "sem_numero": 0, "confirmar": 0, "conferir": 0}
    for f in H["foranias"]:
        bloco_f = []
        for p in f["paroquias"]:
            bloco_p = []
            for c in p["comunidades"]:
                chave = f"{p['id']}|{c['nome']}|{c['local']}"
                pos = c.get("posicao")
                g = google.get(chave) or c.get("endereco_google")
                site = c.get("endereco_site") or c.get("endereco")
                if pos in APROX:
                    rua = parse_endereco(g)[0] if g else None
                    if g and rua and not re.match(r"(?i)estr(ada|\.)? geral", rua):
                        temos, falta = f"endereço na lista anterior do Google, não confirmado: {g}", "CONFIRMAR o endereço e achar o ponto exato"
                        cont["confirmar"] += 1
                    elif g:
                        temos, falta = f"só a localidade/estrada: {g}", "RUA EXATA E NÚMERO (ou o ponto exato no Google Maps)"
                        cont["sem_numero"] += 1
                    elif site:
                        temos, falta = f"endereço do site (não achado no mapa): {site}", "CONFIRMAR o endereço e achar o ponto exato"
                        cont["confirmar"] += 1
                    else:
                        temos, falta = "nenhum endereço", "ENDEREÇO COMPLETO"
                        cont["sem"] += 1
                elif pos == "rua_google":
                    temos, falta = f"rua confirmada, ponto ainda na rua toda: {g}", "NÚMERO / ponto exato na rua"
                    cont["sem_numero"] += 1
                elif chave in diverg:
                    temos, falta = f"posição no mapa (OpenStreetMap) diferente da lista do Google: {diverg[chave]}", "CONFERIR qual é o endereço certo"
                    cont["conferir"] += 1
                else:
                    continue
                cod = cod_de.get(chave)
                if not cod:
                    pre = prefixo_par.get(p["id"]) or next(v for k, v in prefixo_par.items() if any(pp["id"] == k for pp in f["paroquias"]))
                    prox[pre] += 1
                    cod = f"{pre}{prox[pre]:02d}"
                codigos[cod] = chave
                nome = c["nome"] + (" (MATRIZ)" if c["matriz"] else "")
                bloco_p.append(f"{cod} | {nome} | {c['local']} | {c.get('municipio') or p['municipio']} | temos: {temos} | falta: {falta}")
            if bloco_p:
                mz = next((c for c in p["comunidades"] if c["matriz"]), None)
                ref = f" — matriz: {p['endereco']}" if p.get("endereco") else ""
                bloco_f += [f"{p['nome']} ({p['municipio']}){ref}"] + bloco_p + [""]
        if bloco_f:
            linhas += [f"=== {f['nome']} ===", ""] + bloco_f

    cab = f"""Preciso que você pesquise no Google Maps o endereço real de {len(codigos)} igrejas e capelas católicas da Arquidiocese de Florianópolis (Santa Catarina, Brasil).

Cada linha da lista tem: CÓDIGO | igreja | localidade | município | o que eu já tenho | o que falta.
O nome da paróquia e o endereço da matriz aparecem acima de cada grupo só como referência: NÃO use o endereço da matriz para as capelas.

Para CADA código, procure a igreja no Google Maps (nome + localidade + município) e responda UMA linha neste formato exato:
CÓDIGO | endereço completo (rua, número, bairro, município, CEP) | Plus Code do Google Maps (ex.: 5GQ4+XW Palhoça) | latitude, longitude | onde achou

Regras:
- Mantenha o CÓDIGO de cada linha (ex.: PAL07), na mesma ordem da lista.
- "onde achou": "ficha do Google Maps" quando a igreja tem ficha própria no Maps; ou o site/página onde viu o endereço.
- Se souber só parte (por exemplo, a rua sem número), escreva o que achou e deixe o resto como "?".
- Se não encontrar a igreja, escreva: CÓDIGO | NÃO ENCONTRADA
- Não invente e não use o endereço de outra igreja, de um salão ou da matriz. Prefiro "NÃO ENCONTRADA" a um palpite.
- Quando "falta" diz CONFERIR, diga qual endereço está certo segundo o Google Maps.
- Responda só com a lista, uma linha por código.
- Se a resposta ficar longa demais, pare no fim de uma forania e eu peço para continuar a partir do próximo código.

Lista:
"""
    (P / "PEDIDO_GEMINI.txt").write_text(cab + "\n" + "\n".join(linhas).rstrip() + "\n", encoding="utf-8")
    (P / "codigos_gemini.json").write_text(json.dumps(codigos, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(codigos), cont)


if __name__ == "__main__":
    main()
