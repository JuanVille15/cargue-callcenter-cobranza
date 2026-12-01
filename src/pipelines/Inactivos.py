import logging

import pandas as pd

from src.conexion.blob import guardar_salida
from src.extraccion.inactivos import extract_inactivos_blob
from src.Model.inferencia import build_output, formatear_salida, predict
from src.Model.Inactivos.build_df import (
    cruce_bases, final_matrix, perfil_vinculacion,
    reactivaciones_previas, serie_oferta_inicial, vista_360,
)
from src.transformacion.alternativas import cedulas_excluidas
from src.transformacion.Inactivos import (
    agr_cuotas_pagadas, build_final_base, crear_poblacion, cruce_general,
)

logger = logging.getLogger(__name__)


def run_inactivos(
    cfg: dict,
    common_files: dict[str, pd.DataFrame],
    fecha: str,
) -> dict[str, pd.DataFrame]:
    """
    Orquesta el pipeline de Inactivos leyendo del lake: población, exclusión
    por alivios previos, filtros de elegibilidad, features, modelo de
    permanencia y escritura de resultados en silver y gold.

    Etapas:
        1. Extracción: población, GCC_ASOCIADO y SCORING desde bronze
           (`extract_inactivos_blob`).
        2. Oferta inicial: `crear_poblacion` (TIPO_PERSONA y ANTIGUEDAD),
           exclusión de cédulas con alivio previo (tabla de exclusiones),
           cuotas y estado desde R10, filtros de `build_final_base`.
           -> silver: inactivos_poblacion
        3. Features: Perfil, Vista 360 y reactivaciones previas.
        4. Modelo: predicción de permanencia.
           -> silver: inactivos_predicciones
           -> gold:   inactivos_oferta, inactivos_resumen

    Todas las salidas se escriben en alivio/<nombre>/fecha=<fecha>/; correr
    dos veces la misma fecha reemplaza los archivos (no duplica).

    Retorna la oferta envuelta en un diccionario (clave 'Inactivos') para que
    `consolidar_ofertas` combine los tres procesos con la misma interfaz.

    Parameters
    ----------
    cfg : dict
        Configuración (`load_config()`). Usa 'exclusiones' -> 'inactivos',
        'columnas' (vista360_iniciales, renombres_vista360,
        vista360_finales, features_inactivos) y 'artifacts_inactivos'.
    common_files : dict[str, pd.DataFrame]
        Comunes de `run_comunes`: r10, Demografica, Perfil, vista_360,
        consol_inactivos y exclusiones.
    fecha : str
        Partición a procesar (YYYY-MM-DD). Define qué insumos se leen y
        dónde se escriben las salidas.

    Returns
    -------
    dict[str, pd.DataFrame]
        {'Inactivos': oferta} con CEDULA, NOMBRE_ASOCIADO y
        PORCENTAJE_CONDONACION de los asociados con Prediccion == 1.
    """
    logger.info("Extrayendo fuentes de Inactivos...")
    files = extract_inactivos_blob(cfg=cfg, fecha=fecha)

    logger.info("Generando oferta inicial de Inactivos...")
    files["poblacion"] = crear_poblacion(
        poblacion=files["poblacion"],
        asociados=files["asociados"],
        demografica=common_files["Demografica"],
    )
    excluidas = cedulas_excluidas(common_files["exclusiones"], cfg["exclusiones"]["inactivos"])
    tbl_cuotas_pagadas = agr_cuotas_pagadas(common_files["r10"])
    oferta_inicial = cruce_general(
        cedulas_excluidas=excluidas,
        tbl_cuotas_pagadas=tbl_cuotas_pagadas,
        inactivos_files=files,
    )
    oferta_inicial = build_final_base(base_final=oferta_inicial)
    guardar_salida(oferta_inicial, "silver", "inactivos_poblacion", fecha)

    logger.info("Construyendo DataFrame de features...")
    features = serie_oferta_inicial(oferta_inactivos=oferta_inicial)
    features = cruce_bases(
        oferta_inactivos=features,
        perfil=perfil_vinculacion(perfil=common_files["Perfil"]),
        vista360=vista_360(
            vista360=common_files["vista_360"],
            ini_cols=cfg["columnas"]["vista360_iniciales"],
            rename_map=cfg["columnas"]["renombres_vista360"],
            output_cols=cfg["columnas"]["vista360_finales"],
        ),
        reactivaciones=reactivaciones_previas(common_files["consol_inactivos"]),
    )
    x_features, features = final_matrix(
        base_final=features,
        col_order=cfg["columnas"]["features_inactivos"],
    )

    logger.info("Aplicando modelo de permanencia...")
    etiquetas = predict(
        x_feature=x_features,
        scaler_path=cfg["artifacts_inactivos"]["scaler"],
        model_path=cfg["artifacts_inactivos"]["model"],
    )
    df_scored, summary, base_inicial = build_output(
        oferta_inicial,
        features=features,
        etiquetas=etiquetas,
        proceso="Inactivos",
    )
    guardar_salida(df_scored, "silver", "inactivos_predicciones", fecha)
    guardar_salida(summary, "silver", "inactivos_resumen", fecha)
    guardar_salida(base_inicial, "gold", "inactivos_oferta", fecha)

    logger.info("Oferta Inactivos: %d asociados", len(base_inicial))
    return formatear_salida(base_inicial, proceso="Inactivos")