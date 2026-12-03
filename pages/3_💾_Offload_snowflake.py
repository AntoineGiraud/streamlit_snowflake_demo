import streamlit as st
import polars as pl
import os

from snow_tables import get_tables, qualified, split_full_name

st.set_page_config(page_title="Export .parquet table ❄️", page_icon="💾")
st.title("💾 Export .parquet table ❄️")


conn = st.connection("snowflake")
session = conn.session()

os.makedirs("offload", exist_ok=True)


def snow_offload_stage_interne(session, db: str, schema: str, table: str) -> str:
    export_sql = """
COPY INTO @~/offload/{db}_{schema}_{table}.parquet
FROM {qualified_name}
FILE_FORMAT = (TYPE = PARQUET COMPRESSION = SNAPPY)
SINGLE = TRUE
OVERWRITE = TRUE;
    """.format(db=db, schema=schema, table=table, qualified_name=qualified(db, schema, table))

    expander_snowcli = st.expander("Alternative: Offload stage interne + snowcli")
    with expander_snowcli:
        st.code(export_sql.strip(), language="sql")
        st.code(
            f"snow storage cp @~/offload/{db}_{schema}_{table}.parquet file://./offload/{db}_{schema}_{table}.parquet",
            language="bash",
        )

    # session.sql(export_sql).collect()
    return f"{db}_{schema}_{table}.parquet"


def stream_table_to_parquet(conn, full_table_name: str, parquet_path: str):
    cursor = conn.cursor()
    cursor.execute(f"SELECT * FROM {full_table_name}")

    batches = cursor.fetch_arrow_batches()

    df = None
    for batch in batches:
        pl_batch = pl.from_arrow(batch)
        if df is None:
            df = pl_batch
        else:
            df.vstack(pl_batch, in_place=True)

    df.write_parquet(parquet_path)

    return df


with st.spinner("⏳ récupération des tables"):
    sf_tables = get_tables(conn)

    expander = st.expander(f"Liste des {len(sf_tables)} tables")
    with expander:
        st.dataframe(sf_tables)

    # Sélecteur de table (DB.SCHEMA.TABLE, toutes les bases du compte)
    selected_table = st.selectbox("📋 Sélectionnez une table à exporter", sf_tables["FULL_NAME"].to_list())

    # Bouton d'export
    if st.button("💾 Préparer le .parquet"):
        db, schema, table = split_full_name(selected_table)
        parquet_name = f"{db}_{schema}_{table}.parquet"

        with st.spinner(f"📦 Export de `{selected_table}` en cours..."):
            parquet_path = f"offload/{parquet_name}"
            stream_table_to_parquet(conn, qualified(db, schema, table), parquet_path)

            # slow j'ai peur #pasDeStream
            # pl_df = pl.from_pandas(session.sql(query).to_pandas())
            # pl_df.write_parquet(parquet_path)

            st.success(f"✅ Export terminé : `{parquet_path}`")

            snow_offload_stage_interne(session, db, schema, table)

        with open(parquet_path, "rb") as f:
            st.download_button(
                label="📥 Télécharger le fichier .parquet",
                data=f,
                file_name=os.path.basename(parquet_path),
                mime="application/octet-stream",
            )
