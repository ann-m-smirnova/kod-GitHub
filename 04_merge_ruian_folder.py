# RUIAN
import csv
from pathlib import Path
import pandas as pd
import unicodedata

# Nastaveni cest
# adresar kde mame: centra_clean_for_join.csv a hromady csv z RUAIN
PROJECT_ROOT = Path("/Users/anna.smirnova/CzechitasFolderPython/DA_Projekt")
CSV_DIR = PROJECT_ROOT / "CSV" # adresar, kde mame vse csv z RUIAN
CENTRA_FILE = PROJECT_ROOT / "centra_clean_for_join.csv" # soubor s mamocentra (vycisteny)
OUT_FILE = PROJECT_ROOT / "ruian_for_mammo.csv" # sem se zapise zfiltrovany RUIAN

SKIP_NAMES = {
    "centra_clean_for_join.csv",
    "mamo_centra_clean.csv",
    "mamo_scraper_kod.csv",
}

def normalize_ascii(s: str) -> str: # Uppercase a strip diacritics from a string
    if not isinstance(s, str):
        s = str(s)
    nfkd = unicodedata.normalize("NFKD", s)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).upper() # odstraneni diakritiky

def main(): # nacti mamocentra a priprav PSC
    centra_df = pd.read_csv(CENTRA_FILE, dtype=str).fillna("")
    psc_set = { # PSC v souboru je bez mezer
        p.strip().replace(" ", "")
        for p in centra_df["PSC_NORM"].astype(str).tolist()
        if p and p.strip()
    }
    print(f"[INFO] Mam {len(psc_set)} unikatnich PSC z mammo center")

    out_cols = None # priprava vystupu
    rows_written = 0
    files_processed = 0

    with open(OUT_FILE, "w", newline="", encoding="utf-8") as fout:
        writer = None

        for csv_path in sorted(CSV_DIR.glob("*.csv")): # projdi vsechny CSV v adresari 
            if csv_path.name in SKIP_NAMES: # pokud v tom adresari by byl navic treba mammo_centra_clean.csv , preskoc ho
                print(f"[SKIP] {csv_path.name}")
                continue

            files_processed += 1
            print(f"[INFO] Zpracovavam soubor {files_processed}: {csv_path.name}")

            # cteme po castech (chunks) 
            # zkusime cp1250 (RUIAN z CUZK je typicky v CP1250), kdyz to nepujde, soubor preskocime
            try:
                chunks = pd.read_csv(
                    csv_path,
                    dtype=str,
                    sep=";",
                    encoding="cp1250",
                    chunksize=20000,
                )
            except UnicodeDecodeError:
                # zkusime utf-8 (kdybych omylem zkopirovala jiny CSV)
                try:
                    chunks = pd.read_csv(
                        csv_path,
                        dtype=str,
                        sep=";",
                        encoding="utf-8",
                        chunksize=20000,
                    )
                except Exception as e:
                    print(f"[WARN] {csv_path.name} nejde precist: {e}")
                    continue

            for chunk in chunks:
                chunk = chunk.fillna("")

                # chceme najit sloupec s PSC
                psc_col = None
                for col in chunk.columns:
                    if "PSC" in normalize_ascii(col):
                        psc_col = col
                        break

                if psc_col is None: # kdyz CSV neobsahuje PSC nemuzeme ho pouzit - preskocime
                    continue

                chunk["PSC_NORM"] = ( #znormalizujeme PSC i v RUIAN datove sade, odstranime mezery, orezeme, nechame cislo jako string
                    chunk[psc_col].astype(str).str.replace(" ", "").str.strip()
                )

                filtered = chunk[chunk["PSC_NORM"].isin(psc_set)].copy() # filtrujeme jen radky kde PSC_NORM je PSC z mamocenter
                if filtered.empty:
                    continue

                if writer is None: # pri prvnim zapisu si vezmeme hlavicku a zapiseme to do vystupu
                    writer = csv.writer(fout)
                    writer.writerow(filtered.columns.tolist())
                    out_cols = filtered.columns.tolist()

                for _, row in filtered.iterrows(): # zapis vsichni zfiltrovane radky do vystupniho csv
                    writer.writerow([row[c] for c in out_cols])
                    rows_written += 1

    print(f"[DONE] Zpracovano souboru: {files_processed}")
    print(f"[DONE] Zapsano radku: {rows_written}")
    print(f"[DONE] Vystup ulozen do: {OUT_FILE}")

if __name__ == "__main__":
    main()
