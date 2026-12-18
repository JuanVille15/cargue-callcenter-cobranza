"""Transformaciones de GCC para enriquecer la oferta consolidada.

Toma las fuentes de GCC que ya vienen filtradas por las cédulas de la oferta
consolidada (ver ``extract_facturacion_blob``) y arma tres tablas, todas con
una fila por llave para cruzarlas ``one_to_one`` con el consolidado (que
tiene una fila por cédula):

- ``resumen_por_asociado``: una fila por cédula con el resumen de su
  facturación (mora, cuota generada, total y día de corte).
- ``valores_estatutarios``: una fila por cédula con el valor vencido de cada
  concepto estatutario, una columna por concepto.
- ``resumen_credito``: una fila por (cédula, pagaré) de crédito Coomeva en
  mora; se cruza con el consolidado por ``ASO_IDENTIFICACION`` y ``PAGARE``.

Todas reciben el diccionario ``files`` que devuelve la extracción, con las
claves ``facturacion``, ``corte`` y ``concepto``.

Convención de valores: el valor vencido de una factura es
``FACT_VALOR_VENCIDO + FACT_INTERES_MORA_DIA``, y un nulo en cualquiera de
los dos cuenta como 0 (ver ``_valor_vencido``).
"""

import logging

import pandas as pd

logger = logging.getLogger(__name__)

COL_RESUMEN_FAC = [
    "ASO_IDENTIFICACION", "NUMERO_CUOTAS_VENCIDAS",
    "MESES_EN_MORA", "VALOR_EN_MORA",
    "MES_CUOTA_GENERADA", "VALOR_CUOTA_GENERADA",
    "VALOR_TOTAL", "DIA_CORTE_ASOCIADO",
]

COL_CREDITOS = [
    "ASO_IDENTIFICACION", "FACT_NUMERO_PAGARE", 
    "FACT_VALOR_CUOTA_MES", "VALOR_VENCIDO",
]

RENOMBRE_CREDITOS = {
    "FACT_NUMERO_PAGARE": "PAGARE",
    "FACT_VALOR_CUOTA_MES": "CUOTA_MES_CREDITO",
    "VALOR_VENCIDO": "VALOR_VENCIDO_CREDITO",
}

CONCEPTOS = [
    "APORTES", "CALAMID",
    "RECREA", "AUX.FUN.",
    "SOLIDAR.", "SOLIDARE",
]

# Nombres de salida sin puntos: SQL Server y el mapeo de ADF no los manejan bien.
COL_ESTATUTARIOS = {c: "VENCIDO_" + c.replace(".", "") for c in CONCEPTOS}

AGRUPADOR_CREDITO = "CRED COOMEVA"


def _valor_vencido(df: pd.DataFrame) -> pd.Series:
    """Calcula el valor vencido de cada factura: vencido + interés de mora.

    Los nulos se toman como 0 en cada sumando. Sin el ``fillna``, un interés
    nulo haría nula toda la suma y el ``sum`` posterior se saltaría también
    el valor vencido de esa fila.

    Args:
        df: Facturación con ``FACT_VALOR_VENCIDO`` y ``FACT_INTERES_MORA_DIA``.

    Returns:
        Serie con el valor vencido por fila, alineada con ``df``.
    """
    return df["FACT_VALOR_VENCIDO"].fillna(0) + df["FACT_INTERES_MORA_DIA"].fillna(0)


def resumen_por_asociado(files: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Resume la facturación de cada asociado en una sola fila.

    Cruza cada factura con su día de corte y agrega por cédula.

    Columnas de salida (``COL_RESUMEN_FAC``):
        - ``NUMERO_CUOTAS_VENCIDAS`` y ``MESES_EN_MORA``: máximo de
          ``FACT_NUMERO_CUOTAS_ATRASADAS``.
        - ``VALOR_EN_MORA``: suma del valor vencido (ver ``_valor_vencido``).
        - ``MES_CUOTA_GENERADA``: último ``FACT_PERIODO_FACTURACION``.
        - ``VALOR_CUOTA_GENERADA``: suma de ``FACT_VALOR_CUOTA_MES``.
        - ``VALOR_TOTAL``: ``VALOR_EN_MORA + VALOR_CUOTA_GENERADA``.
        - ``DIA_CORTE_ASOCIADO``: ``COR_DIA_CORTE`` del corte de la factura.

    TODO: si STG_GCC_FACTURACION trae más de un periodo por asociado,
    ``VALOR_CUOTA_GENERADA`` suma cuotas de meses distintos; habría que
    filtrar al último periodo antes de agregar.

    Args:
        files: Fuentes extraídas; usa ``facturacion`` y ``corte``.

    Returns:
        DataFrame con una fila por cédula y las columnas de ``COL_RESUMEN_FAC``.

    Raises:
        pandas.errors.MergeError: si un ``COR_NUMERO_CORTE`` está repetido en
            GCC_CORTE_FACTURACION (duplicaría las sumas).
    """
    fac = files["facturacion"]
    cortes = files["cortes"][["COR_NUMERO_CORTE", "COR_DIA_CORTE"]]

    resumen = (
        fac
        .merge(cortes, on="COR_NUMERO_CORTE", how="left", validate="many_to_one")
        .assign(_vencido=_valor_vencido)
        .groupby("ASO_IDENTIFICACION")
        .agg(
            NUMERO_CUOTAS_VENCIDAS=("FACT_NUMERO_CUOTAS_ATRASADAS", "max"),
            MESES_EN_MORA=("FACT_NUMERO_CUOTAS_ATRASADAS", "max"),
            VALOR_EN_MORA=("_vencido", "sum"),
            MES_CUOTA_GENERADA=("FACT_PERIODO_FACTURACION", "max"),
            VALOR_CUOTA_GENERADA=("FACT_VALOR_CUOTA_MES", "sum"),
            DIA_CORTE_ASOCIADO=("COR_DIA_CORTE", "max"),
        )
        .assign(VALOR_TOTAL=lambda d: d["VALOR_EN_MORA"] + d["VALOR_CUOTA_GENERADA"])
        .reset_index()
        .loc[:, COL_RESUMEN_FAC]
        .sort_values("ASO_IDENTIFICACION", ignore_index=True)
    )

    sin_corte = resumen["DIA_CORTE_ASOCIADO"].isna().sum()
    if sin_corte:
        logger.warning("Resumen facturación: %d asociados sin día de corte", sin_corte)

    logger.info("Resumen facturación: %d asociados", len(resumen))
    return resumen


def valores_estatutarios(files: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Pivotea el valor vencido de los conceptos estatutarios por asociado.

    Filtra la facturación a los conceptos de ``CONCEPTOS``, suma el valor
    vencido por cédula y concepto, y deja una columna por concepto con los
    nombres de ``COL_ESTATUTARIOS``. Las seis columnas salen siempre, aunque
    ese día ningún asociado tenga vencido en alguno de los conceptos. Los
    valores se redondean a pesos enteros (``Int64``).

    Solo trae a los asociados con al menos una factura estatutaria. Al
    cruzarla con el consolidado, los que no estén quedan en NaN y hay que
    rellenarlos con 0 en el pipeline.

    Args:
        files: Fuentes extraídas; usa ``facturacion``.

    Returns:
        DataFrame con ``ASO_IDENTIFICACION`` y una columna de valor vencido
        por concepto estatutario (0 si no tiene vencido en ese concepto).
    """
    fac = files["facturacion"]

    tbl = (
        fac[fac["CON_CODIGO"].isin(CONCEPTOS)]
        .assign(VALOR_VENCIDO=_valor_vencido)
        .pivot_table(
            values="VALOR_VENCIDO",
            index="ASO_IDENTIFICACION",
            columns="CON_CODIGO",
            aggfunc="sum",
            fill_value=0,
        )
        .reindex(columns=CONCEPTOS, fill_value=0)
        .rename(columns=COL_ESTATUTARIOS)
        .round()            # sin redondear, Int64 falla con decimales
        .astype("Int64")    # mismo tipo todos los días, haya o no facturas del concepto
        .reset_index()
    )
    tbl.columns.name = None

    faltantes = [c for c in CONCEPTOS if c not in set(fac["CON_CODIGO"].dropna())]
    if faltantes:
        logger.info("Estatutarios: conceptos sin facturas hoy: %s", faltantes)

    logger.info("Estatutarios: %d asociados con facturación estatutaria", len(tbl))
    return tbl


def resumen_credito(files: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Lista los créditos Coomeva en mora, uno por pagaré.

    Cruza la facturación con GCC_CONCEPTO para obtener el agrupador del
    concepto, deja solo los de ``AGRUPADOR_CREDITO`` con
    ``FACT_VALOR_VENCIDO`` mayor que 0 y renombra las columnas según
    ``RENOMBRE_CREDITOS``, para cruzarlas con el consolidado por
    ``ASO_IDENTIFICACION`` y ``PAGARE``.

    Si un pagaré tiene varias facturas (varios conceptos o periodos), sale
    repetido y el cruce ``one_to_one`` del pipeline falla: en ese caso hay
    que agregar por pagaré antes de devolver.

    Args:
        files: Fuentes extraídas; usa ``facturacion`` y ``concepto``.

    Returns:
        DataFrame con ``ASO_IDENTIFICACION``, ``CON_CODIGO``, ``PAGARE``,
        ``CUOTA_MES_CREDITO`` y ``VALOR_VENCIDO_CREDITO``.

    Raises:
        pandas.errors.MergeError: si un ``CON_CODIGO`` está repetido en
            GCC_CONCEPTO (duplicaría los créditos).
    """
    fac = files["facturacion"]
    conceptos = files["concepto"][["CON_CODIGO", "AGR_CODIGO"]]

    creditos = (
        fac
        .merge(conceptos, on="CON_CODIGO", how="inner", validate="many_to_one")
        .loc[lambda d: (d["AGR_CODIGO"] == AGRUPADOR_CREDITO)
                       & (d["FACT_VALOR_VENCIDO"].fillna(0) > 0)]
        .assign(VALOR_VENCIDO=_valor_vencido)
        .loc[:, COL_CREDITOS]
        .rename(columns=RENOMBRE_CREDITOS)
        .astype({"CUOTA_MES_CREDITO": "float64", "VALOR_VENCIDO_CREDITO": "float64"})
        .round({"CUOTA_MES_CREDITO": 0, "VALOR_VENCIDO_CREDITO": 0})
        .astype({"CUOTA_MES_CREDITO": "Int64", "VALOR_VENCIDO_CREDITO": "Int64"})
        .sort_values(["ASO_IDENTIFICACION", "PAGARE"], ignore_index=True)
    )

    if creditos.empty:
        logger.warning("Créditos: 0 pagarés en mora con AGR_CODIGO == '%s'; revisar el código",
                       AGRUPADOR_CREDITO)

    logger.info("Créditos: %d pagarés en mora de %d asociados",
                len(creditos), creditos["ASO_IDENTIFICACION"].nunique())
    return creditos