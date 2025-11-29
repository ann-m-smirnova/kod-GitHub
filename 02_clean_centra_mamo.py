# clean_centra_mamo.py := Cisteni
# - email:  odstrani chybne zakonceni 'On' po '.cz' (napr. '...czOn' -> '...cz') 
# - phone: pokud cislo zacina '420' bez '+', doplníme '+', tj. '420...' -> '+420...' (nikdy nevznikne '++')
# - address_line1: rozdelime na:
#    * address_line_1_1 = ze scrapovani tam se objevila pracovni doba (napr. 'pa: 7:30-12:00')
#    * address_line_1_2 = adresa (zbytek radku po pracovni dobe)
#  a puvodni 'address_line1' smazeme
# - address_line2: nechame jen 'PSC + mesto' (nebo 'mesto + PSC'), ostatní info odstranime
# - region, wait_text, updated, detail_url, online_booking, source, region_clean, nuts3: beze zmeny
# - wait_code, wait_days: smazeme sloupce

import re
import pandas as pd

IN_FILE  = "mamo_scraper_kod.csv"
OUT_FILE = "mamo_centra_clean.csv"

# ---------- regexy jen pro pomoc ----------
# Pracovni doba: den + cas (povolime tvary s/bez tecky a spojovniky/pomlcky)
DAY = r'(po|po\.|út|ut|út\.|st|st\.|čt|ct|čt\.|pá|pa|pá\.|so|so\.|ne|ne\.)'
TIME_RANGE = r'\d{1,2}:\d{2}\s*[–\-]\s*\d{1,2}:\d{2}'
HOURS_RE = re.compile(rf'^{DAY}\s*:?\s*{TIME_RANGE}', flags=re.IGNORECASE)

# Regiony (chceme odriznout cast za krajem v address_line2)
REGION_NAMES = [
    "Hlavní město Praha", "Středočeský", "Jihočeský", "Plzeňský", "Karlovarský",
    "Ústecký", "Liberecký", "Královéhradecký", "Pardubický", "Vysočina",
    "Jihomoravský", "Olomoucký", "Zlínský", "Moravskoslezský"
]
REGION_RE = re.compile(r'(' + '|'.join(map(re.escape, REGION_NAMES)) + r')(?:\s+kraj)?', re.IGNORECASE)

# PSC a mesto (povolime oba smery: PSC----> mesto i mesto ---> PSC)
POSTAL_RE = re.compile(r'\b\d{3}\s?\d{2}\b')
CITY_CHARS = r"A-Za-zÁČĎÉĚÍŇÓŘŠŤÚŮÝŽáčďéěíňóřšťúůýž0-9\.\-"
PAT_CODE_CITY = re.compile(rf'({POSTAL_RE.pattern})\s+([{CITY_CHARS}\s]+)$')   # "158 00 Praha 5"
PAT_CITY_CODE = re.compile(rf'^([{CITY_CHARS}\s]+?)\s+({POSTAL_RE.pattern})')  # "Praha 9 190 00"

# ---------- Funkce ----------
def fix_email(email: str) -> str:
    # odstranime chybne zakonceni 'On' po '.cz'
    e = (email or "").strip()
    return re.sub(r'(\.cz)(?:on)?$', r'\1', e, flags=re.IGNORECASE)

def fix_phone(phone: str) -> str:
    # pokud cislo zacina '420' bez '+', pridá '+', tj. '420...' -> '+420...'.
    # Normalizuje i '+ 420' -> '+420'. Nikdy neprida '++'.
    # Zachova puvodni vice cisel rozdelena carkou/strednikem
    
    p = (phone or "").strip()
    if not p:
        return p
    parts = re.split(r"[;,]+", p)
    out = []
    for part in parts:
        t = part.strip()
        if not t:
            continue
        t = re.sub(r'^\+\s*420', '+420', t)   # '+ 420' -> '+420'
        if re.match(r'^420\b', t):           # pridame '+' jen kdyz chybi
            t = '+420' + t[3:]
        out.append(t)
    return ", ".join(out)

def split_hours_and_address(s: str):
     
    # Z 'address_line1' oddelime uvodni pracovni dobu (pokud je) a zbytek (adresu)
    # Pokud pracovni doba neni na zacatku, vraci ('', cely_text).
     
    txt = (s or "").strip()
    if not txt:
        return "", ""
    m = HOURS_RE.search(txt)
    if m:
        # Najdeme posledni casovy rozsah a usekneme za nim (abychom pokryli 'pá: 7:30–12:00' apod.)
        last = None
        for x in re.finditer(TIME_RANGE, txt):
            last = x
        if last:
            hours = txt[:last.end()].strip()
            rest = txt[last.end():].strip()
            # Odstranime oddelovace na zacatku druhe casti
            rest = re.sub(r'^[,;:\-–—\s]+', '', rest)
            return hours, rest
    return "", txt

def extract_postal_city(s: str) -> str:
    
    # Z 'address_line2' ponechame jen PSC + mesto v puvodnim poradi:
     # - '158 00 Praha 5' (PSC ---> mesto), nebo
     # - 'Praha 9 190 00' (mesto ---> PSC).
    # Odrizne vse za nazvem kraje (pokud je v radku)
    
    txt = (s or "").strip()
    if not txt:
        return txt

    # Odriznime region, pokud je v radku
    mr = REGION_RE.search(txt)
    if mr:
        txt = txt[:mr.start()].strip()

    # Pokus 1: 'PSC + mesto'
    m1 = PAT_CODE_CITY.search(txt)
    if m1:
        return (m1.group(1) + " " + m1.group(2)).strip()

    # Pokus 2: 'mesto + PSC'
    m2 = PAT_CITY_CODE.search(txt)
    if m2:
        return (m2.group(1) + " " + m2.group(2)).strip()

    # musime vratit okoli PSC, pokud existuje
    m = POSTAL_RE.search(txt)
    if m:
        start = max(0, m.start()-20)
        end = min(len(txt), m.end()+20)
        return txt[start:end].strip()

    # jinak vratime, co je 
    return txt

# ---------- Nacteni a cisteni ----------
df = pd.read_csv(IN_FILE, dtype=str).fillna("")

# email
if "email" in df.columns:
    df["email"] = df["email"].apply(fix_email)

# phone
if "phone" in df.columns:
    df["phone"] = df["phone"].apply(fix_phone)

# address_line1 -> split do dvou novych a puvodni smazat
if "address_line1" in df.columns:
    pairs = df["address_line1"].apply(split_hours_and_address)
    df["address_line_1_1"] = [a for a, _ in pairs]  # pracovni doba
    df["address_line_1_2"] = [b for _, b in pairs]  # adresa
    df.drop(columns=["address_line1"], inplace=True)

# address_line2 -> jen 'PSC + mesto'
if "address_line2" in df.columns:
    df["address_line2"] = df["address_line2"].apply(extract_postal_city)

# smazeme wait_code a wait_days
for col in ["wait_code", "wait_days"]:
    if col in df.columns:
        df.drop(columns=[col], inplace=True)

# Ulozime to
df.to_csv(OUT_FILE, index=False, encoding="utf-8")
print(f"Ulozeno: {OUT_FILE}  ({len(df)} radku)")

