"""Orquesta el proceso de consolidacion de ofertas finales de los 3 procesos (Moras, Inactivos y Creditos) y genera el payload"""
import pandas as pd
import logging

from src.transformacion.consolidado_final import (
    consolidar_ofertas, 
    aplicar_reglas_prioridad
)

logger = logging.getLogger(__name__)

def run_consolidado(
    outputs:dict[str,pd.DataFrame],
    cols:dict[str,list],
    fecha:str
) -> pd.DataFrame:
    """
    Orquesta la consolidacion de ofertas finales de los 3 procesos (Moras, Inactivos y Creditos)
    
    Parameters
    ----------
    """
    
    logger.info('Consolidando Ofertas Finales...')
    #1. Se consolida las ofertas: validando tambien que tenga las columnas necesarias  
    consolidado = consolidar_ofertas(outputs=outputs, cols=cols)
    
    #2. Se aplican reglas de prioridad entre los 3 procesos, dejando un solo alivio por asociado y anulando los porcentajes
    consolidado = aplicar_reglas_prioridad(consolidado=consolidado)
    
    #3. Se obtiene cantidad ofertas por tipo de proceso
    
    moras = int(consolidado.loc[consolidado["APLICA_MORAS"] == 1].shape[0])
    inactivos = int(consolidado.loc[consolidado["APLICA_INACTIVOS"] == 1].shape[0])
    creditos = int(consolidado.loc[consolidado["APLICA_CREDITOS"] == 1].shape[0])
    
    logger.info('Consolidado final listo: %d filas...', len(consolidado))
    logger.info('Cantidad de ofertas finales por proceso: Moras: %d, Inactivos: %d, Creditos: %d', moras, inactivos, creditos)
        
    return consolidado