"""
app.py — Interface Streamlit « Panier du Dirham ».

Lancement : streamlit run app.py

Source de données unique : le fichier Excel « Cours de change » (.xlsx), onglet « Cours FX ».
Toutes les valeurs (cours de référence, cours centraux, spreads) sont lues dans cet onglet.
"""

from __future__ import annotations

import io
import unicodedata

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

SHEET_NAME = "Cours FX"
DEVISES = ("USD/MAD", "EUR/MAD")

# Nom interne -> nom de la colonne dans l'onglet « Cours FX »
COLUMNS = {
    "Date": "Date",
    "EUR/MAD": "EURMAD",
    "USD/MAD": "USDMAD",
    "EUR/USD": "EURUSD",
    "Central USD/MAD": "Cour central USD/MAD",
    "Central EUR/MAD": "Cour central EUR/MAD",
    "Spread USD/MAD": "Spread de liquidite USD/MAD",
    "Spread EUR/MAD": "Spread de liquidité EUR/MAD",
}

COLORS = {"USD/MAD": "#1f77b4", "EUR/MAD": "#d62728", "EUR/USD": "#2ca02c", "Central": "#ff7f0e"}


# ---------------------------------------------------------------------------
# Lecture du fichier Excel
# ---------------------------------------------------------------------------
def normalize(name: object) -> str:
    """Ignore les accents, espaces, « / », la casse et la variante Cour / Cours."""
    text = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    return "".join(c for c in text.upper() if c.isalpha()).replace("COURSCENTRAL", "COURCENTRAL")


@st.cache_data(show_spinner=False)
def load_data(content: bytes) -> pd.DataFrame:
    """Lit l'onglet « Cours FX » et renvoie les données triées par date croissante."""
    with pd.ExcelFile(io.BytesIO(content), engine="openpyxl") as xls:
        sheet = next((s for s in xls.sheet_names if s.strip().lower() == SHEET_NAME.lower()), None)
        if sheet is None:
            raise ValueError(f"Onglet « {SHEET_NAME} » introuvable.")
        raw = pd.read_excel(xls, sheet_name=sheet)

    found = {normalize(c): c for c in raw.columns}
    missing = [excel for excel in COLUMNS.values() if normalize(excel) not in found]
    if missing:
        raise ValueError("Colonnes manquantes : " + ", ".join(missing))

    df = pd.DataFrame({name: raw[found[normalize(excel)]] for name, excel in COLUMNS.items()})
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    for col in df.columns.drop("Date"):
        df[col] = pd.to_numeric(df[col], errors="coerce")  # #N/A, texte -> vide

    df = df.dropna(subset=["Date"]).drop_duplicates("Date").sort_values("Date")
    if df.empty or df[["USD/MAD", "EUR/MAD"]].isna().all().all():
        raise ValueError("Aucune valeur exploitable. Ouvrez le fichier dans Excel, "
                         "enregistrez-le (pour calculer les formules) puis réimportez-le.")
    return df.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Graphiques et tableaux
# ---------------------------------------------------------------------------
def line_chart(df: pd.DataFrame, series: list[tuple[str, str, str]], title: str,
               y_title: str, y_format: str = ".4f") -> go.Figure:
    """Courbes à partir d'une liste de (colonne, légende, couleur)."""
    fig = go.Figure()
    for col, label, color in series:
        fig.add_trace(go.Scatter(x=df["Date"], y=df[col], mode="lines", name=label,
                                 line={"color": color, "width": 2}))
    fig.update_layout(title=title, template="plotly_white", height=420, hovermode="x unified",
                      xaxis_title="Date", yaxis_title=y_title, yaxis_tickformat=y_format,
                      legend={"orientation": "h", "y": -0.25})
    return fig


def spread_table(df: pd.DataFrame, devise: str) -> pd.DataFrame:
    """Tableau : date, cours de référence, cours central et spread d'une devise."""
    table = df[["Date", devise, f"Central {devise}", f"Spread {devise}"]].dropna()
    table.columns = ["Date", "Cours de référence", "Cours central", "Spread de liquidité"]
    return table.sort_values("Date", ascending=False)


def show_table(table: pd.DataFrame, devise: str) -> None:
    st.markdown(f"**{devise}**")
    st.dataframe(
        table.style.format({
            "Date": "{:%d/%m/%Y}",
            "Cours de référence": "{:.4f}",
            "Cours central": "{:.4f}",
            "Spread de liquidité": "{:+.3%}",
        }),
        hide_index=True,
    )


def to_excel(sheets: dict[str, pd.DataFrame]) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------
def main() -> None:
    st.set_page_config(page_title="Panier du Dirham", page_icon="🏦", layout="wide")
    st.title("🏦 PANIER DU DIRHAM")
    st.caption("Suivi des cours USD/MAD, EUR/MAD, EUR/USD et des spreads de liquidité.")

    with st.sidebar:
        st.header("📂 Données")
        upload = st.file_uploader("Importer le fichier « Cours de change » (.xlsx)", type=["xlsx"])

    if upload is None:
        st.info("Importez le fichier « Cours de change » dans la barre latérale.")
        st.stop()

    try:
        data = load_data(upload.getvalue())
    except Exception as exc:
        st.error(f"Lecture impossible : {exc}")
        st.stop()

    with st.sidebar:
        st.metric("Dernière date du fichier", f"{data['Date'].max():%d/%m/%Y}")
        d_min, d_max = data["Date"].min().date(), data["Date"].max().date()
        # La clé dépend des dates : la période se réinitialise avec un nouveau fichier
        period = st.date_input("Période", value=(d_min, d_max), min_value=d_min,
                               max_value=d_max, key=f"period_{d_min}_{d_max}")

    df = data
    if len(period) == 2:
        df = data[data["Date"].between(pd.Timestamp(period[0]), pd.Timestamp(period[1]))]
    if df.empty:
        st.warning("Aucune donnée sur cette période.")
        st.stop()

    tab1, tab2, tab3 = st.tabs([
        "📊 Vue d'ensemble",
        "📉 Analyse des spreads de liquidité",
        "🗂️ Données historiques",
    ])

    # --- Onglet 1 : évolution des cours ------------------------------------
    with tab1:
        for column, devise in zip(st.columns(3), ("USD/MAD", "EUR/MAD", "EUR/USD")):
            values = df[["Date", devise]].dropna()
            if not values.empty:
                last = values.iloc[-1]
                column.metric(f"{devise} ({last['Date']:%d/%m/%Y})", f"{last[devise]:.4f}")

        st.plotly_chart(line_chart(
            df, [(d, d, COLORS[d]) for d in DEVISES],
            "Évolution des cours USD/MAD et EUR/MAD", "Cours (MAD)"))
        st.plotly_chart(line_chart(
            df, [("EUR/USD", "EUR/USD", COLORS["EUR/USD"])],
            "Évolution du cours EUR/USD", "EUR/USD"))

    # --- Onglet 2 : spreads de liquidité -----------------------------------
    with tab2:
        st.subheader("Cours de référence et cours central")
        for devise in DEVISES:
            st.plotly_chart(line_chart(
                df,
                [(devise, f"Cours de référence {devise}", COLORS[devise]),
                 (f"Central {devise}", f"Cours central {devise}", COLORS["Central"])],
                f"{devise} : cours de référence et cours central", "Cours (MAD)"))

        st.subheader("Spreads de liquidité")
        for devise in DEVISES:
            fig = line_chart(
                df, [(f"Spread {devise}", f"Spread {devise}", COLORS[devise])],
                f"Spread de liquidité {devise}", "Spread (%)", ".2%")
            fig.add_hline(y=0, line_dash="dash", line_color="grey")
            st.plotly_chart(fig)

        st.subheader("Tableaux des spreads de liquidité")
        tables = {devise: spread_table(df, devise) for devise in DEVISES}
        for column, devise in zip(st.columns(2), DEVISES):
            with column:
                show_table(tables[devise], devise)

        st.download_button(
            "⬇️ Télécharger les tableaux (Excel)",
            to_excel({f"Spread {d.replace('/', '_')}": t for d, t in tables.items()}),
            file_name="spreads_liquidite.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    # --- Onglet 3 : données importées --------------------------------------
    with tab3:
        st.subheader("Données lues dans l'onglet « Cours FX »")
        history = df.sort_values("Date", ascending=False)
        formats = {c: "{:.4f}" for c in history.columns}
        formats.update({"Date": "{:%d/%m/%Y}",
                        "Spread USD/MAD": "{:+.3%}", "Spread EUR/MAD": "{:+.3%}"})
        st.dataframe(history.style.format(formats, na_rep="—"), hide_index=True)


if __name__ == "__main__":
    main()
