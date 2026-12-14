#!/usr/bin/env python3
"""Scarica i dati ISTAT Coeweb e li salva in dati/coeweb_dati.json."""
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request

COEWEB = "https://esploradati.istat.it/Coeweb/databrowserhub/api/core/nodes/1/datasets/"
URL_CONG = COEWEB + "IT1,DF_DCSE_CPA_ATECO2007_COE_A_Q_CONJ,1.0/data?lang=it"
URL_STORICO = COEWEB + "IT1,DF_CPA_AT2007_COE_OPT_A_REG_ALL,1.0/data?lang=it"

PROVINCIA = "ITC41"
REGIONE = "ITC4"
ITALIA = "ITTOT"
LOMBARDIA = [
    "ITC41", "ITC42", "ITC44", "ITC45", "ITC46", "ITC47",
    "ITC48", "ITC4A", "ITC4B", "ITC43", "ITC49", "IT108",
]
SETTORI = ["CA", "CB", "CC", "CD", "CE", "CF", "CG", "CH", "CI", "CJ", "CK", "CL", "CM"]

HEADERS = {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "UserLang": "it",
    "User-Agent": "Mozilla/5.0 (StatisticaVA-Report-ImportExport)",
}

INTERVALLO = 13
MAX_TENTATIVI = 4
TIMEOUT = 180
_ultima_richiesta = 0.0


def filtri(freq, aree, tipi, cpa, paesi, y1, y2):
    f = [
        {"id": "FREQ", "filterValues": freq},
        {"id": "REF_AREA", "type": "CodeValues", "filterValues": aree},
        {"id": "DATA_TYPE", "type": "CodeValues", "filterValues": tipi},
        {"id": "ADJUSTMENT", "filterValues": ["N"]},
        {"id": "CPA_ATECO2007_COE", "filterValues": cpa},
    ]
    if paesi is not None:
        f.append({"id": "PARTNER_COUNTRY", "filterValues": paesi})
    f.append({
        "id": "TIME_PERIOD",
        "type": "TimeRange",
        "filterValues": [],
        "from": f"{y1}-01-01T00:00:00",
        "to": f"{y2}-12-31T00:00:00",
    })
    return f


def post_istat(url, payload):
    global _ultima_richiesta
    ritardo = 30
    data = json.dumps(payload).encode("utf-8")
    for tentativo in range(MAX_TENTATIVI):
        attesa = INTERVALLO - (time.time() - _ultima_richiesta)
        if attesa > 0:
            time.sleep(attesa)
        _ultima_richiesta = time.time()
        req = urllib.request.Request(url, data=data, headers=HEADERS, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                testo = resp.read().decode("utf-8")
                if len(testo) < 30:
                    raise RuntimeError("Risposta ISTAT vuota")
                return json.loads(testo)
        except urllib.error.HTTPError as e:
            if e.code == 429 and tentativo < MAX_TENTATIVI - 1:
                ra = e.headers.get("Retry-After")
                pausa = min(float(ra) if ra and ra.isdigit() else ritardo, 120)
                print(f"HTTP 429: attendo {pausa}s...", flush=True)
                time.sleep(pausa)
                ritardo *= 2
                continue
            if e.code in (500, 502, 503, 504) and tentativo < MAX_TENTATIVI - 1:
                print(f"HTTP {e.code}: riprovo tra 15s...", flush=True)
                time.sleep(15)
                continue
            raise RuntimeError(f"HTTP {e.code} da ISTAT") from e
        except Exception as e:
            if tentativo < MAX_TENTATIVI - 1:
                print(f"Errore di rete ({e}): riprovo tra 10s...", flush=True)
                time.sleep(10)
                continue
            raise RuntimeError(f"Connessione a ISTAT fallita: {e}") from e
    raise RuntimeError("ISTAT non disponibile dopo più tentativi")


def leggi_jsonstat(js):
    ids = js["id"]
    dims = js["dimension"]
    pos2code = []
    etichette = []
    for d in ids:
        cat = dims[d].get("category", {})
        idx = cat.get("index")
        if isinstance(idx, list):
            codes = list(idx)
        elif isinstance(idx, dict):
            codes = [None] * len(idx)
            for c, p in idx.items():
                codes[p] = c
        else:
            codes = list(cat.get("label", {}).keys())
        pos2code.append(codes)
        etichette.append(cat.get("label", {}))

    size = js.get("size") or [len(a) for a in pos2code]
    n = len(ids)
    strides = [1] * n
    for k in range(n - 2, -1, -1):
        strides[k] = strides[k + 1] * size[k + 1]
    pos = {d: i for i, d in enumerate(ids)}

    def codice(d, i):
        k = pos[d]
        return pos2code[k][(i // strides[k]) % size[k]]

    valori = {}
    raw_val = js.get("value", {})
    voci = enumerate(raw_val) if isinstance(raw_val, list) else raw_val.items()
    for k, v in voci:
        if v is None or v == "":
            continue
        x = float(v)
        i = int(k)
        chiave = "|".join([
            str(codice("REF_AREA", i)),
            str(codice("DATA_TYPE", i)),
            str(codice("CPA_ATECO2007_COE", i)),
            str(codice("PARTNER_COUNTRY", i)),
            str(codice("TIME_PERIOD", i)),
        ])
        valori[chiave] = x

    kp = pos["PARTNER_COUNTRY"]
    paesi = [[c, etichette[kp].get(c, c)] for c in pos2code[kp]]
    return valori, paesi


def main():
    anno_corrente = datetime.date.today().year
    tutti_valori = {}
    tutti_paesi = {}

    print("1. Scarico totali Italia, Lombardia e province (2020-oggi)...", flush=True)
    v, _ = leggi_jsonstat(post_istat(
        URL_CONG,
        filtri(["A", "Q"], [ITALIA, REGIONE] + LOMBARDIA, ["EV", "IV"], ["ALL"], ["WORLD"], 2020, anno_corrente),
    ))
    tutti_valori.update(v)

    print("2. Scarico serie storica annuale Varese (2005-oggi)...", flush=True)
    v, _ = leggi_jsonstat(post_istat(
        URL_STORICO,
        filtri(["A"], [PROVINCIA], ["EV", "IV"], ["ALL"], ["WORLD"], 2005, anno_corrente),
    ))
    for k, x in v.items():
        if k not in tutti_valori:
            tutti_valori[k] = x

    print("3. Scarico settori manifatturieri Varese (2020-oggi)...", flush=True)
    v, _ = leggi_jsonstat(post_istat(
        URL_CONG,
        filtri(["A", "Q"], [PROVINCIA], ["EV", "IV"], ["ALL", "C"] + SETTORI, ["WORLD"], 2020, anno_corrente),
    ))
    tutti_valori.update(v)

    print("4. Scarico paesi e continenti Varese (2020-oggi, a blocchi di 2 anni)...", flush=True)
    for y1 in range(2020, anno_corrente + 1, 2):
        y2 = min(y1 + 1, anno_corrente)
        print(f"   anni {y1}-{y2}...", flush=True)
        v, p = leggi_jsonstat(post_istat(
            URL_CONG,
            filtri(["A", "Q"], [PROVINCIA], ["EV", "IV"], ["ALL"], None, y1, y2),
        ))
        tutti_valori.update(v)
        for cod, nome in p:
            tutti_paesi[cod] = nome

    trimestri = sorted(
        k.split("|")[4]
        for k in tutti_valori
        if k.startswith(f"{PROVINCIA}|EV|ALL|WORLD|") and "-Q" in k
    )
    if not trimestri:
        raise RuntimeError("Nessun dato trimestrale trovato per Varese")

    os.makedirs("dati", exist_ok=True)
    out = {
        "aggiornato": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ultimo_trimestre": trimestri[-1],
        "valori": list(tutti_valori.items()),
        "paesi": list(tutti_paesi.items()),
    }
    with open("dati/coeweb_dati.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))

    print(f"Completato! Salvati {len(tutti_valori)} valori. Ultimo trimestre: {trimestri[-1]}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERRORE: {exc}", file=sys.stderr)
        sys.exit(1)
