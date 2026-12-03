import polars as pl
import snowflake.connector
import toml

from snow_tables import TABLES_QUERY

# Load Snowflake connection details from snow.toml
config = toml.load(".streamlit/secrets.toml")["connections"]["snowflake"]

# Establish Snowflake connection
conn = snowflake.connector.connect(
    account=config["account"],
    warehouse=config["warehouse"],
    database=config["database"],
    schema=config["schema"],
    user=config["user"],
    **{"password": config["password"]} if "password" in config else {"private_key_file": config["private_key_file"]},
    **({"role": config["role"]} if "role" in config else {}),
)
session = conn.cursor()

# Tables & vues de TOUTES les bases du compte (information_schema reste borné à la DB du contexte)
session.execute(TABLES_QUERY)

# Récupérer les noms de colonnes automatiquement
columns = [desc[0] for desc in session.description]
rows = session.fetchall()

# Créer le DataFrame Polars
df = pl.DataFrame(rows, schema=columns, orient="row")
print(f"{df=}")

# Close the cursor and connection
session.close()
conn.close()
