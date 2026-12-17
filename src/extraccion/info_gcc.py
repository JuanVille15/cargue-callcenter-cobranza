import pandas as pd

from src.conexion.blob import leer_fuente

def extract_facturacion_blob(
    cfg:dict, 
    fecha:str, 
    cedulas:pd.Series
) -> dict[str, pd.DataFrame]:
    
    """Lee de la capa bronze solo a las filas de las cedulas de la oferta"""
    
    cedulas = cedulas.drop_duplicates(ignore_index=True)
    fuentes = cfg["info_gcc"]
    
    files = {}
    for fuente, spec in fuentes.items():
        files[fuente] = leer_fuente(
            fuente=spec["fuente"], 
            fecha=fecha,
            filtro = (lambda df: df[df["ASO_IDENTIFICACION"].isin(cedulas)]) if spec.get("filtro") else None
        )

    return files