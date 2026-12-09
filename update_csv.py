import pandas as pd
import requests
from bs4 import BeautifulSoup
import re
import io

URL = "https://fr.wikipedia.org/wiki/Liste_de_sondages_sur_l%27%C3%A9lection_pr%C3%A9sidentielle_fran%C3%A7aise_de_2027"
HEADERS = {"User-Agent": "Sondages2027Tracker/1.0 (contact@exemple.fr)"}

# Vos colonnes exactes telles qu'attendues par votre HTML
COLONNES_CIBLES = [
    "Année", "Date", "Sondeur", "Échantillon", "Mélenchon", "Arthaud", "Zemmour",
    "Roussel", "Dupont-Aignan", "Tondelier", "Retailleau", "Le Pen", "Glucksmann",
    "Philippe", "Attal", "Bardella", "Villepin", "Poutou", "Lisnard", "Wauquiez",
    "Faure", "Hollande", "Le Maire", "Lassalle", "Ruffin", "Riner", "Jadot",
    "Cazeneuve", "Bouamrane", "Darmanin", "Polony", "Knafo", "Rousseau", "Bertrand",
    "Bayrou", "Candidat de gauche hors PS / PP", "Candidat de gauche hors LFI",
    "Candidat de la gauche unie", "Candidat PS / PP", "Candidat EPR", "Candidat LR",
    "Candidat RN", "Asselineau", "Lagarde", "Royal", "Lecornu", "Guedj", "Maurel",
    "Bonnal", "Villiers", "Barnier", "Borne", "Castex", "Braun-Pivet", "Delga",
    "Ciotti", "Candidat divers"
]

# Dictionnaire de correspondance entre les en-têtes Wikipédia et vos colonnes
MAPPING_NOMS = {
    "Jean-Luc Mélenchon": "Mélenchon",
    "Nathalie Arthaud": "Arthaud",
    "Éric Zemmour": "Zemmour",
    "Fabien Roussel": "Roussel",
    "Nicolas Dupont-Aignan": "Dupont-Aignan",
    "Marine Tondelier": "Tondelier",
    "Bruno Retailleau": "Retailleau",
    "Marine Le Pen": "Le Pen",
    "Raphaël Glucksmann": "Glucksmann",
    "Édouard Philippe": "Philippe",
    "Gabriel Attal": "Attal",
    "Jordan Bardella": "Bardella",
    "Dominique de Villepin": "Villepin",
    "Philippe Poutou": "Poutou",
    "David Lisnard": "Lisnard",
    "Laurent Wauquiez": "Wauquiez",
    "Olivier Faure": "Faure",
    "François Hollande": "Hollande",
    "Bruno Le Maire": "Le Maire",
    "Jean Lassalle": "Lassalle",
    "François Ruffin": "Ruffin",
    "Teddy Riner": "Riner",
    "Yannick Jadot": "Jadot",
    "Bernard Cazeneuve": "Cazeneuve",
    "Karim Bouamrane": "Bouamrane",
    "Gérald Darmanin": "Darmanin",
    "Natacha Polony": "Polony",
    "Sarah Knafo": "Knafo",
    "Sandrine Rousseau": "Rousseau",
    "Xavier Bertrand": "Bertrand",
    "François Bayrou": "Bayrou",
    "François Asselineau": "Asselineau",
    "Christine Lagarde": "Lagarde",
    "Ségolène Royal": "Royal",
    "Sébastien Lecornu": "Lecornu",
    "Jérôme Guedj": "Guedj",
    "Emmanuel Maurel": "Maurel",
    "Philippe de Villiers": "Villiers",
    "Michel Barnier": "Barnier",
    "Élisabeth Borne": "Borne",
    "Jean Castex": "Castex",
    "Yaël Braun-Pivet": "Braun-Pivet",
    "Carole Delga": "Delga",
    "Éric Ciotti": "Ciotti",
    "Institut": "Sondeur",
    "Dates": "Date",
    "Date de réalisation": "Date"
}

def nettoyer_valeur(val):
    if pd.isna(val):
        return ""
    s = str(val).strip()
    if s in ["—", "-", "–", "N/A", ""]:
        return ""
    # Retire les références Wikipédia [1], [a], le signe % et garde la virgule décimale
    s = re.sub(r"\[.*?\]", "", s).replace("%", "").strip()
    return s

def main():
    resp = requests.get(URL, headers=HEADERS)
    resp.raise_for_status()
    
    # Extraction de tous les tableaux de la page
    tables = pd.read_html(io.StringIO(resp.text), decimal=",", thousands=" ")
    nouvelles_lignes = []

    for df in tables:
        # Aplatit les en-têtes multi-niveaux de Wikipédia
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[-1] for col in df.columns]
        
        # Nettoie les noms de colonnes (retire les notes [1], etc.)
        df.columns = [re.sub(r"\[.*?\]", "", str(c)).strip() for c in df.columns]
        df = df.rename(columns=MAPPING_NOMS)

        # On ne garde que les tableaux qui contiennent des sondages de 1er tour (présence de Sondeur et Le Pen ou Bardella)
        if "Sondeur" not in df.columns or ("Le Pen" not in df.columns and "Bardella" not in df.columns):
            continue

        for _, row in df.iterrows():
            sondeur = nettoyer_valeur(row.get("Sondeur", ""))
            date_str = nettoyer_valeur(row.get("Date", ""))
            if not sondeur or not date_str or "Sondeur" in sondeur:
                continue

            # Déduction de l'année depuis la colonne Date (ex: "2-3 décembre 2026" -> "2026")
            match_annee = re.search(r"\b(202[3-7])\b", date_str)
            annee = match_annee.group(1) if match_annee else ""
            if not annee:
                continue

            ligne_formatee = {col: "" for col in COLONNES_CIBLES}
            ligne_formatee["Année"] = annee
            ligne_formatee["Date"] = date_str
            ligne_formatee["Sondeur"] = sondeur
            ligne_formatee["Échantillon"] = nettoyer_valeur(row.get("Échantillon", ""))

            for col in COLONNES_CIBLES[4:]:
                if col in df.columns:
                    ligne_formatee[col] = nettoyer_valeur(row[col])

            nouvelles_lignes.append(ligne_formatee)

    if nouvelles_lignes:
        df_final = pd.DataFrame(nouvelles_lignes, columns=COLONNES_CIBLES)
        # Supprime d'éventuels doublons exacts
        df_final = df_final.drop_duplicates()
        df_final.to_csv("sondages_1er_tour_2027.csv", index=False, encoding="utf-8")
        print(f"Mise à jour réussie : {len(df_final)} lignes enregistrées.")

if __name__ == "__main__":
    main()
