"""Confere as respostas do Gemini (dados/pedidos_plus_code/respostas/*.txt) ao PEDIDO_GEMINI.txt.
Uso: python scripts/ler_respostas_gemini.py
Saída: dados/arquidiocese/posicoes_gemini.json (posições aceitas) e dados/arquidiocese/relatorio_gemini.txt

A IA pode errar ou inventar. Uma posição só é aceita quando é conferida numa fonte aberta:
  a) Plus Code do Google Maps (decodificado aqui, sem serviço externo);
  b) a rua bate com um estabelecimento religioso do Censo 2022 (CNEFE) -> ponto do Censo;
  c) o endereço com número, ou o nome do lugar (hospital, colégio...), é achado no OpenStreetMap na mesma rua e no mesmo município;
  d) a rua existe no OpenStreetMap e é curta (até 1,2 km) -> meio da rua.
Depois: o ponto fica perto da matriz (8 km nas cidades grandes, 15 km nas demais) e a até 3 km da localidade/bairro já conhecida;
dois endereços iguais para igrejas diferentes, ou o endereço da matriz para uma capela, são recusados.
As comunidades marcadas "CONFERIR" (posição exata já no mapa) só entram no relatório; nada muda nelas."""
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))
from casar_lista_ia import ABREV, CACHE, CIDADE_GRANDE, cache, confirmar, mesma_rua, municipio_de, nome_bate, nominatim, parse_endereco, sem_acento  # noqa: E402
from montar_arquidiocese import km, norm_seq  # noqa: E402

D = RAIZ / "dados" / "arquidiocese"
P = RAIZ / "dados" / "pedidos_plus_code"
SEM_POSICAO = ("localidade", "aprox", "bairro", None)
NOVAS = ("pluscode", "endereco_google")  # posições criadas por este script (e cnefe/rua_google, que ele também usa)

# ---------- Plus Code (Open Location Code) ----------
ALF = "23456789CFGHJMPQRVWX"
RES = [20.0, 1.0, 0.05, 0.0025, 0.000125]


def olc_codifica(lat, lng):
    lat, lng = min(max(lat, -90), 89.9999999) + 90, ((lng + 180) % 360)
    s = ""
    for r in RES[:4]:
        a, b = int(lat // r), int(lng // r)
        s += ALF[a] + ALF[b]
        lat -= a * r; lng -= b * r
    return s + "+"


def olc_decodifica(cod, ref):
    """Plus Code completo ou curto (curto: recuperado pelo ponto de referência mais próximo). Devolve o centro (lat, lng)."""
    cod = cod.upper().strip()
    if not re.fullmatch(rf"[{ALF}0]{{2,8}}\+[{ALF}]{{2,3}}", cod):
        return None
    sep = cod.index("+")
    if sep < 8:
        falta = 8 - sep
        cod = olc_codifica(*ref)[:falta] + cod
    dig = cod.replace("+", "")[:10]
    lat = lng = 0.0
    for i in range(5):
        lat += ALF.index(dig[2 * i]) * RES[i]
        lng += ALF.index(dig[2 * i + 1]) * RES[i]
    lat, lng = lat - 90 + RES[4] / 2, lng - 180 + RES[4] / 2
    if sep < 8:  # escolhe, entre as células vizinhas, a mais perto da referência
        r = 20 ** (2 - (8 - sep) / 2)
        if ref[0] - r / 2 > lat: lat += r
        elif ref[0] + r / 2 < lat: lat -= r
        if ref[1] - r / 2 > lng: lng += r
        elif ref[1] + r / 2 < lng: lng -= r
    return round(lat, 6), round(lng, 6)


# ---------- respostas ----------
def ler_respostas():
    out = {}
    for arq in sorted((P / "respostas").glob("*.txt")):
        for linha in arq.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*([A-Z]{3}\d{2})\s*\|\s*(.*)$", linha)
            if not m:
                continue
            campos = [x.strip() for x in m.group(2).split(" | ")]
            if re.match(r"(?i)n[aã]o encontrad", campos[0]):
                out[m.group(1)] = None
                continue
            campos += ["?"] * (4 - len(campos))
            out[m.group(1)] = {"endereco": campos[0], "plus": campos[1], "coord": campos[2], "fonte": " | ".join(campos[3:]), "arquivo": arq.name}
    return out


def limpa_rua(end):
    """'Rua Geral Penha (Rod. X), s/n - ...' -> 'Rua Geral Penha, s/n - ...'; 'A / B' e 'A, Estr. B' ficam só com A."""
    partes = re.split(r"\s+[-–]\s+", end, maxsplit=1)
    rua = re.sub(r"\s*\([^)]*\)", "", partes[0])
    num = re.search(r",\s*(\d+[\w]*(?:[-/]\d+)?|s/n)\s*$", rua)
    base = rua[:num.start()] if num else rua
    base = re.split(r"\s*/\s*|,\s*", base)[0]
    n = num.group(1) if num else None
    n = re.match(r"\d+", n).group(0) if n and n[0].isdigit() else n
    return f"{base}{', ' + n if n else ''}" + (" - " + partes[1] if len(partes) > 1 else "")


def lugar_entre_parenteses(end):
    m = re.search(r"\(([^)]*)\)", re.split(r"\s+[-–]\s+", end, maxsplit=1)[0])
    if not m:
        return None
    nome = m.group(1).split(" / ")[0].strip()
    return nome if re.search(r"(?i)hospital|asilo|col[eé]gio|centro educacional|instituto|prov[ií]ncia|escola", nome) else None


def cidade_de(x):
    a = x.get("address", {})
    return a.get("city") or a.get("town") or a.get("municipality") or a.get("village") or ""


def pelo_numero_ou_lugar(rua, num, mun, lugar):
    """Endereço com número, ou o nome do lugar, achado no OpenStreetMap na mesma rua e no mesmo município."""
    rua_q = " ".join(ABREV.get(w.lower().rstrip("."), w) if w.endswith(".") else w for w in rua.split())
    pedidos = []
    if lugar:
        pedidos.append(("lugar", {"q": f"{lugar}, {mun}, Santa Catarina", "countrycodes": "br", "limit": 5, "addressdetails": 1}))
    if num:
        pedidos.append(("número", {"street": f"{num} {rua_q}", "city": mun, "state": "Santa Catarina", "country": "Brasil", "limit": 5, "addressdetails": 1}))
    for tipo, q in pedidos:
        for x in nominatim(q) or []:
            a = x.get("address", {})
            if sem_acento(cidade_de(x)) != sem_acento(mun) or not mesma_rua(rua, a.get("road") or ""):
                continue
            if tipo == "número" and a.get("house_number", "").split(",")[0].strip() != num:
                continue
            if tipo == "lugar" and x.get("category") == "highway":
                continue
            return (round(float(x["lat"]), 6), round(float(x["lon"]), 6)), f"{tipo} achado no OpenStreetMap: {x.get('display_name', '')[:90]}"
    return None, None


def main():
    H = json.loads((RAIZ / "mapa" / "dados.json").read_text(encoding="utf-8"))["hierarquia"]
    cnefe = json.loads((D / "cnefe_religiosos.json").read_text(encoding="utf-8"))
    codigos = json.loads((P / "codigos_gemini.json").read_text(encoding="utf-8"))
    pedido = (P / "PEDIDO_GEMINI.txt").read_text(encoding="utf-8")
    anterior = json.loads((D / "posicoes_gemini.json").read_text(encoding="utf-8"))["posicoes"] if (D / "posicoes_gemini.json").exists() else {}
    respostas = ler_respostas()
    onde = {}
    for f in H["foranias"]:
        for p in f["paroquias"]:
            for c in p["comunidades"]:
                onde[f"{p['id']}|{c['nome']}|{c['local']}"] = (p, c)

    # endereços repetidos entre igrejas diferentes (rua + número)
    def chave_end(e):
        r, n, _, m = parse_endereco(limpa_rua(e))
        return (norm_seq(r or "") and " ".join(norm_seq(r)), n, m) if r and n else None
    rep = {}
    for cod, r in respostas.items():
        if r and chave_end(r["endereco"]):
            rep.setdefault(chave_end(r["endereco"]), []).append(cod)

    aceitas, rel, st = {}, [], {"respondidas": 0, "nao_encontradas": 0, "aceitas": 0, "recusadas": 0, "conferir": 0}
    for cod in codigos:
        if cod not in respostas:
            continue
        r = respostas[cod]
        chave = codigos[cod]
        p, c = onde[chave]
        if r is None:
            st["nao_encontradas"] += 1; continue
        st["respondidas"] += 1
        linha_pedido = next(l for l in pedido.splitlines() if l.startswith(cod + " |"))
        if "falta: CONFERIR" in linha_pedido:
            st["conferir"] += 1
            rel.append(f"  CONFERIR {cod} {chave}: mapa ({c.get('posicao')}) fica; Gemini: {r['endereco']} [{r['fonte']}]")
            continue
        # ponto de referência: a posição que a igreja tinha antes deste script
        ref = anterior.get(chave, {}).get("ref") or {"lat": c.get("lat"), "lng": c.get("lng"), "posicao": c.get("posicao")}
        if c.get("posicao") not in SEM_POSICAO + NOVAS + ("rua_google", "cnefe") or (c.get("posicao") in ("cnefe", "rua_google") and chave not in anterior and ref["posicao"] != "rua_google"):
            rel.append(f"  já exata {cod} {chave} ({c.get('posicao')}): nada muda"); continue
        mz = next(x for x in p["comunidades"] if x["matriz"])
        end = limpa_rua(r["endereco"])
        rua, num, bairro, mun = parse_endereco(end)
        mun = mun or c.get("municipio") or p["municipio"]
        ponto = como = fonte = None
        cn = None
        # a) Plus Code
        pc = re.search(rf"[{ALF}]{{2,8}}\+[{ALF}]{{2,3}}", (r["plus"] + " " + r["endereco"]).upper())
        if pc:
            ponto = olc_decodifica(pc.group(0), (mz["lat"], mz["lng"]))
            como, fonte = "pluscode", f"Plus Code {pc.group(0)} (Google Maps, via Gemini)"
        if not ponto and rua:
            k = chave_end(r["endereco"])
            if k and len(rep.get(k, [])) > 1:
                rel.append(f"  RECUSADA {cod} {chave}: mesmo endereço de {[x for x in rep[k] if x != cod]} -> {r['endereco']}")
                st["recusadas"] += 1; continue
            if mz is not c and num and p.get("endereco") and num in p["endereco"] and mesma_rua(rua, re.split(r",", p["endereco"])[0]):
                rel.append(f"  RECUSADA {cod} {chave}: é o endereço da matriz -> {r['endereco']}")
                st["recusadas"] += 1; continue
            # b) Censo 2022 / d) rua curta no OSM
            ponto, como, fonte, cn = confirmar(rua, num, bairro, mun, c, cnefe)
            # c) número ou nome do lugar no OSM (melhor que o meio da rua)
            if como != "cnefe":
                pt, f2 = pelo_numero_ou_lugar(rua, num, mun, lugar_entre_parenteses(r["endereco"]))
                if pt:
                    ponto, como, fonte, cn = pt, "endereco_google", f2, None
            if ponto:
                como = {"rua": "rua_google"}.get(como, como)
        if not ponto:
            motivo = "sem rua nem Plus Code" if not rua else "rua não confirmada no Censo/OpenStreetMap"
            rel.append(f"  sem posição {cod} {chave}: {motivo} -> {r['endereco']}")
            st["recusadas"] += 1; continue
        if ref["posicao"] == "rua_google" and como == "rua_google":
            rel.append(f"  igual {cod} {chave}: continua no meio da rua -> {r['endereco']}"); continue
        # conferências de distância
        # Plus Code vem da ficha do próprio Google Maps: tolera mais (paróquias rurais com vários municípios)
        muns_par = {x.get("municipio") for x in p["comunidades"]} | {municipio_de(x["local"]) for x in p["comunidades"]} | {p["municipio"]}
        lim = 8 if p["municipio"] in CIDADE_GRANDE else 15
        if como == "pluscode" and municipio_de(r["endereco"]) in muns_par:
            lim = 25
        lim_loc = 6 if como == "pluscode" else 3
        problema = None
        perto_loc = ref["posicao"] == "localidade" and ref.get("lat") and km(ponto, (ref["lat"], ref["lng"])) <= lim_loc
        vizinha = next((x for x in p["comunidades"] if x is not c and x.get("posicao") in ("osm", "cnefe", "endereco", "rua") and "lat" in x
                        and km(ponto, (x["lat"], x["lng"])) < 0.04), None)
        if vizinha:
            problema = f"no mesmo lugar da igreja {vizinha['nome']} ({vizinha['local']})"
        elif mz is not c and not perto_loc and mz.get("posicao") not in ("aprox", None) and "lat" in mz and km(ponto, (mz["lat"], mz["lng"])) > lim:
            problema = f"longe da matriz ({km(ponto, (mz['lat'], mz['lng'])):.1f} km)"
        elif ref["posicao"] in ("localidade", "bairro", "rua_google") and ref.get("lat") and km(ponto, (ref["lat"], ref["lng"])) > lim_loc:
            problema = f"longe da localidade conhecida ({km(ponto, (ref['lat'], ref['lng'])):.1f} km)"
        if problema:
            rel.append(f"  RECUSADA {cod} {chave}: {problema} -> {r['endereco']}")
            st["recusadas"] += 1; continue
        v = {"lat": ponto[0], "lng": ponto[1], "posicao": como, "endereco": r["endereco"], "fonte": f"Gemini ({r['fonte']}) · {fonte}", "codigo": cod,
             "ref": ref}
        if cn:
            v["cnefe"] = f"{cn['nome'].title()}, {cn['logradouro'].title()}{', ' + str(cn['numero']) if str(cn['numero']) not in ('0', '') else ''}"
        aceitas[chave] = v
        st["aceitas"] += 1
        rel.append(f"  ACEITA ({como}) {cod} {chave} <- {r['endereco']} · {fonte}")

    # o mesmo ponto para igrejas diferentes: fica só a que o Censo nomeia; as outras saem
    por_ponto = {}
    for k, v in aceitas.items():
        por_ponto.setdefault((v["lat"], v["lng"]), []).append(k)
    for ks in por_ponto.values():
        if len(ks) < 2 or len({tuple(k.split("|")[1:]) for k in ks}) == 1:  # a mesma capela listada por duas paróquias pode dividir o ponto
            continue
        fica = [k for k in ks if aceitas[k].get("cnefe") and nome_bate(aceitas[k]["cnefe"], onde[k][1]["nome"])]
        for k in ks:
            if len(fica) != 1 or k != fica[0]:
                rel.append(f"  RECUSADA {aceitas[k]['codigo']} {k}: mesmo ponto de {[aceitas[x]['codigo'] for x in ks if x != k]}")
                st["aceitas"] -= 1; st["recusadas"] += 1
                del aceitas[k]
    CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    faltam = [c for c in codigos if c not in respostas]
    st["sem_resposta_ainda"] = len(faltam)
    (D / "posicoes_gemini.json").write_text(json.dumps({"_sobre": __doc__.split("\n\n")[1], "posicoes": aceitas}, ensure_ascii=False, indent=1), encoding="utf-8")
    txt = [json.dumps(st, ensure_ascii=False), "", "Ainda sem resposta: " + " ".join(faltam), ""] + rel
    (D / "relatorio_gemini.txt").write_text("\n".join(txt) + "\n", encoding="utf-8")
    print(json.dumps(st, ensure_ascii=False))


if __name__ == "__main__":
    main()
