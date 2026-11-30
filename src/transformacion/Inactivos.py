"""
Transformaciones del proceso de Inactivos.

Flujo:
    crear_poblacion     -> población con TIPO_PERSONA (GCC_ASOCIADO) y ANTIGUEDAD (Demografica)
    agr_cuotas_pagadas  -> cuotas canceladas, nombre y estado por cédula (R10)
    cruce_general       -> población + scoring + cuotas, sin las cédulas excluidas por alivios previos
    build_final_base    -> filtros de elegibilidad de la oferta inicial

Cada columna tiene una sola fuente:
    CEDULA                                 población
    TIPO_PERSONA                           GCC_ASOCIADO
    ANTIGUEDAD                             Demografica (antiguedad_anios)
    NOMBRE_ASOCIADO, CUOTAS_CANCELADAS,
    ESTADO_COOMEVA_HOY                     R10
    GRUPO_SCORING                          SCORING

Las funciones no escriben a disco: el pipeline decide qué se guarda en el lake.
"""
import logging

import janitor
import pandas as pd

logger = logging.getLogger(__name__)

COL_GCC_ASOCIADO = ["ASO_IDENTIFICACION", "TIPO_PERSONA"]
COL_DEMOGRAFICA = ["Identificacion", "antiguedad_anios"]
HOMO_TIPO_PERSONA = {
    0: "Desconocido",
    1: "Persona Juridica",
    2: "Persona Natural",
}


def _una_fila_por_cedula(df: pd.DataFrame, llave: str, fuente: str) -> pd.DataFrame:
    """Deja una fila por cédula antes de un cruce, para que el merge no duplique la población."""
    duplicadas = df[llave].duplicated().sum()
    if duplicadas:
        logger.warning("%s: %d cédulas repetidas; se conserva la primera fila de cada una", fuente, duplicadas)
    return df.drop_duplicates(subset=llave, keep="first")


def crear_poblacion(
    poblacion: pd.DataFrame,
    asociados: pd.DataFrame,
    demografica: pd.DataFrame,
) -> pd.DataFrame:
    """
    Arma la población base de Inactivos con las columnas que necesitan los
    filtros de elegibilidad, a partir de fuentes de la capa bronze.

    - TIPO_PERSONA sale de GCC_ASOCIADO y se homologa a texto
      (1 -> 'Persona Natural', 2 -> 'Persona Juridica', 0 -> 'Desconocido').
    - ANTIGUEDAD sale de Demografica (antiguedad_anios, en años).

    El nombre, las cuotas canceladas y el estado NO se traen aquí: vienen de
    R10 en `agr_cuotas_pagadas`. Traerlos de dos fuentes duplicaría columnas
    en `cruce_general` (sufijos _x / _y).

    Parameters
    ----------
    poblacion : pd.DataFrame
        Universo de cédulas de Inactivos. Debe traer la columna CEDULA.
    asociados : pd.DataFrame
        GCC_ASOCIADO; se usan ASO_IDENTIFICACION y TIPO_PERSONA.
    demografica : pd.DataFrame
        Demografica de los comunes (ya renombrada); se usan Identificacion
        y antiguedad_anios.

    Returns
    -------
    pd.DataFrame
        Población con CEDULA, TIPO_PERSONA y ANTIGUEDAD, una fila por cédula
        de la población original.
    """
    asociados = _una_fila_por_cedula(
        asociados[COL_GCC_ASOCIADO].rename(columns={"ASO_IDENTIFICACION": "CEDULA"}),
        "CEDULA", "GCC_ASOCIADO",
    )
    demografica = _una_fila_por_cedula(
        demografica[COL_DEMOGRAFICA].rename(columns={"Identificacion": "CEDULA", "antiguedad_anios": "ANTIGUEDAD"}),
        "CEDULA", "Demografica",
    )

    poblacion = (
        poblacion
        .merge(asociados, how="left", on="CEDULA", validate="many_to_one")
        .merge(demografica, how="left", on="CEDULA", validate="many_to_one")
        .assign(TIPO_PERSONA=lambda df: df["TIPO_PERSONA"].astype("Int64").map(HOMO_TIPO_PERSONA))
    )

    logger.info(
        "Población Inactivos: %d cédulas (%d sin TIPO_PERSONA, %d sin ANTIGUEDAD)",
        len(poblacion), poblacion["TIPO_PERSONA"].isna().sum(), poblacion["ANTIGUEDAD"].isna().sum(),
    )
    return poblacion


def agr_cuotas_pagadas(r10: pd.DataFrame) -> pd.DataFrame:
    """
    Resume R10 a una fila por cédula, con el total de cuotas canceladas, el
    nombre y el estado en Coomeva.

    R10 es un insumo compartido con Moras (vía `common_files`), así que se
    trabaja sobre una copia.

    Pasos:
        - Normaliza nombres de columnas (`janitor.clean_names`).
        - Renombra CEDULA_ASOCIADO -> CEDULA y NO_CUOTAS_CANCELADAS -> CUOTAS_PAGADAS.
        - Suma CUOTAS_PAGADAS por CEDULA y NOMBRE_ASOCIADO -> CUOTAS_CANCELADAS.
        - Agrega ESTADO_COOMEVA_HOY (primera fila de cada cédula), que
          `build_final_base` usa como filtro.

    Parameters
    ----------
    r10 : pd.DataFrame
        GCC_REPORTE10 tal como lo entregan los comunes.

    Returns
    -------
    pd.DataFrame
        Columnas CEDULA, NOMBRE_ASOCIADO, CUOTAS_CANCELADAS y
        ESTADO_COOMEVA_HOY; una fila por cédula.
    """
    r10 = (
        janitor.clean_names(df=r10.copy(), case_type="upper", strip_accents=True)
        .rename(columns={"CEDULA_ASOCIADO": "CEDULA", "NO_CUOTAS_CANCELADAS": "CUOTAS_PAGADAS"})
        .assign(CEDULA=lambda df: df["CEDULA"].astype("Int64"))
    )

    cuotas = (
        r10.groupby(by=["CEDULA", "NOMBRE_ASOCIADO"])
        .agg(CUOTAS_CANCELADAS=("CUOTAS_PAGADAS", "sum"))
        .reset_index()
    )

    return (
        cuotas
        .merge(r10[["CEDULA", "ESTADO_COOMEVA_HOY"]], how="left", on="CEDULA")
        .drop_duplicates(subset="CEDULA", keep="first", ignore_index=True)
    )


def cruce_general(
    cedulas_excluidas: pd.Series,
    tbl_cuotas_pagadas: pd.DataFrame,
    inactivos_files: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """
    Cruza la población de Inactivos con el scoring y las cuotas pagadas, y
    saca a las cédulas que ya tienen un alivio previo.

    Pasos:
        - Normaliza población y scoring (`janitor.clean_names`, cédula como Int64).
        - Del scoring conserva CEDULA y CATEGORIA_SCORE (-> GRUPO_SCORING).
        - Cruce left: población + scoring + `tbl_cuotas_pagadas`, por CEDULA.
        - Anti-join: excluye las cédulas de `cedulas_excluidas`.

    Los nulos de GRUPO_SCORING (cédulas sin scoring) se completan en
    `build_final_base`, antes de los filtros.

    Parameters
    ----------
    cedulas_excluidas : pd.Series
        Cédulas con alivio previo según la tabla de exclusiones
        (`cedulas_excluidas(exclusiones, cfg["exclusiones"]["inactivos"])`).
    tbl_cuotas_pagadas : pd.DataFrame
        Salida de `agr_cuotas_pagadas`.
    inactivos_files : dict[str, pd.DataFrame]
        Con las claves 'poblacion' (salida de `crear_poblacion`) y 'scoring'.

    Returns
    -------
    pd.DataFrame
        Población cruzada, sin las cédulas excluidas.
    """
    poblacion = (
        janitor.clean_names(df=inactivos_files["poblacion"].copy(), case_type="upper", strip_accents=True)
        .assign(CEDULA=lambda df: df["CEDULA"].astype("Int64"))
    )

    scoring = (
        janitor.clean_names(inactivos_files["scoring"].copy(), case_type="upper", strip_accents=True)
        .assign(CEDULA=lambda df: df["ID"].astype("Int64"))
        .loc[:, ["CEDULA", "CATEGORIA_SCORE"]]
    )
    scoring = _una_fila_por_cedula(scoring, "CEDULA", "SCORING")

    base = (
        poblacion
        .merge(scoring, how="left", on="CEDULA", validate="many_to_one")
        .merge(tbl_cuotas_pagadas, how="left", on="CEDULA", validate="many_to_one")
        .rename(columns={"CATEGORIA_SCORE": "GRUPO_SCORING"})
    )

    excluidas = base["CEDULA"].isin(cedulas_excluidas)
    logger.info("Inactivos: %d excluidos por alivios previos (%d -> %d)",
                excluidas.sum(), len(base), (~excluidas).sum())
    return base.loc[~excluidas]


def build_final_base(base_final: pd.DataFrame) -> pd.DataFrame:
    """
    Aplica los filtros de elegibilidad de Inactivos y deja la oferta inicial.

    Pasos:
        - GRUPO_SCORING vacío (sin scoring) -> 'Medio'.
        - Filtra: GRUPO_SCORING == 'Alto', ANTIGUEDAD > 5,
          CUOTAS_CANCELADAS > 12 y TIPO_PERSONA persona natural.
        - Ubica NOMBRE_ASOCIADO junto a CEDULA.
        - Deja solo ESTADO_COOMEVA_HOY == 'Inactivo' (registra cuántos sale).

    No escribe a disco: el pipeline guarda el resultado en silver con
    `guardar_salida`.

    Parameters
    ----------
    base_final : pd.DataFrame
        Salida de `cruce_general`.

    Returns
    -------
    pd.DataFrame
        Oferta inicial de Inactivos, sin la columna ESTADO_COOMEVA_HOY.
    """
    base_final = base_final.fillna({"GRUPO_SCORING": "Medio"})

    base_final = base_final.loc[
        (base_final["GRUPO_SCORING"] == "Alto")
        & (base_final["ANTIGUEDAD"] > 5)
        & (base_final["CUOTAS_CANCELADAS"] > 12)
        & (base_final["TIPO_PERSONA"].isin(["NATURAL", "Persona Natural"]))
    ].copy()

    nombre = base_final.pop("NOMBRE_ASOCIADO")
    position = base_final.columns.to_list().index("CEDULA") + 1
    base_final.insert(loc=position, column="NOMBRE_ASOCIADO", value=nombre)

    no_inactivos = (base_final["ESTADO_COOMEVA_HOY"] != "Inactivo").sum()
    if no_inactivos:
        logger.info("Hay %d asociados que no están en estado Inactivo; se eliminan de la oferta inicial", no_inactivos)

    base_final = (
        base_final.loc[base_final["ESTADO_COOMEVA_HOY"] == "Inactivo"]
        .drop(columns="ESTADO_COOMEVA_HOY")
    )
    logger.info("Oferta inicial Inactivos: %d filas", len(base_final))
    return base_final