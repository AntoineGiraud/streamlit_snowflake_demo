# Liste des tables : sortir du périmètre « DB de connexion »

## Context

La requête qui alimente la liste des tables (`home.py` → `get_tables()`, `pages/3_💾_Offload_snowflake.py` → `get_tables()`)
utilise `information_schema.tables` **sans préfixe** :

```sql
select table_catalog, table_schema, table_name, table_type, row_count, bytes, created, last_ddl, last_altered,
       last_ddl_by, table_owner, comment
from information_schema.tables          -- ← résolu dans la DB du contexte de session
where table_schema not ilike 'information_schema'
```

`information_schema` est un schéma présent **dans chaque base** et borné à la base courante (ou à celle qu'on préfixe) —
doc : *« displays a row for each table and view in the specified (or current) database »*. Avec `database = BIKESHARE`
dans `.streamlit/secrets.toml`, l'app ne voit donc que `BIKESHARE`.

Mesure sur le compte (rôle `BIKESHARE_LOADER`, 03/12) :

| requête | objets renvoyés |
|---|---|
| `BIKESHARE.information_schema.tables` (actuel) | 3 tables/vues |
| `SHOW OBJECTS IN ACCOUNT` filtré comme l'app | **18** (9 bases, dont 3 vues) |
| `SHOW OBJECTS IN ACCOUNT` sans filtre | 1 276 (bruit `INFORMATION_SCHEMA` + `SNOWFLAKE%`) |

## Décisions prises

- **Source : `SHOW OBJECTS IN ACCOUNT` + opérateur flux `->>`** — temps réel, tables **et** vues, pas de droit
  supplémentaire requis (vérifié en direct), pas de latence de 90 min.
  On perd `last_ddl` / `last_ddl_by` / `last_altered` / `is_transient` → colonnes **supprimées** du SELECT
  (aucun code en aval ne les consomme, vérifié dans `home.py`).
  ⚠️ `SHOW TABLES` n'était **pas** utilisable : `kind` y vaut toujours `TABLE`, jamais `VIEW` → le KPI « Vues » serait
  tombé à 0. `SHOW OBJECTS` couvre les deux.
- **Page Offload : tout le compte** → qualification `db.schema.table` partout.
- **Exclusions : on garde le filtre actuel** (`schema_name NOT ILIKE 'information_schema'` +
  `database_name NOT ILIKE 'snowflake%'`), la main reste à l'utilisateur si besoin.
- **Partage : module `snow_tables.py` à la racine**, importé par les deux pages.
- **KPI : ajout d'une 5ᵉ metric « Bases »** sur la home.

## Approach

### 1. La requête (aliasée pour ne rien casser en aval)

```sql
SHOW OBJECTS IN ACCOUNT
->> SELECT "database_name"  AS table_catalog,
           "schema_name"    AS table_schema,
           "name"           AS table_name,
           "kind"           AS table_type,     -- TABLE | VIEW
           "rows"           AS row_count,
           "bytes"          AS bytes,
           "created_on"     AS created,
           "owner"          AS table_owner,
           "comment"        AS comment,
           concat("database_name", '.', "schema_name", '.', "name") AS full_name
    FROM $1
    WHERE "schema_name"   NOT ILIKE 'information_schema'
      AND "database_name" NOT ILIKE 'snowflake%'
    ORDER BY 1, 2, 3
```

Vérifié en direct avec ces alias :

- les aliases remontent en **MAJUSCULES** (`TABLE_CATALOG`, `ROW_COUNT`, `BYTES`…) → les accès polars existants de
  `home.py` (`TABLE_TYPE`, `ROW_COUNT`, `BYTES`, `TABLE_SCHEMA`, `TABLE_NAME`) continuent de marcher tels quels ;
- `ROW_COUNT` / `BYTES` remontent typés numériques, `CREATED` en timestamp, **0 NULL** sur les 18 lignes ;
- `kind='VIEW'` → le filtre `pl.col("TABLE_TYPE") == 'VIEW'` du KPI reste valide ;
- `SELECT count(*) FROM "HAUTEGARONE_31"."BRONZE"."BUG_REPORT_DATA"` passe avec le rôle de connexion →
  l'export page 3 marchera sur les autres bases.

Contraintes à garder en tête :

- colonnes de `SHOW` en minuscules → **obligatoirement** des guillemets doubles autour des identificateurs dans le
  `->> SELECT` ;
- plafond **10 000 lignes** sur `SHOW OBJECTS` (au-delà il faut `LIMIT` ou `ACCOUNT_USAGE`) — largement suffisant
  ici (1 276 sans filtre) ;
- le filtre est essentiel : sans lui on avale les ~1 250 vues `INFORMATION_SCHEMA` de chaque base.

### 2. `snow_tables.py` (nouveau, racine du repo)

```python
TABLES_QUERY = """SHOW OBJECTS IN ACCOUNT ->> SELECT ..."""   # la requête ci-dessus

@st.cache_data(ttl=60 * 3)
def get_tables(_session) -> pl.DataFrame:
    """Tables et vues du compte, avec BYTES_MB / BYTES_GB et FULL_NAME."""

def split_full_name(full_name: str) -> tuple[str, str, str]:
    """'DB.SCHEMA.NAME' -> ('DB', 'SCHEMA', 'NAME') ; maxsplit=2, le nom peut contenir un point."""

def qualified(db: str, schema: str, table: str) -> str:
    """DB.SCHEMA.NAME entre guillemets doubles, prêt à coller dans une requête."""
```

- `import snow_tables` fonctionne depuis `pages/` car Streamlit met le dossier du script principal (la racine du repo)
  sur `sys.path` ; côté app hébergée dans Snowflake depuis git, l'entrée est aussi à la racine du stage → même
  comportement. **À valider dans les deux environnements** (cf. Verification).
- `@st.cache_data` + argument `_session` non hashable déménagent tels quels dans le module.

### 3. Conséquences sur `home.py`

Une fois multi-bases, regrouper sur `TABLE_SCHEMA` seul fusionne les schémas homonymes (`BRONZE` existe dans 9 bases).

- son `get_tables()` disparaît → `from snow_tables import get_tables`
- `group_by("TABLE_SCHEMA")` → `group_by(["TABLE_CATALOG", "TABLE_SCHEMA"])` avec une colonne label
  `DB_SCHEMA = catalog + '.' + schema` pour l'axe du bar chart
- Top 30 par `ROW_COUNT` : axe `y` en `FULL_NAME` (sinon 9 `BUG_REPORT_DATA` indiscernables) ; garder le hover `BYTES`
- KPI : `st.columns(4)` → `st.columns(5)` avec **« Bases »** = `df["TABLE_CATALOG"].n_unique()` ; les 4 autres
  (`Tables + Vues`, `Vues`, `Total Rows`, `Total Size`) gardent leur calcul
- `BYTES_MB` / `BYTES_GB` : calculs déplacés dans `snow_tables.get_tables()` pour bénéficier aux deux pages
- supprimer le bloc de requête commenté (`SHOW TABLES IN ACCOUNT`) qui fait doublon avec la nouvelle

### 4. Conséquences sur `pages/3_💾_Offload_snowflake.py`

Aujourd'hui `full_name = table_schema || '.' || table_name` puis `SELECT * FROM {schema}.{table}` et
`COPY INTO … FROM {schema}.{table}` : **non qualifié par la base** → une table d'une autre base serait résolue dans
`BIKESHARE` (*Object does not exist*).

- `from snow_tables import get_tables, split_full_name, qualified`
- `db, schema, table = split_full_name(selected_table)`
- `SELECT * FROM {qualified(...)}` et `COPY INTO … FROM {qualified(...)}` (guillemets doubles = protège les
  identificateurs créés en minuscules ; les noms remontés par `SHOW OBJECTS` sont les noms réels)
- nom de fichier préfixé par la base : `offload/{db}_{schema}_{table}.parquet`, sinon collision entre les
  `BUG_REPORT_DATA` des 9 départements (chemin affiché dans le `st.success` / `download_button` à suivre)
- `snow_offload_stage_interne(session, db, schema, table)` : signature + chemin de stage
  `@~/offload/{db}_{schema}_{table}.parquet` + commande `snow storage cp` affichée

### 5. `test_cnx_snow.py`

Script de démo hors Streamlit qui duplique la même requête (en dur sur `bikeshare.information_schema.tables`).
Il importe `TABLES_QUERY` depuis `snow_tables` : le pattern `cursor.description` → `pl.DataFrame(rows, schema=columns)`
fonctionne tel quel avec `SHOW … ->> SELECT` (vérifié en direct).

## Files to modify

- **`snow_tables.py`** (nouveau, racine) — `TABLES_QUERY`, `get_tables()`, `split_full_name()`, `qualified()`
- `home.py` — import du module, KPI 5 colonnes « Bases », agrégations/graphiques multi-bases
- `pages/3_💾_Offload_snowflake.py` — import du module, sélection 3 parties, `stream_table_to_parquet`,
  `snow_offload_stage_interne`
- `test_cnx_snow.py` — requête-alignée via `TABLES_QUERY`

## Reuse

- `@st.cache_data(ttl=60*3)` + argument `_session` non hashable pour bypasser le hash Streamlit — déjà en place, déménagé.
- `pl.from_pandas(_session.sql(q).to_pandas())` — inchangé, `SHOW … ->> SELECT` est un resultset Snowpark classique.
- `human_size_format()` / `human_nb_format()` de `home.py` — inchangés.
- `pages/2_📄_Load_csv.py:82 get_target_path()` — motif `f"{db}.{schema}.{table}"` déjà utilisé pour qualifier les
  chemins ; la page 3 passe aux trois parties quotées.
- `test_cnx_snow.py` montre déjà le pattern `cursor.description` → `pl.DataFrame(rows, schema=columns)`.

## Steps

- [x] Créer `snow_tables.py` : `TABLES_QUERY` (aliasée + `FULL_NAME`), `get_tables()` (cache, `BYTES_MB`/`BYTES_GB`),
      `split_full_name()`, `qualified()`
- [x] `home.py` : importer le module, retirer la requête locale (et son bloc commenté) et les colonnes `LAST_*`
- [ ] `home.py` : `st.columns(5)` + KPI « Bases », `group_by([TABLE_CATALOG, TABLE_SCHEMA])` + label `DB_SCHEMA`,
      top 30 en `FULL_NAME`
- [x] `pages/3` : `split_full_name` + `qualified`, `.parquet` préfixé par la base, `snow_offload_stage_interne` en 3 parties
- [x] `test_cnx_snow.py` : importer `TABLES_QUERY`
- [x] Relire le README si une phrase décrit « les tables de la DB de connexion »

## Verification

- [x] `uv run python test_cnx_snow.py` → **18 lignes** attendues (mesuré le 03/12), colonnes `TABLE_CATALOG … FULL_NAME`,
      9 bases distinctes
- [ ] `uv run streamlit run home.py` → KPI « Tables + Vues » = 18, « Vues » = 3, « Bases » = 9 ; bar chart
      « Nb tables par schéma » avec des libellés `DB.SCHEMA` distincts (les 9 `BRONZE` séparés)
- [ ] Page 💾 : choisir `HAUTEGARONE_31.BRONZE.BUG_REPORT_DATA` → le `.parquet` se télécharge sous
      `offload/HAUTEGARONE_31_BRONZE_BUG_REPORT_DATA.parquet`, et le SQL affiché dans l'expander est qualifié en
      trois parties
- [ ] `st.dataframe` affiche `ROW_COUNT` / `BYTES` en nombres (pas en texte)
- [ ] Vérifier que `import snow_tables` résout aussi côté app hébergée Snowflake (staging git) ; sinon replier la
      constante dans chaque page
