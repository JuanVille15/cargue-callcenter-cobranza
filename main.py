"""
Orquestador del proceso de Alivio Financiero.

Corre, para una fecha (partición del lake):
    1. Comunes     -> valida insumos y frescura de GCC, extrae comunes y arma exclusiones (silver)
    2. Moras       -> oferta de Moras Tempranas
    3. Inactivos   -> oferta de Inactivos
    4. Créditos    -> oferta de Créditos
    5. Consolidado -> una oferta por asociado, guardada en gold:
                      alivio/consolidado_ofertas/fecha=<fecha>/consolidado_ofertas.parquet
    6. Info GCC    -> el consolidado enriquecido con la facturación de GCC, en gold:
                      alivio/oferta_callcenter/fecha=<fecha>/oferta_callcenter.parquet

Uso:
    Local:  python main.py [YYYY-MM-DD]     (por defecto, hoy en Bogotá)
    Azure:  function_app.alivio_diario llama a main().

Si algo falla, main registra el error (con el paso y la fecha) y lo vuelve a
lanzar: quien llamó decide qué hacer (salir con código 1 en local, marcar la
ejecución como fallida en Azure).
"""
import logging
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from src.conexion.blob import guardar_salida
from src.pipelines import Comunes, Creditos, Inactivos, Moras, consolidado
from src.pipelines.info_gcc import run_info_gcc
from src.utils.helpers import load_config

logger = logging.getLogger(__name__)


def main(fecha: str | None = None) -> None:
    """
    Corre el proceso completo para `fecha` (YYYY-MM-DD). Por defecto, hoy en Bogotá.

    Correr dos veces la misma fecha reemplaza las salidas de esa fecha (no duplica).
    """
    fecha = fecha or datetime.now(ZoneInfo("America/Bogota")).strftime("%Y-%m-%d")
    inicio = time.perf_counter()
    paso = "Cargando configuración"
    logger.info("Inicio proceso Alivio Financiero (fecha=%s)", fecha)

    try:
        cfg = load_config()

        paso = "[1/6] Comunes: insumos, frescura de GCC y exclusiones"
        logger.info(paso)
        comunes = Comunes.run_comunes(cfg=cfg, fecha=fecha)

        procesos = [
            ("[2/6] Moras Tempranas", "Moras", Moras.run_moras),
            ("[3/6] Inactivos", "Inactivos", Inactivos.run_inactivos),
            ("[4/6] Créditos", "Creditos", Creditos.run_creditos),
        ]
        outputs: dict = {}
        for paso, clave, run in procesos:
            logger.info(paso)
            outputs.update(run(cfg=cfg, common_files=comunes, fecha=fecha))
            logger.info("%s: oferta de %d asociados", clave, len(outputs[clave]))

        paso = "[5/6] Consolidado de ofertas"
        logger.info(paso)
        tbl_final = consolidado.run_consolidado(
            outputs=outputs,
            cols=cfg["columnas"]["col_necesarias_post"],
        )
        guardar_salida(tbl_final, "gold", "consolidado_ofertas", fecha)

        # Comunes y las ofertas por proceso ya no se usan: se liberan antes de
        # leer GCC, que es la extracción más pesada del job.
        del comunes, outputs

        paso = "[6/6] Enriquecimiento con información de GCC"
        logger.info(paso)
        oferta = run_info_gcc(cfg=cfg, consolidado=tbl_final, fecha=fecha)
        guardar_salida(oferta, "gold", "oferta_callcenter", fecha)

    except Exception:
        logger.exception(
            "Proceso Alivio Financiero FALLÓ en '%s' (fecha=%s, %.0f s)",
            paso, fecha, time.perf_counter() - inicio,
        )
        raise

    logger.info(
        "Proceso Alivio Financiero completado (fecha=%s): %d asociados en la oferta, %.0f s",
        fecha, len(oferta), time.perf_counter() - inicio,
    )


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("azure").setLevel(logging.WARNING)
    logging.captureWarnings(True)

    try:
        main(sys.argv[1] if len(sys.argv) > 1 else None)
    except Exception:
        sys.exit(1)