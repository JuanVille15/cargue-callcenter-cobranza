"""Enriquece la oferta consolidada con la información de facturación de GCC."""

import logging

import pandas as pd

from src.extraccion.info_gcc import extract_facturacion_blob
from src.transformacion.info_gcc import (
    COL_ESTATUTARIOS,
    resumen_credito,
    resumen_por_asociado,
    valores_estatutarios,
)

logger = logging.getLogger(__name__)

# Si el asociado no tiene facturación en GCC, no debe nada: aquí el nulo sí significa 0.
# El resto (día de corte, mes de la cuota, datos del crédito) se deja nulo.
COL_CERO = [
    "NUMERO_CUOTAS_VENCIDAS", "MESES_EN_MORA",
    "VALOR_EN_MORA", "VALOR_CUOTA_GENERADA", "VALOR_TOTAL",
    *COL_ESTATUTARIOS.values(),
]


def _cruzar(izq: pd.DataFrame, der: pd.DataFrame, on: str | list[str]) -> pd.DataFrame:
    """Left join uno a uno que no duplica filas ni columnas.

    Exige una sola fila por llave en los dos lados (``one_to_one``) y falla
    si comparten columnas que no son llave, para que no aparezcan columnas
    ``_x``/``_y``.

    Args:
        izq: Tabla base (la oferta).
        der: Tabla que se le agrega.
        on: Columna o columnas llave.

    Returns:
        ``izq`` con las columnas de ``der``; mismo número de filas.

    Raises:
        ValueError: si hay columnas repetidas fuera de la llave.
        pandas.errors.MergeError: si alguno de los dos lados tiene llaves repetidas.
    """
    on = [on] if isinstance(on, str) else on
    repetidas = (set(izq.columns) & set(der.columns)) - set(on)
    if repetidas:
        raise ValueError(f"Columnas repetidas en el cruce: {sorted(repetidas)}")
    return izq.merge(der, on=on, how="left", validate="one_to_one")


def run_info_gcc(cfg: dict, consolidado: pd.DataFrame, fecha: str) -> pd.DataFrame:
    """Agrega a la oferta consolidada la información de facturación de GCC.

    Extrae de bronze la facturación de las cédulas de la oferta y le cruza:

    - el resumen de facturación por asociado (por cédula),
    - el valor vencido de los conceptos estatutarios (por cédula),
    - el detalle del crédito ofertado (por cédula y ``PAGARE``).

    El número de filas de la oferta no cambia. Las columnas de ``COL_CERO``
    quedan en 0 para los asociados sin registros en GCC; el resto de nulos
    se conserva.

    Args:
        cfg: Configuración del proceso; usa ``facturacion_blob``.
        consolidado: Oferta consolidada, una fila por ``ASO_IDENTIFICACION``.
        fecha: Fecha de proceso (``YYYY-MM-DD``), partición de bronze a leer.

    Returns:
        La oferta consolidada con las columnas de GCC agregadas.

    Raises:
        ValueError: si un cruce repetiría columnas.
        pandas.errors.MergeError: si algún cruce no es uno a uno.
    """
    cedulas = consolidado["ASO_IDENTIFICACION"].dropna()
    logger.info("Enriquecimiento GCC: %d cédulas únicas", len(cedulas))

    files = extract_facturacion_blob(cfg=cfg, fecha=fecha, cedulas=cedulas)
    creditos = resumen_credito(files).dropna(subset=["PAGARE"])

    oferta = (
        consolidado
        .pipe(_cruzar, resumen_por_asociado(files), "ASO_IDENTIFICACION")
        .pipe(_cruzar, valores_estatutarios(files), "ASO_IDENTIFICACION")
        .pipe(_cruzar, creditos, ["ASO_IDENTIFICACION", "PAGARE"])
    )

    nulos = oferta[COL_CERO].isna().sum()
    if nulos.any():
        logger.info("Sin registros en GCC, se imputa 0 (columna: filas): %s",
                    nulos[nulos > 0].to_dict())
    oferta[COL_CERO] = oferta[COL_CERO].fillna(0).astype("Int64")
    logger.info("Oferta enriquecida: %d filas, %d columnas", *oferta.shape)
    
    return oferta