import logging

import pandas as pd
from src.conexion.blob import guardar_salida
from src.extraccion.creditos import extract_creditos_blob
from src.transformacion.Creditos import (
    build_exclusiones, preparar_creditos, construir_asignacion_inicial, 
    enriquecer_asignacion, calcular_alivio_financiero, 
    aplicar_ranking_unico, 
)

logger = logging.getLogger(__name__)

def run_creditos(
    cfg:dict[str,dict],
    common_files:dict[str,pd.DataFrame],
    fecha:str
) -> dict[str,pd.DataFrame]:

    """
    Orquesta el pipeline completo de Créditos: extracción, preparación
    de cartera y de los históricos de condonaciones/alivio previo,
    cálculo de ALIVIO_FINANCIERO y priorización de una sola oferta por
    asociado.

    Retorna la oferta envuelta en un diccionario (clave 'Creditos') en
    vez de un DataFrame plano, para que `consolidar_ofertas` (en
    `transformacion/consolidado_final.py`) pueda combinar los 3
    procesos del proyecto bajo una interfaz uniforme.

    Parameters
    ----------
    cfg : dict[str, dict]
        Configuración global del proyecto (`load_config()`), con las
        claves 'queries' y 'paths_creditos'.
    common_files : dict[str, pd.DataFrame]
        Insumos comunes ya extraídos (`extract_commons`); acá solo se
        usa 'Demografica' (antigüedad del asociado).
    fecha: str
        Fecha de ejecucion del pipeline, en formato dd/mm/yyyy, para filtrar los archivos del blob

    Returns
    -------
    dict[str, pd.DataFrame]
        Diccionario con clave 'Creditos' y la base de oferta final
        (ASO_IDENTIFICACION, ASO_NOMBRE_COMPLETO, LLAVE,
        PORCENTAJE_CONDONACION), lista para consolidar con los otros
        procesos.
    """

    logger.info('Extrayendo archivos Creditos...')
    files = extract_creditos_blob(
        cfg=cfg,
        fecha=fecha,
    )
    
    logger.info('Transformando bases necesarias...')
    creditos = preparar_creditos(
        creditos_files=files, 
        cfg=cfg
    )
    
    exclusiones = build_exclusiones(
        common_files=common_files,
        alternativas=cfg["params"]["alternativas_creditos"]
    )
    
    logger.info('Creando Base Ofrecimiento Inicial...')
    
    asignacion = enriquecer_asignacion(
        asignacion=construir_asignacion_inicial(
            creditos=creditos, 
            demografica=common_files['Demografica'],
        ),
        exclusiones=exclusiones
    )
    
    asignacion = calcular_alivio_financiero(
        asignacion=asignacion, 
    )
    
    logger.info('Implementando filtro priorizacion...')
    base_oferta = aplicar_ranking_unico(
        asignacion=asignacion, 
    )
    
    # --- Se persisten los resultados en los diferentes blobs --- #
    guardar_salida(exclusiones, "silver", "exclusiones_creditos", fecha)
    guardar_salida(asignacion, "silver", "asignacion_creditos", fecha)
    guardar_salida(base_oferta["Creditos"], "gold", "creditos_oferta", fecha)

    return base_oferta