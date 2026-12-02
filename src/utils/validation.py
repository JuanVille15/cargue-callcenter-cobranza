import pandas as pd
import datetime
import logging

from src.conexion.blob import leer_fuente
from src.utils.exepciones import GCCdesactualizadoError
from src.conexion.gcc import execute_query

logger = logging.getLogger(__name__)

def val_gcc_actualizado(query_val_gcc:str):
    
    ultima_actualizacion = execute_query(query_val_gcc).iloc[0,0]
    
    if datetime.datetime.strptime(str(ultima_actualizacion), "%Y-%m-%d").date() == datetime.date.today():
        print("El DW GCC está actualizado al día de hoy")
        print("Se da inicio al proceso")
    else:
        print(f"Fecha última actializacion GCC: {ultima_actualizacion}")
        raise GCCdesactualizadoError("El DW GCC no está actualizado al dia de hoy.")
    
def validar_frescura(fecha: str) -> None:
    """
    Equivalente a val_gcc_actualizado: la facturación de la partición tiene que
    estar cortada a `fecha` (máximo FACT_FECHA_CREA == fecha). Si no, los archivos
    existen pero traen datos de otro día.
    """
    
    fac = leer_fuente("STG_GCC_FACTURACION", fecha=fecha, columnas=["FACT_FECHA_CREA"])
    ultima = fac["FACT_FECHA_CREA"].max()
    
    if pd.isna(ultima) or ultima.date() != datetime.datetime.fromisoformat(fecha).date():
        ultima_txt = "sin fechas" if pd.isna(ultima) else f"{ultima:%Y-%m-%d}"
        raise GCCdesactualizadoError(
            f"La facturacion de la particion {fecha} llega hasta {ultima_txt}; se esperaba {fecha}."
        )
    
    logger.info("GCC actualizado: la facturacion de la particion %s esta cortada a %s", fecha, fecha)