import streamlit as st
import polars as pl
import plotly.express as px

from snow_tables import get_tables

st.set_page_config(page_title="Démos avec Snowflake", page_icon="🧰", layout="wide")
st.title("🧰 Démos avec Snowflake")

conn = st.connection("snowflake")

df = get_tables(conn)


def human_size_format(bytes: int) -> str:
    size_mb = bytes / (1024**2)
    return f"{size_mb:.1f} MB" if size_mb < 1024 else f"{size_mb / 1024:.1f} GB"


def human_nb_format(num: int) -> str:
    if num >= 1_000_000_000:
        return f"{num / 1_000_000_000:.1f}B"
    elif num >= 1_000_000:
        return f"{num / 1_000_000:.1f}M"
    elif num >= 1_000:
        return f"{num / 1_000:.1f}k"
    else:
        return str(num)


# ------ KPI / Big ass numbers ------
col1, col2, col3, col4, col5 = st.columns(5)
col1.metric("Tables + Vues", df.height)
col2.metric("Vues", df.filter(pl.col("TABLE_TYPE") == "VIEW").height)
col3.metric("Bases", df["TABLE_CATALOG"].n_unique())
col4.metric("Total Rows", human_nb_format(int(df["ROW_COUNT"].sum())))
col5.metric("Total Size", human_size_format(int(df["BYTES"].sum())))

# ------ df des tables ------
expander = st.expander(f"See {df.height} Snowflake tables")
with expander:
    st.dataframe(df)

# ------ Graphiques ------
col1, col2 = st.columns(2)

with col1:
    # --- Graph par schéma
    df_schema = (
        df.group_by(["TABLE_CATALOG", "TABLE_SCHEMA"])
        .agg([pl.len().alias("nb_tables"), pl.sum("ROW_COUNT").alias("rows"), pl.sum("BYTES").alias("bytes")])
        # un schéma peut exister dans plusieurs bases (BRONZE partout) : libellé qualifié par la base
        .with_columns((pl.col("TABLE_CATALOG") + "." + pl.col("TABLE_SCHEMA")).alias("DB_SCHEMA"))
        .sort("nb_tables", descending=False)
        .to_pandas()
    )

    fig_schema = px.bar(
        df_schema,
        x="nb_tables",
        y="DB_SCHEMA",
        hover_data={"rows": ":,d", "bytes": ":,d"},
        title="Nb tables par schéma",
        orientation="h",
    )
    fig_schema.update_traces(
        text=df_schema["nb_tables"],  # format avec séparateur
        textposition="outside",  # place le texte à l'extrémité
    )
    fig_schema.update_layout(
        xaxis_title=None,
        yaxis_title=None,
        xaxis_tickformat="~s",  # format abrégé (1k, 1M…)
    )
    col1.plotly_chart(fig_schema, use_container_width=True)

with col2:
    tables_pd = df.filter(pl.col("ROW_COUNT").is_not_null()).sort("ROW_COUNT", descending=True).head(30).to_pandas()

    # --- Graph par table (nb lignes)
    fig_tables = px.bar(
        tables_pd,
        x="ROW_COUNT",
        y="FULL_NAME",  # le seul identifiant unique une fois multi-bases
        hover_data={"BYTES": ":,d"},
        title="Top 30 tables par nombre de lignes",
        orientation="h",
    )
    fig_tables.update_layout(
        xaxis_title=None,
        yaxis_title=None,
        xaxis_tickformat="~s",  # format abrégé (k, M…)
        yaxis=dict(categoryorder="total ascending"),  # force l’ordre
    )
    col2.plotly_chart(fig_tables, use_container_width=True)
