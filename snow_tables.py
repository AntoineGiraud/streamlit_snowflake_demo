"""Catalogue des tables et vues du compte Snowflake, toutes bases confondues."""

import polars as pl
import streamlit as st

# `information_schema.tables` sans préfixe reste borné à la DB du contexte de session ; SHOW OBJECTS couvre le
# compte entier en temps réel et son `kind` vaut TABLE **ou** VIEW (SHOW TABLES ne renvoie jamais VIEW).
# Les colonnes d'un SHOW sont en minuscules : d'où les identificateurs entre guillemets doubles.
# Plafond : 10 000 lignes (au-delà, ajouter LIMIT ou passer par SNOWFLAKE.ACCOUNT_USAGE.TABLES).
TABLES_QUERY = """-- liste des tables & vues du compte
SHOW OBJECTS IN ACCOUNT
->> SELECT "database_name" AS table_catalog,
           "schema_name"   AS table_schema,
           "name"          AS table_name,
           "kind"          AS table_type,
           "rows"          AS row_count,
           "bytes"         AS bytes,
           "created_on"    AS created,
           "owner"         AS table_owner,
           "comment"       AS comment,
           concat("database_name", '.', "schema_name", '.', "name") AS full_name
    FROM $1
    WHERE "schema_name" NOT ILIKE 'information_schema'
      AND "database_name" NOT ILIKE 'snowflake%'
    ORDER BY 1, 2, 3
"""


@st.cache_data(ttl=60 * 3)
def get_tables(_conn) -> pl.DataFrame:
    """Tables et vues accessibles au rôle courant, avec FULL_NAME et la taille en MB/GB.

    `_conn` = `st.connection("snowflake")` : le curseur DBAPI est nécessaire car `Session.sql().to_pandas()`
    annonce un schéma d'une seule colonne sur une instruction `SHOW ... ->> SELECT`.
    """
    cursor = _conn.cursor()
    try:
        cursor.execute(TABLES_QUERY)
        columns = [desc[0] for desc in cursor.description]
        rows = cursor.fetchall()
    finally:
        cursor.close()

    df = pl.DataFrame(rows, schema=columns, orient="row") if rows else pl.DataFrame(schema=columns)
    return df.with_columns(
        (pl.col("BYTES") / 1024**2).alias("BYTES_MB"),
        (pl.col("BYTES") / 1024**3).alias("BYTES_GB"),
    )


def split_full_name(full_name: str) -> tuple[str, str, str]:
    """'DB.SCHEMA.NAME' -> ('DB', 'SCHEMA', 'NAME') — maxsplit=2 car le nom peut contenir un point."""
    db, schema, name = full_name.split(".", 2)
    return db, schema, name


def qualified(db: str, schema: str, table: str) -> str:
    """Chemin complet entre guillemets doubles, quoté au cas où l'objet a un nom non pourvu en majuscules."""
    return ".".join(f'"{part}"' for part in (db, schema, table))
