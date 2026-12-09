#!/usr/bin/env python3
"""Met à jour le CSV du site à partir du jeu quotidien Sondax (d'après Wikipédia).

Le CSV Sondax est au format long (une ligne par candidat et configuration).
Ce script le pivote en format large, compatible avec index.html.
Les données historiques antérieures au 26 février 2026 sont conservées.
"""

from __future__ import annotations

import csv
import io
import re
import sys
import unicodedata
from collections import OrderedDict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "sondages_1er_tour_2027.csv"
SOURCE_URL = "https://sondax.fr/donnees/sondages-presidentielle-2027.csv"
FIRST_SOURCE_DATE = date(2026, 2, 26)

MONTHS_FR = {
    1: "janvier", 2: "février", 3: "mars", 4: "avril",
    5: "mai", 6: "juin", 7: "juillet", 8: "août",
    9: "septembre", 10: "octobre", 11: "novembre", 12: "décembre",
}
MONTHS_BY_NAME = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4,
    "mai": 5, "juin": 6, "juillet": 7, "aout": 8,
    "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12,
}


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.lower().replace("’", "'")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


# Les colonnes courtes déjà présentes dans le fichier de ton site.
CANDIDATE_ALIASES = {
    "nathalie arthaud": "Arthaud",
    "jean luc melenchon": "Mélenchon",
    "eric zemmour": "Zemmour",
    "fabien roussel": "Roussel",
    "nicolas dupont aignan": "Dupont-Aignan",
    "marine tondelier": "Tondelier",
    "bruno retailleau": "Retailleau",
    "marine le pen": "Le Pen",
    "raphael glucksmann": "Glucksmann",
    "edouard philippe": "Philippe",
    "gabriel attal": "Attal",
    "jordan bardella": "Bardella",
    "dominique de villepin": "Villepin",
    "philippe poutou": "Poutou",
    "david lisnard": "Lisnard",
    "laurent wauquiez": "Wauquiez",
    "olivier faure": "Faure",
    "francois hollande": "Hollande",
    "bruno le maire": "Le Maire",
    "jean lassalle": "Lassalle",
    "francois ruffin": "Ruffin",
    "teddy riner": "Riner",
    "yannick jadot": "Jadot",
    "bernard cazeneuve": "Cazeneuve",
    "karim bouamrane": "Bouamrane",
    "gerald darmanin": "Darmanin",
    "natacha polony": "Polony",
    "sarah knafo": "Knafo",
    "sandrine rousseau": "Rousseau",
    "xavier bertrand": "Bertrand",
    "francois bayrou": "Bayrou",
    "francois asselineau": "Asselineau",
    "jean luc lagarde": "Lagarde",
    "segolene royal": "Royal",
    "sebastien lecornu": "Lecornu",
    "jerome guedj": "Guedj",
    "emmanuel maurel": "Maurel",
    "sebastien bonnal": "Bonnal",
    "philippe de villiers": "Villiers",
    "michel barnier": "Barnier",
    "elisabeth borne": "Borne",
    "jean castex": "Castex",
    "yael braun pivet": "Braun-Pivet",
    "carole delga": "Delga",
    "eric ciotti": "Ciotti",
    "autres": "Candidat divers",
    "autre": "Candidat divers",
    "autres candidats": "Candidat divers",
}

INSTITUTE_ALIASES = {
    "harris interactive": "Harris",
    "toluna harris interactive": "Harris",
    "cluster 17": "Cluster17",
    "cluster17": "Cluster17",
    "ipsos bva": "Ipsos",
}


def parse_french_date_end(label: str, year: int | str) -> date | None:
    """Extrait la date de fin des libellés existants (ex. 26-27 février 2026)."""
    try:
        yr = int(year)
    except (TypeError, ValueError):
        return None

    normalized = normalize(str(label).replace("1er", "1"))
    matches = list(re.finditer(r"(\d{1,2})\s+([a-z]+)", normalized))
    for match in reversed(matches):
        day = int(match.group(1))
        month = MONTHS_BY_NAME.get(match.group(2))
        if month and 1 <= day <= 31:
            try:
                return date(yr, month, day)
            except ValueError:
                return None
    return None


def format_french_date_range(start: date, end: date) -> str:
    if start == end:
        return f"{start.day} {MONTHS_FR[start.month]} {end.year}"
    if start.year == end.year and start.month == end.month:
        return f"{start.day}-{end.day} {MONTHS_FR[end.month]} {end.year}"
    return (
        f"{start.day} {MONTHS_FR[start.month]} - "
        f"{end.day} {MONTHS_FR[end.month]} {end.year}"
    )


def normalize_score(value: str) -> str:
    raw = str(value or "").strip().replace(",", ".")
    if not raw or raw in {"—", "-"}:
        return ""
    try:
        number = Decimal(raw)
    except InvalidOperation:
        return ""
    # Le CSV du site est au format français : une virgule décimale.
    text = format(number.normalize(), "f")
    return text.replace(".", ",")


def normalize_sample(value: str) -> str:
    value = str(value or "").strip()
    return re.sub(r"\s+", "", value)


def map_institute(value: str) -> str:
    name = str(value or "").strip()
    key = normalize(name)
    if key in INSTITUTE_ALIASES:
        return INSTITUTE_ALIASES[key]
    if "harris" in key:
        return "Harris"
    if "cluster 17" in key or key == "cluster17":
        return "Cluster17"
    return name


def map_candidate(value: str, headers: list[str]) -> str:
    # Le flux source peut inclure le parti entre parenthèses.
    name = re.sub(r"\s*\([^)]*\)", "", str(value or "")).strip()
    key = normalize(name)
    aliases = {normalize(k): v for k, v in CANDIDATE_ALIASES.items()}
    if key in aliases:
        return aliases[key]

    known = {normalize(header): header for header in headers[4:]}
    if key in known:
        return known[key]

    # Si le prénom change ou manque, rapproche le nom de famille d'une colonne existante.
    surname = key.split()[-1] if key else ""
    matches = [header for norm_header, header in known.items() if norm_header == surname]
    if len(matches) == 1:
        return matches[0]

    # Un candidat inédit obtient sa propre colonne, ajoutée au CSV.
    return name


def download_source_csv() -> list[dict[str, str]]:
    request = Request(
        SOURCE_URL,
        headers={"User-Agent": "Sondages2027-GitHubAction/1.0 (CSV refresh)"},
    )
    with urlopen(request, timeout=90) as response:
        payload = response.read().decode("utf-8-sig")

    reader = csv.DictReader(io.StringIO(payload))
    required = {
        "sondage_id", "institut", "terrain_debut", "terrain_fin",
        "echantillon", "tour", "configuration", "candidat", "score",
    }
    fields = set(reader.fieldnames or [])
    missing = required - fields
    if missing:
        raise RuntimeError(
            "La structure du CSV source a changé. Colonnes manquantes : "
            + ", ".join(sorted(missing))
        )
    return list(reader)


def read_existing_csv() -> tuple[list[str], list[dict[str, str]]]:
    if not CSV_PATH.exists():
        raise FileNotFoundError(
            f"Fichier introuvable : {CSV_PATH}. Place le CSV existant à la racine du dépôt."
        )
    with CSV_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise RuntimeError("Le CSV existant ne contient pas d'en-tête.")
        headers = list(reader.fieldnames)
        rows = [
            {header: (row.get(header) or "") for header in headers}
            for row in reader
        ]
    required = ["Année", "Date", "Sondeur", "Échantillon"]
    if any(column not in headers for column in required):
        raise RuntimeError("Les quatre colonnes de base du CSV ne correspondent pas au format attendu.")
    return headers, rows


def build_source_wide_rows(source_rows: list[dict[str, str]], headers: list[str]) -> list[dict[str, str]]:
    groups: OrderedDict[tuple[str, str, str], dict] = OrderedDict()

    for source_row in source_rows:
        if str(source_row.get("tour", "")).strip() not in {"1", "1.0"}:
            continue

        try:
            start = date.fromisoformat(str(source_row["terrain_debut"]).strip())
            end = date.fromisoformat(str(source_row["terrain_fin"]).strip())
        except (TypeError, ValueError):
            continue
        if end < FIRST_SOURCE_DATE:
            continue

        poll_id = str(source_row.get("sondage_id", "")).strip()
        configuration = str(source_row.get("configuration", "")).strip()
        if not poll_id or not configuration:
            continue

        configuration_sample = str(source_row.get("echantillon_configuration", "")).strip()
        key = (poll_id, configuration, configuration_sample)
        if key not in groups:
            groups[key] = {
                "start": start,
                "end": end,
                "institute": map_institute(source_row.get("institut", "")),
                "sample": normalize_sample(source_row.get("echantillon", "")),
                "scores": {},
            }

        candidate = map_candidate(source_row.get("candidat", ""), headers)
        score = normalize_score(source_row.get("score", ""))
        if candidate and score:
            groups[key]["scores"][candidate] = score

    output: list[dict[str, str]] = []
    new_columns: list[str] = []
    for group in groups.values():
        if not group["scores"]:
            continue
        row = {header: "" for header in headers}
        row["Année"] = str(group["end"].year)
        row["Date"] = format_french_date_range(group["start"], group["end"])
        row["Sondeur"] = group["institute"]
        row["Échantillon"] = group["sample"]
        for candidate, score in group["scores"].items():
            if candidate not in row:
                if candidate not in new_columns:
                    new_columns.append(candidate)
                row[candidate] = score
            else:
                row[candidate] = score
        output.append(row)

    # Les candidats apparus depuis la création du tableau deviennent de nouvelles colonnes.
    if new_columns:
        headers.extend(new_columns)
        for row in output:
            for column in new_columns:
                row.setdefault(column, "")

    output.sort(
        key=lambda row: (
            parse_french_date_end(row.get("Date", ""), row.get("Année", "")) or date.min,
            row.get("Sondeur", ""),
        )
    )
    return output


def main() -> int:
    headers, existing_rows = read_existing_csv()
    source_rows = download_source_csv()
    updated_rows = build_source_wide_rows(source_rows, headers)

    if not updated_rows:
        raise RuntimeError(
            "Aucun sondage de premier tour exploitable n'a été reçu. "
            "Le CSV existant n'a pas été modifié."
        )

    # Le flux Sondax commence le 26 février 2026 : on garde l'historique plus ancien
    # du CSV utilisateur et on remplace la période couverte par le flux quotidien.
    historical_rows = []
    for row in existing_rows:
        try:
            year = int(row.get("Année", ""))
        except ValueError:
            historical_rows.append(row)
            continue
        if year < FIRST_SOURCE_DATE.year:
            historical_rows.append(row)
            continue
        end_date = parse_french_date_end(row.get("Date", ""), year)
        if end_date is None or end_date < FIRST_SOURCE_DATE:
            historical_rows.append(row)

    combined = historical_rows + updated_rows
    combined.sort(
        key=lambda row: (
            parse_french_date_end(row.get("Date", ""), row.get("Année", "")) or date.min,
            row.get("Sondeur", ""),
        )
    )

    with CSV_PATH.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=headers,
            extrasaction="ignore",
            quoting=csv.QUOTE_MINIMAL,
        )
        writer.writeheader()
        writer.writerows(combined)

    print(
        f"CSV actualisé : {len(historical_rows)} lignes historiques conservées, "
        f"{len(updated_rows)} configurations importées, {len(combined)} lignes au total."
    )
    print(f"Fichier écrit : {CSV_PATH}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - message visible dans les logs GitHub Actions
        print(f"ERREUR : {exc}", file=sys.stderr)
        raise
