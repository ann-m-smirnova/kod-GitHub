# kod-nastroj pro opravu souradnic mamocenter
# cte vstupni CSV (sloupce WGS + RUIAN v ruznych moznych nazvech)
# normalizuje numericke typy, opravuje zamenene hodnoty zemepisne sirky a delky a filtruje nemozne hodnoty
# pokud chybi WGS, prevede se z RUIAN S-JTSK (EPSG:5514) pres EPSG.io API
# pokud stale chybi, geokoduje uplnou adresu pomoci OpenStreetMap Nominatim (s omezenou rychlosti)
# pokud stale chybi, geokoduje mesto (centroid) jako posledni moznost
# Prida auditni sloupce a zapise cisty vystup CSV + CSV zpravu o kontrole kvality
"""
Pouziti (priklad):
    python geocode_mammocentra.py \
        --in  /path/CENTRA_FINAL.csv \
        --out /path/CENTRA_FINAL_GEO_WGS_FINAL.csv \
        --qa  /path/CENTRA_QA_REPORT.csv

Nazvy sloupcu muzete take upravit pomoci flags (viz napoveda argparse)

skutecne nazvy souboru muzete zadat pri spusteni skriptu v terminalu

"""
import argparse # zpracovani parametru z prikazove radky
import csv      # kvuli ulozeni s quotingem
import sys      # exit kody atd.
import time     # pauzy mezi requesty na API
from typing import Dict, Tuple, Optional # typove anotace

import pandas as pd
import requests # HTTP volani na EPSG a Nominatim
import unicodedata # odstranovani diakritiky


CZ_BBOX = {"min_lon": 12.0, "max_lon": 19.0, "min_lat": 48.0, "max_lat": 51.1} # definuje hranici CR v souradnichich WGS84
# abychom meli jistotu ze vsechny vysledne body opravdu lezi v CR

# vezme retezec, prevede na string, odebere diakritiku a kombinacni znaky, vsechny mezery nahradi podtrzitkem a da to do velkych pismen:
def norm(s: str) -> str:
    if s is None:
        return ""
    s = str(s)
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return s.replace(" ", "").replace("_", "").upper()
# pak muzeme porovnat nazvy sloupcu jako SOURADNICE_X, SOURADNICE X, Souradnice_x

# dalsi funkce prevede cokoliv, co vypada jako cislo na float:
def to_num(v) -> Optional[float]:
    try:
        if v is None:
            return None
        s = str(v).strip()
        if s == "":
            return None
        s = s.replace(",", ".")
        return float(s)
    except Exception:
        return None
# take osetri prazdne hodnoty, None, carku jako desetinnou tecku, pri chybe vrati None
#protoze v CSV casro prijde souradnice jako text "50,1234" a chceme z toho normalni cislo

# kontrola rozsahu souradnic, ze cislo ma smysl jako zemepisna sirka, delka:
def in_range_lat(v) -> bool:
    return v is not None and -90.0 <= v <= 90.0


def in_range_lon(v) -> bool:
    return v is not None and -180.0 <= v <= 180.0


def inside_cz_bbox(lon, lat) -> bool: # navic kontrola vuci CZ_BOX
    return (
        in_range_lon(lon)
        and in_range_lat(lat)
        and CZ_BBOX["min_lon"] <= lon <= CZ_BBOX["max_lon"]
        and CZ_BBOX["min_lat"] <= lat <= CZ_BBOX["max_lat"]
    )

# Detekce S-JTSK (RUIAN) hodnot, aby skript vedel, ze ma pouzit prevod pres EPSG 5514 -----> 4326
def seems_sjtsk_value(x, y) -> bool:
    # Hodnoty S-JTSK jsou v metrech (radove tisice metru a vic, ne 0.1234)
    return (to_num(x) is not None and to_num(y) is not None and abs(to_num(x)) > 1000 and abs(to_num(y)) > 1000)

# hledani RUIAN sloupcu v Tabulce: prochazi nazvy sloupcu a snazi se najit sloupec s X (Y) souradnici, vrati nazvy sloupcu s RUIAN, nebo None
def find_ruian_xy_columns(df: pd.DataFrame) -> Tuple[Optional[str], Optional[str]]:
    # vyskousej ruzne bezne nazvy
    candidates = list(df.columns)
    x_col = y_col = None
    # nejdrive normaziovane parovani
    for c in candidates:
        cu = norm(c)
        if cu in ("RUIANX", "SOURADNICEX"):
            x_col = c
        if cu in ("RUIANY", "SOURADNICEY"):
            y_col = c
    # vyslovne ceske varianty
    if x_col is None and "Souřadnice X" in df.columns:
        x_col = "Souřadnice X"
    if y_col is None and "Souřadnice Y" in df.columns:
        y_col = "Souřadnice Y"
    # ascii fallback
    if x_col is None and "SOURADNICE_X" in df.columns:
        x_col = "SOURADNICE_X"
    if y_col is None and "SOURADNICE_Y" in df.columns:
        y_col = "SOURADNICE_Y"
    # jednoduche varianty podtrzitka
    if x_col is None and "RUIAN_X" in df.columns:
        x_col = "RUIAN_X"
    if y_col is None and "RUIAN_Y" in df.columns:
        y_col = "RUIAN_Y"
    return x_col, y_col

# Prevod pres EPSG API
def epsgio_transform_5514_to_4326(x: float, y: float, session: requests.Session) -> Tuple[Optional[float], Optional[float]]:
    # zavolej EPSG.io /trans (5514 -> 4326)
    try:
        r = session.get(
            "https://epsg.io/trans",
            params={"x": x, "y": y, "s_srs": "5514", "t_srs": "4326"},
            timeout=20,
        )
        if not r.ok:
            return None, None
        data = r.json()
        lon = data.get("x")
        lat = data.get("y")
        if lon is None or lat is None:
            return None, None
        return to_num(lon), to_num(lat)
    except Exception:
        return None, None
# funkce vezme souradnici s S-JTSK a pres verejne API EPSG ji prevede do WGS84 (lon/lat) (jen volame webove API)

def nominatim_geocode(query: str, session: requests.Session) -> Tuple[Optional[float], Optional[float]]: # geokodovani pres Nominatim (OpenStreetMaps)
    try:
        r = session.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": query, "format": "json", "limit": 1},
            timeout=25,
        )
        if not r.ok:
            return None, None
        js = r.json()
        if not js:
            return None, None
        lon = to_num(js[0].get("lon"))
        lat = to_num(js[0].get("lat"))
        if inside_cz_bbox(lon, lat):
            return lon, lat
        return None, None
    except Exception:
        return None, None
# zavola Nominatim s textovym dotazem (ulice, cislo, mesto, PSC, Ceska republika), vezme prvni vysledek, prevede souradnici na cisla a overe ze jsme stale v CR

def build_address(row, street_col, num_col, city_col, zip_col) -> str: # skladani adresy z radky tabulky
    parts = []
    s = str(row.get(street_col, "")).strip()
    n = str(row.get(num_col, "")).strip()
    c = str(row.get(city_col, "")).strip()
    z = str(row.get(zip_col, "")).strip()

    if s:
        parts.append(s)
    if n:
        parts.append(n)
    if c:
        parts.append(c)
    if z:
        parts.append(z)
    parts.append("Česká republika")
    return ", ".join(parts)
# z jednoho radku DataFrame posklada textovou adresu: ulice + cislo + mesto + PSC + Ceska republika = tohle rovne pujde do nominatim_geocode()

def main(): # tady se definuji vsechna nastaveni z prikazove radky
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="in_path", required=True, help="Vstupni CSV")
    ap.add_argument("--out", dest="out_path", required=True, help="Vystupni CSV")
    ap.add_argument("--qa", dest="qa_path", default=None, help="QA report CSV (volitelne)")
    ap.add_argument("--sleep", dest="sleep_sec", type=float, default=1.0, help="Pauza mezi Nominatim pozadavky")
    # Napovedy k nazvum sloupcu (input se muze lisit)
    ap.add_argument("--wgs-lon", default="LONGITUDE_FINAL", help="WGS84 longitude column")
    ap.add_argument("--wgs-lat", default="LATITUDE_FINAL", help="WGS84 latitude column")
    ap.add_argument("--street", default="ULICE_NORM", help="Street column")
    ap.add_argument("--num", default="CISLO_DOMOVNI", help="Street number column")
    ap.add_argument("--city", default="CITY_NORM", help="City column")
    ap.add_argument("--zip", default="PSC_NORM", help="ZIP/PSC column")
    args = ap.parse_args()

    df = pd.read_csv(args.in_path, dtype=str).fillna("") # nacteni vstupne CSV

    # Priprava "audit" sloupcu
    if "GEO_SOURCE" not in df.columns:
        df["GEO_SOURCE"] = "" # z jakeho zdroje geocode pochazi: WGS / RUIAN / OpenStreetMaps (abychom vedeli zda lon/lat jsou spolehlive - RUIAN jsou nejvic spolehlive)
    df["GEO_NOTES"] = ""

    # Kopie WGS spoupcu do PLOT sloupcu - na techle sloupcich se delaji vsechny opravy, na konci se zkopiruji zpet
    df["LONGITUDE_PLOT"] = df.get(args.wgs_lon, "").apply(to_num)
    df["LATITUDE_PLOT"]  = df.get(args.wgs_lat, "").apply(to_num)

    # oprava prohozeneho lon/lat a nesmyslu
    for i in df.index:
        lon = to_num(df.at[i, "LONGITUDE_PLOT"])
        lat = to_num(df.at[i, "LATITUDE_PLOT"])

        swapped = False
        if in_range_lat(lon) and (not in_range_lat(lat)) and in_range_lon(lat):
            lon, lat = lat, lon
            swapped = True

        # odstranime mimo rozsah - None
        if not in_range_lon(lon):
            lon = None
        if not in_range_lat(lat):
            lat = None

        df.at[i, "LONGITUDE_PLOT"] = lon
        df.at[i, "LATITUDE_PLOT"] = lat
        if swapped:
            df.at[i, "GEO_NOTES"] = (str(df.at[i, "GEO_NOTES"]) + "|SWAPPED_LON_LAT").strip("|")

    # Prevod z RUIAN S-JTSK pokud WGS chybi
    x_col, y_col = find_ruian_xy_columns(df)
    sess = requests.Session()
    sess.headers.update({"User-Agent": "MammoCentra-GeoFixer/1.0"})
    cache_epsg: Dict[Tuple[float, float], Tuple[Optional[float], Optional[float]]] = {}

    if x_col and y_col:
        for i in df.index:
            if pd.isna(df.at[i, "LONGITUDE_PLOT"]) or pd.isna(df.at[i, "LATITUDE_PLOT"]):
                x = to_num(df.at[i, x_col])
                y = to_num(df.at[i, y_col])
                if seems_sjtsk_value(x, y):
                    key = (x, y)
                    if key in cache_epsg:
                        lon, lat = cache_epsg[key]
                    else:
                        lon, lat = epsgio_transform_5514_to_4326(x, y, sess)
                        cache_epsg[key] = (lon, lat)   
                        time.sleep(0.2)   

                    if inside_cz_bbox(lon, lat):
                        df.at[i, "LONGITUDE_PLOT"] = lon
                        df.at[i, "LATITUDE_PLOT"]  = lat
                        df.at[i, "GEO_SOURCE"] = (str(df.at[i, "GEO_SOURCE"]) + "|RUIAN_5514->4326").strip("|")

    # opet pouzivame cache
    cache_geo: Dict[str, Tuple[Optional[float], Optional[float]]] = {}
    for i in df.index:
        if pd.isna(df.at[i, "LONGITUDE_PLOT"]) or pd.isna(df.at[i, "LATITUDE_PLOT"]):
            q = build_address(df.loc[i], args.street, args.num, args.city, args.zip)
            if not q.strip():
                continue
            if q in cache_geo:
                lon, lat = cache_geo[q]
            else:
                lon, lat = nominatim_geocode(q, sess)
                cache_geo[q] = (lon, lat)
                time.sleep(args.sleep_sec)

            if inside_cz_bbox(lon, lat):
                df.at[i, "LONGITUDE_PLOT"] = lon
                df.at[i, "LATITUDE_PLOT"]  = lat
                df.at[i, "GEO_SOURCE"] = (str(df.at[i, "GEO_SOURCE"]) + "|GEOCODE_OSM_ADDR").strip("|")

    # Geocodovani city centroid - posledni zachrana (kdyz nemame ani adresu - vezme nazev mista) aby na mape "nezustaly diry"
    for i in df.index:
        if pd.isna(df.at[i, "LONGITUDE_PLOT"]) or pd.isna(df.at[i, "LATITUDE_PLOT"]):
            city = str(df.at[i, args.city]).strip()
            if not city:
                continue
            q = f"{city}, Česká republika"
            if q in cache_geo:
                lon, lat = cache_geo[q]
            else:
                lon, lat = nominatim_geocode(q, sess)
                cache_geo[q] = (lon, lat)
                time.sleep(args.sleep_sec)

            if inside_cz_bbox(lon, lat):
                df.at[i, "LONGITUDE_PLOT"] = lon
                df.at[i, "LATITUDE_PLOT"]  = lat
                df.at[i, "GEO_SOURCE"] = (str(df.at[i, "GEO_SOURCE"]) + "|GEOCODE_OSM_CITY").strip("|")
                df.at[i, "GEO_NOTES"] = (str(df.at[i, "GEO_NOTES"]) + "|CITY_CENTROID").strip("|")

    #  zpet do finalnich sloupcu pro Tableau (at' v sobe maji vsechny opravy)
    df["LONGITUDE_FINAL"] = df["LONGITUDE_PLOT"]
    df["LATITUDE_FINAL"]  = df["LATITUDE_PLOT"]

    #  QA report (volitelny)
    if args.qa_path:
        qa_cols = [
            "name", "ULICE_NORM", "CISLO_DOMOVNI", "CITY_NORM", "PSC_NORM",
            args.wgs_lon, args.wgs_lat
        ]
        qa_cols = [c for c in qa_cols if c in df.columns]
        qa_cols += ["LONGITUDE_PLOT", "LATITUDE_PLOT", "GEO_SOURCE", "GEO_NOTES"]
        qa = df[qa_cols].copy()
        qa.to_csv(args.qa_path, index=False)

    df.to_csv(args.out_path, index=False, quoting=csv.QUOTE_MINIMAL)
    print("[DONE] Saved:", args.out_path)


if __name__ == "__main__":
    sys.exit(main()) # ulozeni hlavniho vystupu
