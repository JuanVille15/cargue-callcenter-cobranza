import sys
import logging
import psutil

from dotenv import load_dotenv
from src.utils.helpers import print_step, load_config
from src.pipelines import Inactivos, Comunes

if __name__ == "__main__":
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("azure").setLevel(logging.WARNING)
    
    fecha, cfg = sys.argv[1], load_config()
    print_step('[1/2] Extrayendo bases comunes')
    common_files = Comunes.run_comunes(cfg=cfg, fecha=fecha)
    
    print_step('[2/2] Corriendo Pipeline Moras Trempanas')
    oferta = Inactivos.run_inactivos(cfg=cfg, common_files=common_files, fecha=fecha)
    print(f"Oferta Inactivos: {len(oferta['Inactivos'])} asociados")
    print(f"Pico de memoria: {psutil.Process().memory_info().peak_wset / 1024**2:.0f} MB")