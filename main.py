import logging
import sys
import traceback
import warnings

from datetime import datetime
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from src.conexion.blob import guardar_salida
from src.utils.helpers import print_step, load_config
from src.utils.exepciones import (
    GCCconexionError, GCCdesactualizadoError,
    ErrorConsultadoDemografica, ErrorConsultadoPerfil,
    EmptyDataFrameError, ErrorCargandoArterfacto, ErrorExportando,
    ExportacionAlivioInacError, ErrorConsultadoVista360,
    ColNecesariasError, AliviosCruzadosError, ErrorEnvioOferta, 
)
from src.utils.notificacion import enviar_notificacion
from src.extraccion.commons import extract_common_blob
from src.transformacion.alternativas import tabla_exclusiones, alternativas_vigentes
from src.pipelines import Moras, Inactivos, Creditos, consolidado

warnings.filterwarnings('ignore')

def main(fecha: str | None = None) -> None:
    cfg = load_config()
    fecha = fecha or datetime.now(ZoneInfo("America/Bogota")).strftime("%Y-%m-%d")
    
    try:
        print_step('[1/6] Extrayendo bases comunes')
        common_files = extract_common_blob(fecha=fecha, cfg=cfg)
        
        print_step('[2/6] Creando base de exclusiones')
        vigentes= alternativas_vigentes(common_files["hist_alternativas"], cfg["params"]["procesos_alternativas"])
        common_files["exclusiones"] = tabla_exclusiones(vigentes=vigentes, perseverados=common_files["perseverados"])
        guardar_salida(common_files["exclusiones"], "silver", "exclusiones", fecha)

        # --- Se guardan los Outputs --- #
        outputs = {}
        
        print_step('[3/6] Pipeline Moras Tempranas')
        outputs.update(Moras.run_moras(cfg=cfg, common_files=common_files, fecha=fecha))
        print_step(f'PROCESO COMPLETADO — Oferta MT: {len(outputs['Moras'])} asociados')
        
        print_step('[4/6] Pipeline Inactivos')
        outputs.update(Inactivos.run_inactivos(cfg=cfg, common_files=common_files, fecha=fecha))
        print_step(f'PROCESO COMPLETADO — Oferta INACTIVOS: {len(outputs['Inactivos'])} asociados')
        
        print_step('[5/6] Pipeline Creditos')
        outputs.update(Creditos.run_creditos(cfg=cfg, common_files=common_files, fecha=fecha))
        print_step(f'PROCESO COMPLETADO — Oferta CREDITOS: {len(outputs['Creditos'])} asociados')
        
        print_step('[6/6] Consolidado ofertas finales, tabla lista para BI')
        tbl_final = consolidado.run_consolidado(outputs=outputs, cols=cfg['columnas']['col_necesarias_post'], fecha=fecha)
        print_step(f'PROCESO COMPLETADO — Oferta CREDITOS: {len(outputs['Creditos'])} asociados')
        guardar_salida(tbl_final, "gold", "consolidado_ofertas", fecha)
    except GCCdesactualizadoError as e:
        print(f'DW GCC desactualizado: {e}')
        traceback.print_exc()
        sys.exit(1)
    except EmptyDataFrameError as e:
        print(f'Población vacía — el proceso se detiene: {e}')
        traceback.print_exc()
        sys.exit(1)
    except ErrorCargandoArterfacto as e:
        print(f'Error cargando artefacto ML: {e}')
        traceback.print_exc()
        sys.exit(1)
    except ErrorExportando as e:
        print(f'Error exportando resultados: {e}')
        traceback.print_exc()
        sys.exit(1)
    except ExportacionAlivioInacError as e:
        print(f'Error exportando oferta alivio: {e}')
        traceback.print_exc()
        sys.exit(1)
    except ColNecesariasError as e:
        print(f'Error consolidando ofertas — columnas faltantes: {e}')
        traceback.print_exc()
        sys.exit(1)
    except AliviosCruzadosError as e:
        print(f'Error consolidando ofertas — alivios cruzados: {e}')
        traceback.print_exc()
        sys.exit(1)
    except ErrorEnvioOferta as e:
        print(f'Error enviando oferta a Wolkvox: {e}')
        traceback.print_exc()
        respuesta_error = getattr(e, 'response', None)
        if respuesta_error is not None:
            try:
                enviar_notificacion(response=respuesta_error,)
            except Exception as notif_error:
                print(f'Adicionalmente, no se pudo notificar por correo: {notif_error}')
        sys.exit(1)
    except Exception as e:
        print(f'Error inesperado: {e}')
        traceback.print_exc()
        sys.exit(1)

if __name__ == '__main__':
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("azure").setLevel(logging.WARNING)
    main(sys.argv[1] if len(sys.argv) > 1 else None)