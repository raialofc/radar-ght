#!/usr/bin/env python3
"""Coleta mensal das importações das NCMs da GHT no Comex Stat (MDIC/Secex).

Uso: python scripts/coletar_ncm.py data.json [--forcar]

Lê a lista em scripts/ncm_ght.json (NCM com 8 dígitos, sem pontos, como no SPR)
e grava em data.json -> "ncm": mês de referência, série de 13 meses (FOB e kg)
e os 3 principais países de origem do último mês de cada NCM.
Só consulta a API quando o Comex Stat publica um mês novo ou a lista muda.
Requer Python 3.9+ e acesso HTTPS a api-comexstat.mdic.gov.br. Sem dependências.
"""
import json, sys, time, os, urllib.request, urllib.error, hashlib, datetime

API = "https://api-comexstat.mdic.gov.br"
AQUI = os.path.dirname(os.path.abspath(__file__))

def req(path, body=None, tentativas=4):
    dados = json.dumps(body).encode() if body is not None else None
    for i in range(tentativas):
        try:
            r = urllib.request.Request(API + path, data=dados, method="POST" if body is not None else "GET",
                                       headers={"Content-Type": "application/json", "Accept": "application/json",
                                                "User-Agent": "radar-ght/1.0"})
            with urllib.request.urlopen(r, timeout=120) as f:
                j = json.load(f)
            if not j.get("success", True):
                raise RuntimeError(j.get("message") or "falha na API")
            return j["data"]
        except (urllib.error.URLError, TimeoutError, RuntimeError, ValueError) as e:
            if i == tentativas - 1:
                raise
            print(f"  tentativa {i+1} falhou ({e}); nova tentativa em {10*(i+1)}s")
            time.sleep(10 * (i + 1))

def mes_menos(ano, mes, n):
    t = ano * 12 + (mes - 1) - n
    return t // 12, t % 12 + 1

def main():
    if len(sys.argv) < 2:
        sys.exit("uso: coletar_ncm.py data.json [--forcar]")
    caminho, forcar = sys.argv[1], "--forcar" in sys.argv
    lista = json.load(open(os.path.join(AQUI, "ncm_ght.json"), encoding="utf-8"))
    codigos = [str(x["ncm"]).strip().zfill(8) for x in lista]
    assinatura = hashlib.sha1(",".join(codigos).encode()).hexdigest()[:10]
    d = json.load(open(caminho, encoding="utf-8"))
    atual = d.get("ncm") or {}

    up = req("/general/dates/updated")
    ano, mes = int(up["year"]), int(up["monthNumber"])
    ref = f"{mes:02d}/{ano}"
    if not forcar and atual.get("ref") == ref and atual.get("lista") == assinatura:
        print(f"Comex Stat sem mês novo ({ref}); nada a fazer.")
        return

    a0, m0 = mes_menos(ano, mes, 12)
    print(f"Consultando importações {m0:02d}/{a0} a {ref} para {len(codigos)} NCMs…")
    # A API trata um período que cruza o ano como "os mesmos meses em cada ano",
    # então a série é pedida em um trecho por ano.
    trechos = [(a0, m0, 12), (ano, 1, mes)] if a0 < ano else [(ano, m0, mes)]
    serie = []
    for a, mi, mf in trechos:
        serie += req("/general?language=pt", {
            "flow": "import", "monthDetail": True,
            "period": {"from": f"{a}-{mi:02d}", "to": f"{a}-{mf:02d}"},
            "filters": [{"filter": "ncm", "values": codigos}],
            "details": ["ncm"], "metrics": ["metricFOB", "metricKG"]})["list"]
    paises = req("/general?language=pt", {
        "flow": "import", "monthDetail": False,
        "period": {"from": f"{ano}-{mes:02d}", "to": f"{ano}-{mes:02d}"},
        "filters": [{"filter": "ncm", "values": codigos}],
        "details": ["ncm", "country"], "metrics": ["metricFOB", "metricKG"]})["list"]

    meses = [mes_menos(ano, mes, k) for k in range(12, -1, -1)]
    itens = []
    for x, cod in zip(lista, codigos):
        linhas = {(int(r["year"]), int(r["monthNumber"])): r for r in serie if str(r["coNcm"]).zfill(8) == cod}
        desc = next((r.get("ncm") for r in serie if str(r["coNcm"]).zfill(8) == cod), "")
        s = [[f"{m:02d}/{a}", round(float(linhas[(a, m)]["metricFOB"])) if (a, m) in linhas else 0,
              round(float(linhas[(a, m)]["metricKG"])) if (a, m) in linhas else 0] for a, m in meses]
        ps = sorted([r for r in paises if str(r["coNcm"]).zfill(8) == cod], key=lambda r: -float(r["metricFOB"]))
        tot = sum(float(r["metricFOB"]) for r in ps) or 1
        itens.append({"ncm": cod, "item": x["item"], "desc": desc or x.get("desc", ""), "serie": s,
                      "paises": [[r["country"], round(float(r["metricFOB"])), round(float(r["metricFOB"]) / tot * 100, 1)] for r in ps[:3]]})
    d["ncm"] = {"ref": ref, "publicado": up.get("updated"), "lista": assinatura,
                "coletado": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).strftime("%d/%m/%Y %H:%M"),
                "fonte": "Comex Stat (MDIC/Secex)", "url": "https://comexstat.mdic.gov.br/pt/home", "itens": itens}
    compacto = not open(caminho, encoding="utf-8").read(3).startswith("{\n")
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":") if compacto else None, indent=None if compacto else 1)
    print(f"OK: {len(itens)} NCMs, referência {ref} (publicado em {up.get('updated')}).")

if __name__ == "__main__":
    main()
