"""
app.py — Interface Streamlit « Panier du Dirham ».

Lancement : streamlit run app.py

Source de données UNIQUE : le fichier Excel « Cours_de_change.xlsx », onglet « Cours FX »
(colonnes : Date, EURMAD, USDMAD, EURUSD). Il suffit de le déposer dans la barre latérale
chaque jour : l'historique est entièrement remplacé par son contenu et tous les calculs
sont refaits automatiquement.

Les calculs financiers restent dans src/calculations.py ; les graphiques d'origine dans src/charts.py.
"""

from __future__ import annotations

import io
import logging
import re
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# Permet d'importer le dossier src/ quel que soit le dossier de lancement
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src import calculations as calc  # noqa: E402
from src import charts  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")

st.set_page_config(page_title="Panier du Dirham", page_icon="🏦", layout="wide")

st.title("🏦 PANIER DU DIRHAM")
st.caption("Analyse, calcul et suivi des cours théoriques USD/MAD et EUR/MAD "
           "à partir du panier de devises du Dirham.")

SHEET_NAME = "Cours FX"

# Colonnes du fichier Excel -> colonnes internes utilisées par src/calculations.py
COLUMN_MAP = {
    "DATE": "Date",
    "EURMAD": "EUR_MAD_BAM",
    "USDMAD": "USD_MAD_BAM",
    "EURUSD": "EUR_USD",
}


# ---------------------------------------------------------------------------
# Lecture du fichier Excel
# ---------------------------------------------------------------------------
def _normalize(name: object) -> str:
    """'EUR/MAD', 'eur_mad', 'EUR MAD' -> 'EURMAD'."""
    return re.sub(r"[^A-Z]", "", str(name).upper())


@st.cache_data(show_spinner=False)
def load_fx_file(content: bytes) -> tuple[pd.DataFrame, dict]:
    """
    Lit l'onglet « Cours FX » et renvoie (historique, infos de contrôle).

    L'historique est trié par date croissante, sans doublon de date, avec les colonnes
    Date, EUR_MAD_BAM, USD_MAD_BAM, EUR_USD.
    """
    xls = pd.ExcelFile(io.BytesIO(content))
    sheet = next((s for s in xls.sheet_names if s.strip().lower() == SHEET_NAME.lower()), None)
    if sheet is None:
        raise ValueError(f"Onglet « {SHEET_NAME} » introuvable (onglets présents : "
                         f"{', '.join(xls.sheet_names)}).")

    raw = pd.read_excel(xls, sheet_name=sheet)
    raw = raw.loc[:, [c for c in raw.columns if not str(c).startswith("Unnamed")]]
    raw.columns = [_normalize(c) for c in raw.columns]

    missing = [c for c in COLUMN_MAP if c not in raw.columns]
    if missing:
        raise ValueError("Colonnes manquantes dans l'onglet « Cours FX » : "
                         + ", ".join(missing) + ". Attendu : Date, EURMAD, USDMAD, EURUSD.")

    df = raw[list(COLUMN_MAP)].rename(columns=COLUMN_MAP)
    n_brut = len(df)

    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    for col in ("EUR_MAD_BAM", "USD_MAD_BAM", "EUR_USD"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["Date"])
    n_doublons = int(df["Date"].duplicated().sum())
    df = df.drop_duplicates(subset="Date", keep="first")
    df = df.sort_values("Date").reset_index(drop=True)

    if df.empty:
        raise ValueError("Aucune ligne exploitable dans l'onglet « Cours FX ».")

    infos = {
        "lignes_lues": n_brut,
        "lignes_utilisees": len(df),
        "doublons_ignores": n_doublons,
        "manquants": {
            "EUR/MAD": df.loc[df["EUR_MAD_BAM"].isna(), "Date"].tolist(),
            "USD/MAD": df.loc[df["USD_MAD_BAM"].isna(), "Date"].tolist(),
            "EUR/USD": df.loc[df["EUR_USD"].isna(), "Date"].tolist(),
        },
    }
    return df, infos


# ---------------------------------------------------------------------------
# Fonctions utilitaires : formats, exports et données
# ---------------------------------------------------------------------------
def fmt_date(ts) -> str:
    """Affiche une date au format français JJ/MM/AAAA."""
    return pd.Timestamp(ts).strftime("%d/%m/%Y") if pd.notna(ts) else "—"


def last_valid(df: pd.DataFrame, col: str):
    """Renvoie (date, valeur) de la dernière observation non vide d'une colonne."""
    s = df[["Date", col]].dropna()
    if s.empty:
        return None, None
    return s["Date"].iloc[-1], s[col].iloc[-1]


def export_csv_bytes(df: pd.DataFrame) -> bytes:
    """CSV (UTF-8 avec BOM pour une ouverture directe dans Excel)."""
    return df.to_csv(index=False).encode("utf-8-sig")


def export_excel_bytes(sheets: dict[str, pd.DataFrame]) -> bytes:
    """Classeur Excel avec une feuille par DataFrame."""
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name[:31], index=False)
    return buffer.getvalue()


def build_spread_table(results: pd.DataFrame, history: pd.DataFrame, cur: str) -> pd.DataFrame:
    """
    Tableau du spread de liquidité pour une devise (cur = "USD" ou "EUR").

    - Cours central           = cours théorique calculé (colonne <cur>_MAD_calcule)
    - Cours de référence      = cours du fichier Excel à la même date (colonne <cur>_MAD_BAM)
    - Spread de liquidité     = cours de référence − cours central
    - Spread de liquidité (%) = spread / cours central × 100
    Seules les dates disposant des deux cours sont conservées (tri chronologique).
    """
    central = results[["Date_calcul", f"{cur}_MAD_calcule"]].rename(
        columns={"Date_calcul": "Date", f"{cur}_MAD_calcule": "Cours central"})
    reference = history[["Date", f"{cur}_MAD_BAM"]].rename(
        columns={f"{cur}_MAD_BAM": "Cours de référence"})

    table = central.merge(reference, on="Date", how="inner").dropna()
    table["Spread de liquidité"] = table["Cours de référence"] - table["Cours central"]
    table["Spread de liquidité (%)"] = table["Spread de liquidité"] / table["Cours central"] * 100
    return table.sort_values("Date").reset_index(drop=True)


def build_eurusd_variation(history: pd.DataFrame) -> pd.DataFrame:
    """
    Variation journalière du cours EUR/USD : (cours_t − cours_t-1) / cours_t-1.
    Calculée sur tout l'historique (avant filtrage de période) pour ne pas perdre
    la première observation de la période sélectionnée.
    """
    s = history[["Date", "EUR_USD"]].dropna().sort_values("Date").reset_index(drop=True)
    s["Variation"] = (s["EUR_USD"] - s["EUR_USD"].shift(1)) / s["EUR_USD"].shift(1)
    return s.dropna(subset=["Variation"]).reset_index(drop=True)


def filter_period(df: pd.DataFrame, col: str, start, end) -> pd.DataFrame:
    """Restreint un DataFrame à la période choisie (si une période est définie)."""
    if start is None or end is None:
        return df
    return df[df[col].between(start, end)]


# ---------------------------------------------------------------------------
# Fonctions utilitaires : graphiques et affichage
# ---------------------------------------------------------------------------
def _base_figure(title: str, yaxis_title: str, yaxis_format: str | None = None) -> go.Figure:
    fig = go.Figure()
    fig.update_layout(template="plotly_white", title=title, height=380, hovermode="x unified",
                      xaxis_title="Date", yaxis_title=yaxis_title, yaxis_tickformat=yaxis_format)
    return fig


def fig_eurusd_level(df: pd.DataFrame) -> go.Figure:
    """Évolution du cours EUR/USD (niveau)."""
    fig = _base_figure("Évolution du cours EUR/USD", "EUR/USD")
    fig.add_trace(go.Scatter(x=df["Date"], y=df["EUR_USD"], mode="lines", name="EUR/USD"))
    return fig


def fig_spread_pct(table: pd.DataFrame, label: str) -> go.Figure:
    """Évolution du spread de liquidité en % (cours de référence − cours central)."""
    fig = _base_figure(f"Évolution du spread de liquidité {label} (%)", "Spread de liquidité (%)")
    fig.add_trace(go.Scatter(x=table["Date"], y=table["Spread de liquidité (%)"],
                             mode="lines+markers", name=f"Spread {label}"))
    fig.add_hline(y=0, line_dash="dash", line_color="grey")
    return fig


def fig_eurusd_variation(df: pd.DataFrame) -> go.Figure:
    """Évolution de la variation journalière EUR/USD : (cours_t − cours_t-1) / cours_t-1."""
    fig = _base_figure("Évolution du spread EUR/USD : (cours t − cours t-1) / cours t-1",
                       "Variation", ".2%")
    fig.add_trace(go.Scatter(x=df["Date"], y=df["Variation"], mode="lines+markers", name="EUR/USD"))
    fig.add_hline(y=0, line_dash="dash", line_color="grey")
    return fig


def show_spread_table(table: pd.DataFrame, label: str, filename: str) -> None:
    """Affiche un tableau de spread de liquidité (plus récent en premier) et son export."""
    st.markdown(f"**{label}**")
    if table.empty:
        st.warning(f"Aucune date ne dispose à la fois d'un cours central et d'un cours de référence ({label}).")
        return

    display = table.sort_values("Date", ascending=False).copy()
    display["Date"] = display["Date"].dt.strftime("%d/%m/%Y")
    st.dataframe(
        display.style.format({
            "Cours central": "{:.4f}",
            "Cours de référence": "{:.4f}",
            "Spread de liquidité": "{:+.4f}",
            "Spread de liquidité (%)": "{:+.3f} %",
        }),
        hide_index=True,
    )
    st.download_button(f"⬇️ {label} (CSV)", export_csv_bytes(table),
                       file_name=filename, mime="text/csv", key=f"dl_{filename}")


# ---------------------------------------------------------------------------
# Barre latérale : import du fichier Excel
# ---------------------------------------------------------------------------
history: pd.DataFrame | None = None
infos: dict = {}

with st.sidebar:
    st.header("📂 Données")
    upload = st.file_uploader(
        "Importer le fichier Excel des cours (.xlsx)", type=["xlsx"],
        help="Fichier « Cours_de_change.xlsx », onglet « Cours FX » "
             "(colonnes : Date, EURMAD, USDMAD, EURUSD). "
             "À redéposer à chaque actualisation : il remplace l'historique précédent.")

    if upload is not None:
        try:
            history, infos = load_fx_file(upload.getvalue())
        except Exception as exc:  # message explicite plutôt qu'une page d'erreur brute
            st.error(f"Lecture impossible : {exc}")

    if history is not None:
        st.metric("Dernière date du fichier", fmt_date(history["Date"].max()))
        st.caption(f"{infos['lignes_utilisees']} date(s) chargée(s) · "
                   f"du {fmt_date(history['Date'].min())} au {fmt_date(history['Date'].max())}")

    st.divider()
    st.header("⚖️ Pondérations")
    w_usd_pct = st.slider("Poids USD (%)", min_value=0, max_value=100, value=40, step=1)
    w_eur_pct = 100 - w_usd_pct
    col_a, col_b = st.columns(2)
    col_a.metric("Poids USD", f"{w_usd_pct} %")
    col_b.metric("Poids EUR", f"{w_eur_pct} %")

    st.divider()
    st.header("🔎 Filtres")
    devise = st.selectbox("Devise", ["USD/MAD", "EUR/MAD", "Les deux"], index=2)

if history is None or history.empty:
    st.info("Importez le fichier Excel des cours (onglet « Cours FX ») dans la barre latérale "
            "pour lancer les calculs.")
    st.stop()

# Avertissements de qualité des données (valeurs manquantes, doublons)
for label, dates in infos["manquants"].items():
    if dates:
        st.warning(f"{len(dates)} date(s) sans cours {label} dans le fichier "
                   f"(ex. {fmt_date(dates[-1])}). Ces dates sont ignorées pour les calculs qui en dépendent.")
if infos["doublons_ignores"]:
    st.warning(f"{infos['doublons_ignores']} date(s) en doublon ignorée(s) (première occurrence conservée).")

# ---------------------------------------------------------------------------
# Calculs (recalculés à chaque changement de fichier ou de pondération)
# ---------------------------------------------------------------------------
results_all = calc.compute_theoretical(history, w_usd_pct)

with st.sidebar:
    if not results_all.empty:
        d_min = results_all["Date_calcul"].min().date()
        d_max = results_all["Date_calcul"].max().date()
        date_range = st.date_input("Période", value=(d_min, d_max), min_value=d_min, max_value=d_max)
    else:
        date_range = None

if date_range and isinstance(date_range, tuple) and len(date_range) == 2:
    start, end = pd.Timestamp(date_range[0]), pd.Timestamp(date_range[1])
    results = results_all[results_all["Date_calcul"].between(start, end)]
else:
    start, end = None, None
    results = results_all

# Données dérivées utilisées par les onglets 2 et 3
history_period = filter_period(history, "Date", start, end)
eurusd_level = history_period[["Date", "EUR_USD"]].dropna()
eurusd_var = filter_period(build_eurusd_variation(history), "Date", start, end)

spread_eur = build_spread_table(results, history, "EUR")
spread_usd = build_spread_table(results, history, "USD")

# ---------------------------------------------------------------------------
# Onglets
# ---------------------------------------------------------------------------
tab1, tab2, tab3, tab4 = st.tabs([
    "📊 Vue d'ensemble",
    "📈 Évolution des cours",
    "📉 Analyse des spread de liquidité",
    "🗂️ Données historiques",
])

# --- Onglet 1 : vue d'ensemble ----------------------------------------------
with tab1:
    st.subheader("Derniers cours")
    d_usd, v_usd = last_valid(history, "USD_MAD_BAM")
    d_eur, v_eur = last_valid(history, "EUR_MAD_BAM")
    d_fx, v_fx = last_valid(history, "EUR_USD")

    c1, c2, c3 = st.columns(3)
    c1.metric(f"USD/MAD ({fmt_date(d_usd)})", f"{v_usd:.4f}" if v_usd is not None else "—")
    c2.metric(f"EUR/MAD ({fmt_date(d_eur)})", f"{v_eur:.4f}" if v_eur is not None else "—")
    c3.metric(f"EUR/USD ({fmt_date(d_fx)})", f"{v_fx:.4f}" if v_fx is not None else "—")

    st.subheader("Cours théoriques et écarts")
    if results.empty:
        st.warning("Pas assez de données pour calculer un cours théorique sur cette période.")
    else:
        last = results.iloc[-1]
        c4, c5, c6, c7 = st.columns(4)
        c4.metric(f"USD/MAD théorique ({fmt_date(last['Date_calcul'])})", f"{last['USD_MAD_calcule']:.4f}")
        c5.metric(f"EUR/MAD théorique ({fmt_date(last['Date_calcul'])})", f"{last['EUR_MAD_calcule']:.4f}")
        real_rows = results.dropna(subset=["Ecart_USD_MAD"])
        if not real_rows.empty:
            lr = real_rows.iloc[-1]
            c6.metric(f"Dernier écart USD/MAD ({fmt_date(lr['Date_calcul'])})",
                      f"{lr['Ecart_USD_MAD']:+.4f}", f"{lr['Ecart_USD_MAD_pct']:+.3f} %")
            c7.metric(f"Dernier écart EUR/MAD ({fmt_date(lr['Date_calcul'])})",
                      f"{lr['Ecart_EUR_MAD']:+.4f}", f"{lr['Ecart_EUR_MAD_pct']:+.3f} %")

    # Estimation du jour courant, séparée des données réelles
    est = calc.pending_estimate(history, w_usd_pct, pd.Timestamp.today())
    if est:
        st.info(
            f"**Estimation du {fmt_date(est['Date_calcul'])} — {est['statut']}** · "
            f"USD/MAD ≈ {est['USD_MAD_calcule']:.4f} · EUR/MAD ≈ {est['EUR_MAD_calcule']:.4f} "
            f"(calculée à partir du {fmt_date(est['Date_input'])})."
        )

    st.subheader("Pondérations utilisées")
    st.write(f"USD **{w_usd_pct} %** · EUR **{w_eur_pct} %**")

# --- Onglet 2 : évolution des cours -----------------------------------------
with tab2:
    if results.empty:
        st.warning("Aucune donnée à afficher.")
    else:
        if devise in ("USD/MAD", "Les deux"):
            st.plotly_chart(charts.fig_level(results, "USD"), config=charts.PLOT_CONFIG)
        if devise in ("EUR/MAD", "Les deux"):
            st.plotly_chart(charts.fig_level(results, "EUR"), config=charts.PLOT_CONFIG)
        if devise == "Les deux":
            st.plotly_chart(charts.fig_comparison(results), config=charts.PLOT_CONFIG)

    if eurusd_level.empty:
        st.warning("Aucune donnée EUR/USD à afficher sur cette période.")
    else:
        st.plotly_chart(fig_eurusd_level(eurusd_level), config=charts.PLOT_CONFIG)

# --- Onglet 3 : analyse des spread de liquidité -----------------------------
with tab3:
    if results.empty:
        st.warning("Aucune donnée à afficher.")
    else:
        st.plotly_chart(charts.fig_abs_errors(results), config=charts.PLOT_CONFIG)
        st.plotly_chart(charts.fig_pct_errors(results), config=charts.PLOT_CONFIG)

    st.subheader("Évolution des spreads de liquidité")
    st.caption("EUR/MAD et USD/MAD : (cours de référence − cours central) / cours central × 100. "
               "EUR/USD : (cours t − cours t-1) / cours t-1.")

    if spread_eur.empty:
        st.warning("Aucun spread de liquidité EUR/MAD à afficher.")
    else:
        st.plotly_chart(fig_spread_pct(spread_eur, "EUR/MAD"), config=charts.PLOT_CONFIG)

    if spread_usd.empty:
        st.warning("Aucun spread de liquidité USD/MAD à afficher.")
    else:
        st.plotly_chart(fig_spread_pct(spread_usd, "USD/MAD"), config=charts.PLOT_CONFIG)

    if eurusd_var.empty:
        st.warning("Pas assez de données EUR/USD pour calculer la variation sur cette période.")
    else:
        st.plotly_chart(fig_eurusd_variation(eurusd_var), config=charts.PLOT_CONFIG)

    st.subheader("Tableaux des spreads de liquidité")
    st.caption("Cours central = cours théorique calculé · "
               "Spread de liquidité = cours de référence − cours central.")
    if devise in ("EUR/MAD", "Les deux"):
        show_spread_table(spread_eur, "EUR/MAD", "spread_liquidite_eur_mad.csv")
    if devise in ("USD/MAD", "Les deux"):
        show_spread_table(spread_usd, "USD/MAD", "spread_liquidite_usd_mad.csv")

# --- Onglet 4 : données historiques -----------------------------------------
with tab4:
    st.subheader("Historique des données (fichier importé)")
    st.dataframe(history.sort_values("Date", ascending=False), hide_index=True)
    st.subheader("Résultats calculés (avec les inputs utilisés)")
    st.dataframe(results, hide_index=True)
    st.caption("Les exports contiennent les dates et valeurs non arrondies.")
    d1, d2, d3 = st.columns(3)
    d1.download_button("⬇️ Historique (CSV)", export_csv_bytes(history),
                       file_name="historique_reel.csv", mime="text/csv")
    d2.download_button("⬇️ Calculs (CSV)", export_csv_bytes(results),
                       file_name="resultats_calcules.csv", mime="text/csv")
    d3.download_button("⬇️ Tout (Excel)",
                       export_excel_bytes({
                           "Reel": history,
                           "Calculs": results,
                           "Spread EUR_MAD": spread_eur,
                           "Spread USD_MAD": spread_usd,
                           "Variation EUR_USD": build_eurusd_variation(history),
                       }),
                       file_name="panier_dirham_export.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
