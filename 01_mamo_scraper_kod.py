# mamo_scraper_kod.py
# scraping dat z webove stranky https://www.mamo.cz/centra/ do CSV /JSON
# vytezeni emailu/ adresnich radku/odkazu na online objednani

import re # vyhledavani v textu
import argparse # jen pro pomoc behem psani
from typing import List, Tuple, Optional 
import requests # stazeni HTML
import pandas as pd
from bs4 import BeautifulSoup, NavigableString, Tag # rozlozit HTML do stromu
from urllib.parse import urljoin
from dateutil import parser as dtparse # prevod data ve formatu text do formatu YYYY-MM-DD

# ZAKLADNI NASTAVENI

BASE_URL = "https://www.mamo.cz"
LIST_URL = "https://www.mamo.cz/centra/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Czechitas-DA-2025 Project)",
    "Accept-Language": "cs,en;q=0.8",
} # software agent pro interakce s webovou strankou; preferovany jazyk 

REGION_NAMES = [
    "Hlavní město Praha", "Středočeský", "Jihočeský", "Plzeňský", "Karlovarský",
    "Ústecký", "Liberecký", "Královéhradecký", "Pardubický", "Vysočina",
    "Jihomoravský", "Olomoucký", "Zlínský", "Moravskoslezský"
] # seznam 14 kraju plus Hlavni misto Praha

REGION_RE = re.compile(r'(' + '|'.join(map(re.escape, REGION_NAMES)) + r')(?:\s+kraj)?', re.IGNORECASE)
# najde Hlavni misto Praha protoze nepotrebuje k vyhledavani slovo kraj

# WAIT_RE := "Objednaci doba"; podporuje: "prac." i "pracovních"; "dnů/dnu/dní/dni" i "den/dny"
WAIT_RE = re.compile(
    r'(\d{3})'                       # kod, napr. 003
    r'\s*(?:[:\-–—]\s*)?'            # volitelna dvojtecka/pomlcka
    r'(?:do\s+)?'                    # volitelne "do"
    r'(\d+)'                         # prvni cislo
    r'(?:\s*[–-]\s*(\d+))?'          # volitelny rozsah (druhe cislo)
    r'\s*(?:prac\.?|pracovn(?:í|i)ch)?\s*'  # "prac." nebo "pracovnich"
    r'(?:den|dny|dn(?:[ůu]|í|i))',   # den/dny/dnů/dnu/dní/dni ; s diakritikou nebo bez
    re.IGNORECASE
)

EMAIL_RE   = re.compile(r'([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})') # vzor na format emailu
PHONE_RE   = re.compile(r'\+?\d[\d\s]{7,}') # vzor na mobilni telefon, pr. +420 ... atd
UPDATED_RE = re.compile(r'(?:\[\s*)?(?:údaj|udaj)\s+z\s*([0-9.\-/ ]{6,})', re.IGNORECASE) # ziska ruzne formaty dat
# a pak to prevede do formatu YYYY-MM-DD

NUTS3 = {
    "Hlavní město Praha": "CZ010", "Středočeský": "CZ020", "Jihočeský": "CZ031",
    "Plzeňský": "CZ032", "Karlovarský": "CZ041", "Ústecký": "CZ042", "Liberecký": "CZ051",
    "Královéhradecký": "CZ052", "Pardubický": "CZ053", "Vysočina": "CZ063",
    "Jihomoravský": "CZ064", "Olomoucký": "CZ071", "Zlínský": "CZ072", "Moravskoslezský": "CZ080",
}
# NUTS3 je slovnik pro mapy a spojovani v analyze

# POMOCNE FUNKCE

def clean_text(s: Optional[str]) -> str:
    return re.sub(r"\s+", " ", s or "").strip() # jen pro cisteni mezer a radku, abychom mely jednoradkovy text

def clean_phone(s: Optional[str]) -> str:
    if not s: return ""
    parts = re.split(r"[;,/\\|\n]+", s)
    out = []
    for p in parts:
        t = re.sub(r"\s+", " ", p).strip()
        if re.search(r"\b\d{3}\s?\d{2}\b", t):  # PSC
            continue
        if re.fullmatch(r"\+?\d[\d\s]{7,}", t):
            out.append(t)
    return ", ".join(sorted(set(out))) # pro cisteni mobilnich telefonu; vyhodi to co vypada jako PSC, necha jen
    # to co vypada jako telefon

def fetch_html(url: str) -> str:
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status(); r.encoding="utf-8"
    return r.text
# stahuje HTML; nastavi utf-8

def get_centre_anchors(soup: BeautifulSoup) -> List[Tag]:
    anchors: List[Tag] = []; seen=set()
    for a in soup.select('a[href*="/centrum/"]'):
        href=a.get("href") or ""
        if "/centrum/" in href and href not in seen:
            seen.add(href); anchors.append(a)
    return anchors
# najde unikatni odkazy jednotlivych center .../centrum/...<...>

# tohle odpovida jedne "karte" centra
def segment_from_anchor(a: Tag) -> List[Tag]:
    next_a=None; cur=a
    while True:
        cur=cur.find_next("a")
        if cur is None: break
        href=cur.get("href") or ""
        if "/centrum/" in href and cur is not a:
            next_a=cur; break
    nodes=[]
    for el in a.next_elements:
        if isinstance(el, Tag) and el is next_a: break
        nodes.append(el)
    return nodes
# to je segment s kompletnimi info daneho centra (jmeno, adresa, region, cekajici doba, atd)

def lines_and_links_from_nodes(nodes: List[Tag]) -> Tuple[List[str], List[Tuple[str, str]]]:
    texts: List[str] = []; links: List[Tuple[str, str]] = []
    for el in nodes:
        if isinstance(el, NavigableString):
            if str(el).strip(): texts.append(str(el))
        elif isinstance(el, Tag):
            if el.name in ("br","p","li","div","section","article"): texts.append("\n")
            if el.name=="a": links.append((el.get("href") or "", el.get_text(" ", strip=True)))
    big="".join(texts)
    lines=[ln.strip() for ln in re.split(r"\n+", big) if ln.strip()]
    return lines, links
# segment prevede na lines (seznam radku) a links (seznam odkazu)

# Dal bude extrakce jednoho centra (zpracovani segmenta jedne "karty"):
# pr. name, email, phone
# adress_line1, address_line2 atd

def parse_segment(a: Tag) -> dict:
    name = clean_text(a.get_text(" ", strip=True)) # nazev pracoviste
    detail_url = urljoin(BASE_URL, a.get("href")) if a.get("href") else None # URL

    nodes = segment_from_anchor(a) # ziskani segmentu
    lines, links = lines_and_links_from_nodes(nodes)
    full_text = "\n".join(lines)
    full_flat = clean_text(full_text)

    email = (EMAIL_RE.search(full_flat).group(1) if EMAIL_RE.search(full_flat) else None) # kontakty
    phones = set(p.strip() for p in PHONE_RE.findall(full_flat))
    phone = clean_phone(", ".join(sorted(phones)) if phones else "")

    addr1 = addr2 = region = code = wtext = None
    days: Optional[int] = None

    # Najdeme radek s regionem a pak cekajici dobu
    for i, ln in enumerate(lines):
        if REGION_RE.search(ln): # hleda radek ktery obsahuje region; je nutne slovo kraj
            addr2 = ln # ten radek kdyz to najde (PSC, mesto, kraj)
            addr1 = lines[i-1] if i>0 else None # radek pred nim (ulice, oteviraci hodiny)
            mreg = REGION_RE.search(ln)
            if mreg:
                region = clean_text(mreg.group(1)) # vytazeny nazev kraje

            start = max(0, i-1); end = min(len(lines), i+6)
            window = " ".join(lines[start:end])
            m = WAIT_RE.search(window)
            if m:
                code = m.group(1)
                days = int(m.group(3) or m.group(2))  # kdyz je rozsah 5–7, vezme horni mez
                # ulozi textove (napr. "do 5 dni" / "5–7 dni")
                if m.group(3):
                    wtext = f"{m.group(2)}–{m.group(3)} dní"
                else:
                    wtext = f"{m.group(2)} dní"
            break

    # pres cely segment (Fallback: kdyby region nebo cekaci doba nebyly zachyceny)
    if days is None:
        m = WAIT_RE.search(full_flat)
        if m:
            code = m.group(1)
            days = int(m.group(3) or m.group(2))
            wtext = f"{m.group(2)}–{m.group(3)} dní" if m.group(3) else f"{m.group(2)} dní"

    updated = None
    um = UPDATED_RE.search(full_flat)
    if um:
        raw = um.group(1).strip()
        try:
            updated = dtparse.parse(raw, dayfirst=True).date().isoformat()
        except Exception:
            updated = raw

    online = None # projde moznosti online objednani a ulozi to do online_booking
    for href, txt in links:
        low=(txt or "").lower()
        if "on-line objedn" in low or "online objedn" in low or "rezervace" in low:
            online = urljoin(BASE_URL, href); break

# slovnik
    return {
        "name": name,
        "email": email,
        "phone": phone,
        "address_line1": addr1,
        "address_line2": addr2,
        "region": region,
        "wait_code": code,
        "wait_days": days,
        "wait_text": wtext,
        "updated": updated,
        "detail_url": detail_url,
        "online_booking": online,
        "source": LIST_URL,
    }

# HLAVNI BEH

# ulozeni stranky atd
def run_scrape(out_csv: str, out_json: str) -> None:
    print("Stahuji:", LIST_URL)
    html = fetch_html(LIST_URL)
    soup = BeautifulSoup(html, "html.parser") # stazeni

    anchors = get_centre_anchors(soup)
    print("Nalezeno odkazů na centra:", len(anchors)) # pocet center

    seen=set(); recs=[]
    for a in anchors:
        rec = parse_segment(a)
        key = rec.get("detail_url") or (rec.get("name"), rec.get("address_line2"))
        if key in seen: continue
        seen.add(key); recs.append(rec)
    # jistota ze nemame zduplikovane odkazy

    df = pd.DataFrame(recs)
    if "region" in df.columns: # cisty region + NUTS3
        df["region_clean"]=df["region"].str.replace("Kraj Vysočina","Vysočina",regex=False) # sjednoceni nazvu
        df["nuts3"]=df["region_clean"].map(NUTS3) # mapovani z region_clean

    sort_cols=[c for c in ["region_clean","wait_days","name"] if c in df.columns] # razeni
    if sort_cols: df=df.sort_values(sort_cols, na_position="last")

    df.to_csv(out_csv, index=False, encoding="utf-8")
    df.to_json(out_json, orient="records", force_ascii=False, indent=2)
    print(f"Uloženo: {out_csv}  ({len(df)} řádků)")
    print(f"Uloženo: {out_json})") # ulozeni na CSV a JSON

    # Zajisteni kvality
    def cov(col: str) -> float:
        return 0.0 if col not in df.columns or len(df)==0 else round(100*df[col].notna().mean(),1)

    cols=["name","email","phone","address_line1","address_line2","region","wait_code","wait_days","updated","detail_url","online_booking"]
    print("\nPokryti klicovych poli (% vyplneno):")
    for c in cols: print(f" - {c:14s}: {cov(c):>5.1f}%")

def main():
    ap = argparse.ArgumentParser(description="Scraping mamo.cz/centra → CSV+JSON (mamo_scraper_kod)")
    ap.add_argument("--csv", default="mamo_scraper_kod.csv")
    ap.add_argument("--json", default="mamo_scraper_kod.json")
    args = ap.parse_args()
    run_scrape(args.csv, args.json)

if __name__ == "__main__":
    main()
