# mammocentrahackaton.py
import pandas as pd
import re
from pathlib import Path

# root dir = adresar, kde mam CSV
ROOT = Path("/Users/anna.smirnova/CzechitasFolderPython/DA_Projekt")

src_path = ROOT / "mamocentra_clean.csv"
out_path = ROOT / "centra_clean_for_join.csv"

print(f"Reading input from: {src_path}")

df = pd.read_csv(src_path, dtype=str)

# chci videt sloupce
print("Columns in CSV:", list(df.columns))

def split_address(addr: str):
    """Split street string into street name (upper) and house number."""
    if not isinstance(addr, str) or not addr.strip():
        return "", "", ""
    s = addr.strip()
    # extract cislo pr. 123 nebo 123/4
    m = re.search(r"(\d+)[/\\]?(\d+)?", s)
    if m:
        cislo = m.group(1)
        s_ulice = re.sub(r"\d+[/\\]?\d*", "", s).strip(" ,")
    else:
        cislo = ""
        s_ulice = s
    # prvni slovo muze byt uzitecne pro pozdejsi porovnani
    first_word = s_ulice.upper().split()[0] if s_ulice else ""
    return s_ulice.upper(), cislo, first_word

# dulezite: chci zkontrolovat nazvy sloupcu v souboru
df["ULICE_NORM"], df["CISLO_DOMOVNI"], df["ULICE_FIRSTWORD"] = zip(
    *df["street"].map(split_address)
)

df["PSC_NORM"] = df["ZIP_code"].fillna("").str.replace(" ", "")
df["CITY_NORM"] = df["City"].fillna("").str.upper().str.strip()

# ulozime to
df.to_csv(out_path, index=False)
print(f"Saved cleaned file to: {out_path}")
print("Done.")
